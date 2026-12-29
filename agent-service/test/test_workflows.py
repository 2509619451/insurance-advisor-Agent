"""PostgreSQL 集成用例只在指定本机临时库端口时运行，绝不读取项目数据库连接。"""
import asyncio
import os
import unittest
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.infra.database import get_session
from app.modules.claims.router import router as claims_router
from app.modules.policies.router import router as policies_router
from app.workflows.graphs import build_workflows
from app.workflows.business import Context
from app.workflows.models import Application, Document
from app.workflows.router import router
from app.workflows.schemas import Accident, InsuredForm


# 这组测试用内存检查点运行真实图，通过模拟业务方法控制材料、费率等输入。
class WorkflowInputs(unittest.IsolatedAsyncioTestCase):
    def test_invalid_values(self):
        # 分别验证客户端不能指定保费、不能填写未来事故、不能让报销额超过费用。
        with self.assertRaises(ValueError):
            InsuredForm(declaration="demo_self", total_premium=1)
        for day, cost in [(date.today() + timedelta(days=1), 10), (date.today(), 0)]:
            with self.assertRaises(ValueError):
                Accident(accident_date=day, accident_type="accident", total_expense=cost, medical_reimbursement=1)

    def test_chats_and_applications_have_independent_graphs(self):
        # 检查两张图的节点集合，防止理赔路径意外连到出单节点。
        graphs = build_workflows(InMemorySaver())
        self.assertEqual(set(graphs), {"insurance", "claim"})
        self.assertNotIn("issue", graphs["claim"].get_graph().nodes)
        self.assertNotIn("submit_claim", graphs["insurance"].get_graph().nodes)

    async def test_claim_waits_for_materials_and_confirmation(self):
        # 依次模拟缺两份、缺一份、材料齐全。用户确认前不得调用提交方法。
        policy = {"policy_id": str(uuid4()), "category": "medical", "start": "2020-01-01", "end": None}
        ctx = SimpleNamespace(policies=AsyncMock(return_value=[policy]),
                              documents=AsyncMock(side_effect=[[], ["record"], ["record", "invoice"]]),
                              submit_claim=AsyncMock(return_value={"status": "submitted"}))
        graph = build_workflows(InMemorySaver())["claim"]
        config = {"configurable": {"thread_id": "claim:test"}}
        await graph.ainvoke({"application_id": "test"}, config, context=ctx)
        for step, data in [
            ("select_policy", {"policy_id": policy["policy_id"]}),
            ("accident_form", {"accident_date": "2025-01-01"}),
            ("materials", {"action": "check"}),
            ("materials", {"action": "check"}),
            ("claim_confirmation", {"action": "approve"}),
        ]:
            pending, = (await graph.aget_state(config)).interrupts
            self.assertEqual(pending.value["kind"], step)
            ctx.submit_claim.assert_not_awaited()
            await graph.ainvoke(Command(resume={pending.id: data}), config, context=ctx)
        ctx.submit_claim.assert_awaited_once()

    async def test_insurance_retry_then_cancel(self):
        # 首次加载产品超时，重试成功后继续。用户确认报价后仍能在支付页取消。
        option = {"product_id": 6}
        ctx = SimpleNamespace(products=AsyncMock(side_effect=[TimeoutError(), [option]]),
                              quote=AsyncMock(return_value=({"premium": "350.00"}, None)),
                              cancel=AsyncMock(return_value={"status": "cancelled"}), issue=AsyncMock())
        graph = build_workflows(InMemorySaver())["insurance"]
        config = {"configurable": {"thread_id": "insurance:test"}}
        await graph.ainvoke({"application_id": "test"}, config, context=ctx)
        for data in [option, {"age": 30}, {"action": "approve"}, {"action": "reject"}]:
            pending, = (await graph.aget_state(config)).interrupts
            result = await graph.ainvoke(Command(resume={pending.id: data}), config, context=ctx)
        self.assertEqual(result["status"], "cancelled")
        ctx.issue.assert_not_awaited()


