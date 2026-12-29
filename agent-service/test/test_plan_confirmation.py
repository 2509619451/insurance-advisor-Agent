import json
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.intent_router import intent_router
from app.agents.orchestrator import init_insurance_orchestrator
from app.agents.schemas import RouteResult
from app.infra.database import get_session
from app.modules.chat.router import router
from app.modules.chat_threads.router import router as threads_router
from app.modules.insurance_plans.models import InsurancePlanItem


class PlanModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def draft():
    plan = {
        "plan_name": "基础保障",
        "annual_premium_budget": 1000,
        "items": [{"product_id": 7, "product_name": "医疗险", "recommendation_reason": "补充保障"}],
    }
    return AIMessage(content="", tool_calls=[{
        "name": "save_insurance_plan", "id": str(uuid4()), "args": {"plan": plan},
    }])


def event_data(response, event_name):
    events = response.text.replace("\r\n", "\n").split("\n\n")
    return [json.loads(line[6:]) for event in events if f"event: {event_name}" in event
            for line in event.splitlines() if line.startswith("data: ")]


class PlanConfirmationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.thread_id = str(uuid4())
        self.db = MagicMock()
        self.db.scalar = AsyncMock(return_value=uuid4())
        self.db.scalars = AsyncMock(return_value=[SimpleNamespace(id=7, name="医疗险", min_premium=500)])

        @asynccontextmanager
        async def transaction():
            yield self.db

        self.enterContext(patch("app.agents.tools.AsyncSessionFactory.begin", transaction))
        model = PlanModel(responses=[draft(), AIMessage(content="已取消"), draft(), AIMessage(content="已保存")])
        self.enterContext(patch("app.agents.insurance_advisor.init_chat_model", return_value=model))
        self.enterContext(patch.object(intent_router, "route", AsyncMock(
            return_value=RouteResult(intent="recommendation_plan", reason="test")
        )))
        app = FastAPI()
        app.include_router(router)
        app.include_router(threads_router)
        app.state.agent = init_insurance_orchestrator(InMemorySaver())
        session = AsyncMock()
        session.get.return_value = None
        session.scalar.return_value = object()
        app.dependency_overrides[get_session] = lambda: session
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers={"x-user-id": "42"})
        self.addAsyncCleanup(self.client.aclose)

    async def post(self, **payload):
        return await self.client.post("/api/v1/chat", json={"thread_id": self.thread_id, **payload})

    async def pending(self):
        response = await self.client.get(f"/api/v1/chat-threads/{self.thread_id}/messages")
        return response.json()["interrupt"]

    async def request_plan(self):
        response = await self.post(message="推荐一份方案")
        self.assertEqual(response.status_code, 200)
        cards = event_data(response, "interrupt")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0], await self.pending())
        self.assertEqual(cards[0]["plan"]["items"][0]["product_id"], 7)
        return cards[0]["confirmation_id"]

    async def test_reject_then_approve(self):
        first = await self.request_plan()
        self.assertEqual((await self.post(message="另一条消息")).status_code, 409)
        response = await self.post(decision={"confirmation_id": first, "action": "reject", "reject_reason": "调整预算"})
        self.assertEqual(event_data(response, "message"), ["已取消"])
        self.assertIsNone(await self.pending())
        second = await self.request_plan()
        self.assertNotEqual(first, second)
        stale = await self.post(decision={"confirmation_id": first, "action": "approve"})
        self.assertEqual(stale.status_code, 409)
        self.db.scalar.assert_not_awaited()
        self.db.add.assert_not_called()

        decision = {"confirmation_id": second, "action": "approve"}
        self.assertEqual(event_data(await self.post(decision=decision), "message"), ["已保存"])
        self.assertIsNone(await self.pending())
        self.assertEqual((await self.post(decision=decision)).status_code, 409)
        self.db.scalar.assert_awaited_once()
        stmt = self.db.scalar.await_args.args[0]
        self.assertEqual(stmt.compile().params["user_id"], 42)
        self.db.add.assert_called_once()
        item = self.db.add.call_args.args[0]
        self.assertIsInstance(item, InsurancePlanItem)
        self.assertEqual(item.plan_id, stmt.compile().params["id"])
        self.assertEqual(item.product_id, 7)

    async def test_invalid_input(self):
        decision = {"confirmation_id": "missing", "action": "approve"}
        self.assertEqual((await self.post()).status_code, 422)
        self.assertEqual((await self.post(message="test", decision=decision)).status_code, 422)
        self.assertEqual((await self.post(decision=decision)).status_code, 409)
        self.db.scalar.assert_not_awaited()
