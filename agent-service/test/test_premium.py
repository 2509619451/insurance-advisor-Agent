import json
import unittest
from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.intent_router import intent_router
from app.agents.orchestrator import init_insurance_orchestrator
from app.infra.database import get_session
from app.modules.chat.router import router as chat_router
from app.modules.premium.router import router


def rate(**kwargs):
    fields = dict(
        id=uuid4(), name="演示医疗险", plan_name="标准计划", rate_type="age_band_plan_premium",
        required_params=["age", "social_security", "deductible"],
        age_min=0, age_max=30, gender="all", social_security="yes", occupation_class="all",
        payment_period="annual", coverage_period="1y", coverage_amount=Decimal("1000000"),
        deductible=Decimal("10000"), premium=Decimal("350"), rate_value=None, dimensions={},
        file_name="测试费率.pdf", source_page=1,
    )
    return SimpleNamespace(**{**fields, **kwargs})


class PremiumTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rows = [rate(), rate(age_min=31, age_max=50, premium=Decimal("600"))]
        db = AsyncMock()
        db.scalar.return_value = object()
        db.get.return_value = None
        db.execute.return_value = MagicMock()
        db.execute.return_value.all.side_effect = lambda: self.rows

        @asynccontextmanager
        async def factory():
            yield db

        self.enterContext(patch("app.agents.premium.AsyncSessionFactory", factory))
        self.enterContext(patch.object(intent_router, "route", AsyncMock(side_effect=AssertionError)))
        self.app = FastAPI()
        self.app.include_router(router)
        self.app.include_router(chat_router)
        self.app.dependency_overrides[get_session] = lambda: db
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test/api/v1/",
                                  headers={"x-user-id": "1"})
        self.addAsyncCleanup(self.client.aclose)

    async def quote(self, **params):
        response = await self.client.post("premiums/estimate", json={"product_id": 6, **params})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_boundaries_and_no_guessing(self):
        for age, amount in [(0, "350.00"), (30, "350.00"), (31, "600.00"), (51, None)]:
            data = await self.quote(age=age, deductible=10000, social_security="yes")
            self.assertEqual(data["total_premium"], amount)
        self.assertEqual((await self.quote(age=0))["missing"], ["social_security", "deductible"])
        for conditions in [dict(social_security="no"), dict(coverage_amount=1), dict(deductible=0)]:
            params = dict(age=30, social_security="yes", deductible=10000)
            data = await self.quote(**{**params, **conditions})
            self.assertIsNone(data["total_premium"])
        self.rows.append(rate())
        self.assertEqual((await self.quote(age=30, social_security="yes", deductible=10000))["status"],
                         "unavailable")
        self.rows.clear()
        self.assertEqual((await self.quote())["status"], "unavailable")
        for fields in ({"age": -1}, {"coverage_amount": 0}, {"premium": 1}, {"deductible": "1.001"}):
            response = await self.client.post("premiums/estimate", json={"product_id": 6, **fields})
            self.assertEqual(response.status_code, 422)

    async def test_rate_per_unit_and_fixed(self):
        self.rows = [rate(rate_type="per_10000_sum_assured", rate_value=Decimal("78.005"),
                          required_params=["age", "gender"], gender="female", coverage_amount=None,
                          premium=None, social_security="all", deductible=None)]
        data = await self.quote(age=30, gender="female", coverage_amount=10000)
        self.assertEqual(data["total_premium"], "78.01")
        self.assertEqual(data["rate_item_id"], str(self.rows[0].id))
        self.rows = [rate(rate_type="fixed_plan_premium", age_min=None, age_max=None,
                          required_params=["occupation_class", "coverage_amount"], occupation_class="1",
                          social_security="all", premium=Decimal("136"))]
        data = await self.quote(occupation_class="1", coverage_amount=1000000)
        self.assertEqual(data["total_premium"], "136.00")

    async def test_stream_workflow(self):
        self.app.state.agent = init_insurance_orchestrator(InMemorySaver())
        a, b = str(uuid4()), str(uuid4())

        async def chat(thread, message):
            resp = await self.client.post("chat", json={"thread_id": thread, "message": message})
            self.assertIn("event: done", resp.text)
            parts = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
            self.assertEqual(len(parts), 2, parts)
            return parts[0]

        self.assertIn("年龄", await chat(a, "试算产品6"))
        self.assertIn("免赔额", await chat(a, "30岁，有社保"))
        self.assertIn("年龄", await chat(b, "保费试算，产品6，免赔额1万"))
        self.assertIn("已取消", await chat(b, "取消试算"))
        self.assertIn("冲突", await chat(a, "免赔额1万，免赔额2万"))
        self.assertIn("350.00", await chat(a, "免赔额1万"))
        for thread in (a, b):
            state = await self.app.state.agent.aget_state({"configurable": {"thread_id": thread}})
            self.assertIsNone(state.values["premium_draft"])
        self.assertIn("年龄", await chat(a, "试算产品6"))