@unittest.skipUnless(os.getenv("WORKFLOW_TEST_PORT"), "需要隔离的 PostgreSQL workflow_test 库")
class ApplicationFlow(unittest.IsolatedAsyncioTestCase):
    # Windows 下使用兼容异步 psycopg 的事件循环。
    loop_factory = asyncio.SelectorEventLoop

    async def asyncSetUp(self):
        # 业务会话和检查点使用同一临时数据库，分别走 asyncpg 和 psycopg。
        port = int(os.environ["WORKFLOW_TEST_PORT"])
        local = f"postgres:local-workflow-only@127.0.0.1:{port}/workflow_test"
        engine = create_async_engine(f"postgresql+asyncpg://{local}")
        self.addAsyncCleanup(engine.dispose)
        self.sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with engine.begin() as conn:
            for model in (Application, Document):
                await conn.run_sync(model.__table__.create, checkfirst=True)
        self.saver = await self.enterAsyncContext(
            AsyncPostgresSaver.from_conn_string(f"postgresql://{local}"))
        await self.saver.setup()
        self.app = FastAPI()
        self.app.state.workflows = build_workflows(self.saver)
        self.app.include_router(router)
        self.app.include_router(claims_router)
        self.app.include_router(policies_router)

        async def session():
            async with self.sessions() as db:
                yield db

        # 让接口使用测试库会话，ASGITransport 在进程内发出 HTTP 请求。
        self.app.dependency_overrides[get_session] = session
        self.client = await self.enterAsyncContext(AsyncClient(transport=ASGITransport(app=self.app),
            base_url="http://test/api/v1/", headers={"x-user-id": "1"}))

    async def start(self, kind):
        # 所有场景都重发一次创建请求验证幂等性，再确认其他用户无法读取该申请。
        self.path = kind + "-applications"
        request = {"request_id": str(uuid4())}
        response = await self.client.post(self.path, json=request)
        self.assertEqual(response.status_code, 200, response.text)
        self.record = response.json()
        again = await self.client.post(self.path, json=request)
        self.assertEqual(again.json()["application_id"], self.record["application_id"])
        self.path += "/" + self.record["application_id"]
        self.assertEqual((await self.client.get(self.path, headers={"x-user-id": "2"})).status_code, 404)
        return self.record["interrupt"]

    async def step(self, expected, **values):
        # 模拟浏览器用最新中断 ID 提交表单，同时保留原请求以便测试重放。
        self.assertEqual(self.record["current_step"], expected)
        self.last = {"confirmation_id": self.record["interrupt"]["confirmation_id"], "data": values}
        response = await self.client.post(self.path + "/resume", json=self.last)
        self.assertEqual(response.status_code, 200, response.text)
        self.record = response.json()
        return self.record["interrupt"]

    async def test_claim_edit_restart_and_concurrent_submit(self):
        # 覆盖旧中断失效、材料补交、修改金额和重新加载工作流后的并发确认。
        choice = await self.start("claim")
        policy = next(p for p in choice["options"] if p["product_id"] == 6)
        await self.step("select_policy", policy_id=policy["policy_id"])
        self.assertEqual((await self.client.post(self.path+"/resume", json=self.last)).status_code, 409)
        values = dict(accident_date=date.today().isoformat(), accident_type="accident",
                      total_expense="180000", medical_reimbursement="80000")
        await self.step("accident_form", **values)
        prompt = await self.step("materials", action="check")
        for category in prompt["required"]:
            params = dict(category=category, confirmation_id=prompt["confirmation_id"])
            url = self.path + "/documents"
            self.assertEqual((await self.client.post(url, params=params, content=b"bad")).status_code, 415)
            response = await self.client.post(url, params=params, content=b"%PDF-1.4 demo")
            self.assertEqual(response.status_code, 200, response.text)
        await self.step("materials", action="check")
        await self.step("claim_confirmation", action="edit")
        values["total_expense"] = "170000"
        prompt = await self.step("accident_form", **values)
        self.app.state.workflows = build_workflows(self.saver)
        self.assertEqual((await self.client.get(self.path)).json()["interrupt"], prompt)
        self.assertEqual(prompt["form"]["total_expense"], "170000")
        body = {"confirmation_id": prompt["confirmation_id"], "data": {"action": "approve"}}
        # 模拟两个标签页同时确认。两份回执必须指向同一个已提交的案件。
        a, b = await asyncio.gather(*(self.client.post(self.path + "/resume", json=body) for _ in range(2)))
        self.assertEqual(a.json()["status"], "submitted")
        self.assertEqual(a.json()["result"], b.json()["result"])
        records = (await self.client.get("claims")).json()
        self.assertTrue(next(c for c in records if c["id"] == a.json()["result"]["claim_id"])["is_demo"])
        async with self.sessions() as db:
            row = (await db.execute(text("SELECT * FROM claims WHERE id=:key"),
                                    {"key": UUID(self.record["application_id"])})).one()
            self.assertIn("170000", row.description)
            self.assertIsNone(row.amount)
            self.assertEqual(row.claim_type, "medical")

    async def test_insurance_rate_and_issue(self):
        # 先缺省试算参数，再补齐。最终对照订单保费和保单保额，避免两种金额混用。
        prompt = await self.start("insurance")
        product = next(p for p in prompt["options"] if p["product_id"] == 6)
        await self.step("select_product", product_id=6, item_id=product["item_id"])
        prompt = await self.step("insured_form", age=30, declaration="demo_self")
        self.assertTrue(prompt["error"])
        prompt = await self.step("insured_form", age=30, social_security="yes", deductible=10000,
                                 declaration="demo_self")
        self.assertEqual(prompt["quote"]["premium"], "350.00")
        await self.step("order_confirmation", action="approve")
        await self.step("demo_payment", action="simulate_pay")
        self.assertEqual(self.record["status"], "completed")
        again = await self.client.post(self.path + "/resume", json=self.last)
        self.assertEqual(again.json()["result"], self.record["result"])
        policies = (await self.client.get("policies")).json()
        self.assertTrue(next(p for p in policies if p["id"] == self.record["result"]["policy_id"])["is_demo"])
        async with self.sessions() as db:
            row = (await db.execute(text("""SELECT * FROM policies p JOIN orders o ON o.id=p.id
                WHERE p.id=:id"""), {"id": UUID(self.record["application_id"])})).one()
            self.assertEqual(row.total_premium, 350)
            self.assertEqual(row.coverage_amount, 1000000)

    async def test_interrupted_issue_rolls_back_and_resumes(self):
        # 模拟业务事务提交前失败。订单和保单应一起回滚，检查点允许重试出单。
        prompt = await self.start("insurance")
        option = next(p for p in prompt["options"] if p["product_id"] == 6)
        await self.step("select_product", product_id=6, item_id=option["item_id"])
        await self.step("insured_form", age=30, social_security="yes", deductible=10000,
                        declaration="demo_self")
        await self.step("order_confirmation", action="approve")
        key = UUID(self.record["application_id"])
        with patch.object(Context, "finish", side_effect=TimeoutError("模拟提交前进程异常")):
            with self.assertRaises(TimeoutError):
                await self.step("demo_payment", action="simulate_pay")
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text("SELECT status FROM orders WHERE id=:id"), {"id": key}),
                             "pending_payment")
            self.assertFalse(await db.scalar(text("SELECT 1 FROM policies WHERE id=:id"), {"id": key}))
        self.app.state.workflows = build_workflows(self.saver)
        self.assertEqual((await self.client.get(self.path)).json()["status"], "retryable")
        result = await self.client.post(self.path + "/retry")
        self.assertEqual(result.json()["status"], "completed")

    async def test_order_expiry_and_cancellation(self):
        # 确认报价仅产生待支付订单。报价过期应退回表单，重新确认后取消也不能出单。
        prompt = await self.start("insurance")
        product = next(p for p in prompt["options"] if p["product_id"] == 10)
        await self.step("select_product", product_id=10, item_id=product["item_id"])
        form = dict(coverage_amount=500000, occupation_class="1", declaration="demo_self")
        await self.step("insured_form", **form)
        await self.step("order_confirmation", action="approve")
        key = UUID(self.record["application_id"])
        async with self.sessions() as db:
            before = await db.scalar(text("SELECT status FROM orders WHERE id=:id"), {"id": key})
            self.assertEqual(before, "pending_payment")
            self.assertFalse(await db.scalar(text("SELECT 1 FROM policies WHERE id=:id"), {"id": key}))
        # 独立推进支付节点的时钟，不更新共享费率表。
        with patch("app.workflows.business.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now(UTC) + timedelta(hours=1)
            prompt = await self.step("demo_payment", action="simulate_pay")
        self.assertIn("过期", prompt["error"])
        await self.step("insured_form", **form)
        await self.step("order_confirmation", action="approve")
        await self.step("demo_payment", action="reject")
        self.assertEqual(self.record["status"], "cancelled")
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text("SELECT status FROM orders WHERE id=:id"), {"id": key}), "cancelled")
            self.assertFalse(await db.scalar(text("SELECT 1 FROM policies WHERE id=:id"), {"id": key}))

    async def test_saved_plan_status(self):
        # 构造只含一项的方案，出单后方案和明细都应更新为已投保。
        plan, item = uuid4(), uuid4()
        async with self.sessions.begin() as db:
            await db.execute(text("""INSERT INTO insurance_plans(id,user_id,plan_name)
                VALUES(:id,1,'测试')"""), {"id": plan})
            await db.execute(text("""INSERT INTO insurance_plan_items(id,plan_id,product_id,priority,recommendation_reason)
                VALUES(:id,:plan,2,1,'演示')"""), {"plan": plan, "id": item})
        await self.start("insurance")
        await self.step("select_product", product_id=2, item_id=str(item))
        prompt = await self.step("insured_form", age=30, gender="female", coverage_amount=500000,
                                 payment_period="20y", coverage_period="lifetime", declaration="demo_self")
        self.assertEqual(prompt["quote"]["premium"], "3900.00")
        await self.step("order_confirmation", action="approve")
        await self.step("demo_payment", action="simulate_pay")
        detail = (await self.client.get(f"insurance-plans/{plan}")).json()
        self.assertEqual(detail["status"], "insured")
        self.assertEqual(detail["items"][0]["status"], "insured")

    async def test_cancel_and_stale_or_forged_choice(self):
        # 校验伪造的保单 ID 和越权取消都不会改变申请，随后由本人取消。
        prompt = await self.start("claim")
        body = {"confirmation_id": prompt["confirmation_id"], "data": {"policy_id": str(uuid4())}}
        self.assertEqual((await self.client.post(self.path + "/resume", json=body)).status_code, 422)
        self.assertEqual((await self.client.post(self.path + "/cancel", json=body,
                         headers={"x-user-id": "2"})).status_code, 404)
        result = await self.client.post(self.path + "/cancel", json=body)
        self.assertEqual(result.json()["status"], "cancelled")
        self.assertIsNone((await self.client.get(self.path)).json()["interrupt"])
