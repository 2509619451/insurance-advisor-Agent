import json
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.agents.intent_router import intent_router
from app.agents.orchestrator import init_insurance_orchestrator
from app.agents.schemas import RouteResult
from app.infra.database import get_session
from app.modules.chat.router import router as chat_router
from app.modules.chat_threads.models import ChatThread
from app.modules.profile.router import router
from app.modules.profile.service import UserProfile


class RecordingModel(FakeMessagesListChatModel):
    prompts: list[str] = []

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        self.prompts.append(messages[0].text)
        return super()._generate(messages, *args, **kwargs)


class ProfileTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        UserProfile.__table__.create(engine)
        ChatThread.__table__.create(engine)
        self.ids = [uuid4() for _ in range(3)]
        with Session(engine) as db:
            db.add_all(ChatThread(id=tid, user_id=uid) for tid, uid in zip(self.ids, [1, 1, 2]))
            db.commit()

        async def session():
            with Session(engine) as db:
                @asynccontextmanager
                async def transaction():
                    with db.begin():
                        yield
                proxy = AsyncMock(wraps=db)
                proxy.begin = transaction
                yield proxy

        self.model = RecordingModel(responses=[AIMessage(content="好的")])
        self.enterContext(patch("app.agents.insurance_advisor.init_chat_model", return_value=self.model))
        self.enterContext(patch.object(intent_router, "route", AsyncMock(
            return_value=RouteResult(intent="recommendation_plan", reason="test")
        )))
        app = FastAPI()
        app.include_router(router)
        app.include_router(chat_router)
        app.dependency_overrides[get_session] = session
        app.state.agent = init_insurance_orchestrator(InMemorySaver())
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1/",
                                  headers={"x-user-id": "1"})
        self.addAsyncCleanup(self.client.aclose)

    async def chat(self, i, message, uid=1):
        response = await self.client.post("chat", headers={"x-user-id": str(uid)},
                                          json={"thread_id": str(self.ids[i]), "message": message})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("event: done", response.text)
        return json.loads(next(line[6:] for line in response.text.splitlines() if line.startswith("data: ")))

    async def test_cross_thread(self):
        await self.chat(0, "请记住我30岁，年预算5000元，有社保，关注医疗险、重疾险")
        self.assertIn("5000", await self.chat(1, "查看我的画像"))
        self.assertEqual(self.model.prompts, [])
        await self.chat(1, "推荐一份保险")
        self.assertIn("年预算5000元", self.model.prompts[-1])
        self.assertIn("关注医疗险、重疾险", self.model.prompts[-1])
        await self.chat(2, "推荐一份保险", 2)
        self.assertNotIn("5000", self.model.prompts[-1])
        await self.chat(0, "清除我的画像")
        await self.chat(1, "推荐一份保险")
        self.assertNotIn("5000", self.model.prompts[-1])

    async def test_patch(self):
        await self.chat(0, "记住我30岁，无社保")
        self.assertIn("未保存", await self.chat(0, "记住我40岁，手机号12345678901"))
        response = await self.client.patch("profile", json={"annual_budget": 3000})
        self.assertEqual(response.json()["age"], 30)
        self.assertFalse(response.json()["has_social_insurance"])
        for invalid in ({"user_id": 2}, {"age": -1}, {"interests": ["其他指令"]}):
            self.assertEqual((await self.client.patch("profile", json=invalid)).status_code, 422)
        data = (await self.client.patch("profile", json={"age": None})).json()
        self.assertIsNone(data["age_recorded_on"])
        await self.client.delete("profile", headers={"x-user-id": "2"})
        self.assertEqual((await self.client.get("profile")).json()["annual_budget"], 3000)
        self.assertEqual((await self.client.delete("profile")).status_code, 204)
        self.assertIsNone((await self.client.get("profile")).json()["annual_budget"])
