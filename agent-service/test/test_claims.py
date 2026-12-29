import json
import sys
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine

from app.agents.claim_tools import query_claim_guide, query_claim_progress, query_user_policies
from app.agents.intent_router import intent_router
from app.agents.orchestrator import init_insurance_orchestrator
from app.agents.schemas import RouteResult
from app.infra.database import get_session
from app.modules.chat.router import router as chat_router
from app.modules.chat_threads.router import router as threads_router
from app.modules.claims.router import router as claims_router
from app.modules.policies.router import router as policies_router


class ClaimModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def call(name, **args):
    return {"name": name, "args": args, "id": str(uuid4())}


class ClaimTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # 用内存库执行真实的仓储查询，不依赖外部 PostgreSQL、模型或用户数据。
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        db = self.enterContext(engine.connect())
        self.active, self.expired, self.other = uuid4(), uuid4(), uuid4()
        db.exec_driver_sql("CREATE TABLE products (id INTEGER, name TEXT, category TEXT, insurer TEXT)")
        db.exec_driver_sql("INSERT INTO products VALUES (1,'医疗险','medical','甲'), (2,'意外险','accident','乙')")
        db.exec_driver_sql("""CREATE TABLE policies (
            id TEXT, user_id INTEGER, product_id INTEGER, policy_number TEXT, status TEXT,
            insured_name TEXT, insured_phone TEXT, effective_at TEXT, expires_at TEXT,
            coverage_amount NUMERIC, premium_amount NUMERIC, payment_frequency TEXT)""")
        db.exec_driver_sql("""INSERT INTO policies VALUES
            (?, 1, 1, 'POL123456', 'active', '测试甲', '13000001111', '2026-01-01', NULL, 50000, 123.45, 'annual'),
            (?, 1, 2, 'POL123457', 'expired', NULL, NULL, '2024-01-01', '2025-01-01', NULL, NULL, NULL),
            (?, 2, 2, 'OTHER9999', 'active', NULL, NULL, '2026-01-02', NULL, NULL, NULL, NULL)""",
            (self.active.hex, self.expired.hex, self.other.hex))
        db.exec_driver_sql("""CREATE TABLE claims (
            id TEXT, user_id INTEGER, product_id INTEGER, policy_id TEXT, claim_number TEXT,
            claim_type TEXT, status TEXT, amount NUMERIC, submitted_at TEXT, updated_at TEXT)""")
        db.exec_driver_sql("INSERT INTO claims VALUES (?,?,?,?,?,'medical',?,?,'2026-01-01',?)", [
            (uuid4().hex, 1, 1, self.active.hex, 'CLM123456', 'reviewing', None, '2026-02-01'),
            (uuid4().hex, 1, None, None, None, 'paid', 100.12, '2026-01-02'),
            (uuid4().hex, 2, 2, self.other.hex, 'OTHER9999', 'approved', 888, '2026-03-01'),
            # 故意制造归属不一致的关联，不能让任何一方通过对方的记录查到。
            (uuid4().hex, 1, 2, self.other.hex, 'BAD9999', 'submitted', None, '2026-03-01'),
        ])
        self.session = AsyncMock()
        self.session.get.return_value = None
        self.session.execute.side_effect = db.execute
        self.session.scalar.return_value = object()  # 已校验归属的聊天会话
        self.app = FastAPI()
        for router in (policies_router, claims_router, chat_router, threads_router):
            self.app.include_router(router)
        self.app.dependency_overrides[get_session] = lambda: self.session
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test/api/v1/",
                                  headers={"x-user-id": "1"})
        self.addAsyncCleanup(self.client.aclose)

    async def test_policies(self):
        response = await self.client.get("policies")
        self.assertEqual(response.status_code, 200)
        rows = response.json()
        self.assertEqual([p["id"] for p in rows], [str(self.active), str(self.expired)])
        self.assertEqual(rows[0]["product"]["name"], "医疗险")
        self.assertEqual(rows[0]["insured_name"], "测**")
        self.assertEqual(rows[0]["insured_phone"], "****1111")
        self.assertEqual(rows[0]["policy_number"], "****3456")
        self.assertEqual(rows[0]["premium_amount"], "123.45")
        self.assertNotIn("user_id", rows[0])
        self.assertEqual((await self.client.get(f"policies/{self.active}")).json(), rows[0])
        self.assertEqual((await self.client.get("policies", headers={"x-user-id": "3"})).json(), [])

    async def test_claims(self):
        rows = (await self.client.get("claims")).json()
        self.assertEqual([r["status_label"] for r in rows], ["审核中", "已赔付"])
        self.assertEqual(rows[0]["claim_number"], "****3456")
        self.assertIsNone(rows[0]["amount"])
        self.assertIsNone(rows[1]["policy_id"])
        self.assertEqual(rows[1]["amount"], "100.12")
        self.assertNotIn("description", rows[0])
        self.assertEqual((await self.client.get(f"policies/{self.active}/claims")).json(), rows[:1])
        self.assertEqual((await self.client.get(f"policies/{self.expired}/claims")).json(), [])
        self.assertEqual(len((await self.client.get("claims", headers={"x-user-id": "2"})).json()), 1)

    async def test_unknown_and_foreign_policy_are_indistinguishable(self):
        for suffix in ("", "/claims"):
            unknown = await self.client.get(f"policies/{uuid4()}{suffix}")
            other = await self.client.get(f"policies/{self.other}{suffix}")
            self.assertEqual((unknown.status_code, other.status_code), (404, 404))
            self.assertEqual(unknown.json(), other.json())
        self.assertEqual((await self.client.get("policies/bad-id")).status_code, 422)
        self.assertEqual((await self.client.get("claims", headers={"x-user-id": "0"})).status_code, 422)

    async def test_guides_and_tool_parameters(self):
        for category in ("medical", "critical_illness", "accident", "life"):
            guide = await query_claim_guide.ainvoke({"claim_type": category})
            self.assertTrue(guide["materials"] and guide["steps"] and guide["notice"])
        self.assertIn("message", await query_claim_guide.ainvoke({"claim_type": "unknown"}))
        for tool in (query_user_policies, query_claim_progress):
            args = tool.tool_call_schema.model_json_schema()["properties"]
            self.assertNotIn("user_id", args)
            self.assertNotIn("runtime", args)

    async def test_cross_turn_citations_in_split_stream_and_history(self):
        old = "ref-c7e2ce37f8c1"
        deductible = "ref-b66af620b207"
        fresh = "ref-123456789abc"
        missing = "ref-abcdef111111"

        def source(content):
            return {"product_id": 6, "clause_name": "医疗险", "section_path": [], "content": content}

        def result(sources):
            return ToolMessage(name="query_product_clause", tool_call_id=str(uuid4()), content=json.dumps(sources))

        previous = {old: source("责任免除"), deductible: source("免赔额"), "ref-001": source("旧版编号"),
                    "ref-ffffffffffff": source("本次未引用")}
        current = {fresh: source("住院费用")}
        messages = [HumanMessage("摔伤了"), result(previous), AIMessage(f"免责[{old}]，旧版[ref-001]")]
        parts = [f"住院[{fresh}]，免赔额[re", "f-b66af620", "b207]，免责[ref-c7e2ce37f8", "c1]。",
                 f"重复[{old}]，旧编号[ref-001]，未找到[{missing}]"]

        async def stream(*args, **kwargs):
            for payload in (current, current):
                yield {"type": "custom", "data": {"type": "additional_info", "data": payload}}
            for part in parts:
                yield {"type": "messages", "data": (AIMessageChunk(content=part), {})}

        snapshot = SimpleNamespace(values={"messages": messages}, interrupts=[])
        self.app.state.agent = SimpleNamespace(aget_state=AsyncMock(return_value=snapshot), astream=stream)
        thread = str(uuid4())
        response = await self.client.post("chat", json={"thread_id": thread, "message": "住院花了18万"})
        events = response.text.replace("\r\n", "\n").split("\n\n")
        cards = [json.loads(line[6:]) for event in events if "event: additional_info" in event
                 for line in event.splitlines() if line.startswith("data: ")]
        self.assertEqual(cards, [current, {deductible: previous[deductible]}, {old: previous[old]}])
        messages.extend([HumanMessage("住院花了18万"), result(current), AIMessage("".join(parts)),
                         HumanMessage("下一轮"), result({missing: source("之后才检索到的条款")}), AIMessage("收到")])
        history = (await self.client.get(f"chat-threads/{thread}/messages")).json()["messages"]
        self.assertIn("ref-001", history[1]["additional_info"])
        self.assertEqual(history[3]["additional_info"], {**current, old: previous[old], deductible: previous[deductible]})
        self.assertIsNone(history[-1]["additional_info"])

    async def test_agent_stream_and_history(self):
        @asynccontextmanager
        async def session_factory():
            yield self.session

        async def retrieve(query, k, product_id):
            return [SimpleNamespace(id=UUID(f"abcdef00-000{product_id}-0000-0000-000000000000"),
                                    product_id=product_id, clause_name="合同", section_path=[], content=query)]

        self.enterContext(patch("app.agents.claim_tools.AsyncSessionFactory", session_factory))
        self.enterContext(patch.dict(sys.modules, {"app.rag": SimpleNamespace(retriever=SimpleNamespace(retrieve=retrieve))}))
        self.enterContext(patch.object(intent_router, "route", AsyncMock(return_value=RouteResult(intent="claim", reason="test"))))
        model = ClaimModel(responses=[
            AIMessage(content="", tool_calls=[call("query_user_policies")]),
            AIMessage(content="", tool_calls=[call("query_product_clause", query="医疗", k=1, product_id=1),
                                               call("query_product_clause", query="意外", k=1, product_id=2)]),
            AIMessage(content="医疗[ref-abcdef000001]，意外[ref-abcdef000002]"),
            AIMessage(content="", tool_calls=[call("query_claim_progress", policy_id=str(self.active))]),
            AIMessage(content="审核中"),
            AIMessage(content="再看最初的医疗条款[ref-abcdef000001]"),
        ])
        with patch("app.agents.claim_advisor.init_chat_model", return_value=model):
            self.app.state.agent = init_insurance_orchestrator(InMemorySaver())
        thread = str(uuid4())
        response = await self.client.post("chat", json={"thread_id": thread, "message": "查保单和条款"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("13000001111", response.text)
        events = response.text.replace("\r\n", "\n").split("\n\n")
        cards = [json.loads(line[6:]) for event in events if "event: additional_info" in event
                 for line in event.splitlines() if line.startswith("data: ")]
        self.assertEqual(len(cards), 3)
        await self.client.post("chat", json={"thread_id": thread, "message": "查第一份进度"})
        history = (await self.client.get(f"chat-threads/{thread}/messages")).json()["messages"]
        self.assertEqual(len(history), 4)
        info = history[1]["additional_info"]
        self.assertEqual(info["policies"], cards[0]["policies"])
        self.assertEqual(info["clause_sources"], {**cards[1], **cards[2]})
        self.assertEqual(len(info["clause_sources"]), 2)
        self.assertIsNone(history[-1]["additional_info"])
        state = await self.app.state.agent.aget_state({"configurable": {"thread_id": thread}})
        tools = [m for m in state.values["messages"] if isinstance(m, ToolMessage)]
        self.assertNotIn("13000001111", tools[0].text)
        claims = json.loads(tools[-1].text)["claims"]
        self.assertEqual([c["status_label"] for c in claims], ["审核中"])

        # 隔一轮后再次引用旧条款，不重新检索也应恢复，不能同时带出其他保单。
        followup = await self.client.post("chat", json={"thread_id": thread, "message": "之前的医疗条款呢？"})
        self.assertIn("event: additional_info", followup.text)
        self.assertNotIn("ref-abcdef000002", followup.text)
        history = (await self.client.get(f"chat-threads/{thread}/messages")).json()["messages"]
        self.assertEqual(history[-1]["additional_info"], {"ref-abcdef000001": info["clause_sources"]["ref-abcdef000001"]})
