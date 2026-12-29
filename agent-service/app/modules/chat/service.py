from collections.abc import AsyncIterator

from fastapi import HTTPException
from fastapi.sse import ServerSentEvent
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.schemas import InsuranceAgentContext
from app.modules.chat.schemas import ChatRequest, plan_interrupt
from app.modules.chat_threads.citations import ClauseIndex
from app.modules.chat_threads.exceptions import ChatThreadNotFoundError
from app.modules.chat_threads.repository import ChatThreadRepository
from app.modules.profile.commands import handle_command
from app.modules.profile.service import ProfileService


class ChatService:
    def __init__(self, session: AsyncSession, agent: CompiledStateGraph):
        self.repository = ChatThreadRepository(session)
        self.profiles = ProfileService(session)
        self.agent = agent

    async def chat_stream(self, user_id: int, request: ChatRequest) -> AsyncIterator[ServerSentEvent]:
        # 在发送 SSE 响应头之前校验。请求会话关闭时释放行锁，同一线程的决定串行处理。
        thread = await self.repository.find_threads(request.thread_id, user_id, for_update=True)
        if thread is None:
            raise ChatThreadNotFoundError

        config = {"configurable": {"thread_id": str(request.thread_id)}}
        snapshot = await self.agent.aget_state(config)
        if request.decision is not None:
            decision = request.decision
            if not snapshot.interrupts or snapshot.interrupts[0].id != decision.confirmation_id:
                raise HTTPException(409, "方案已处理或已变更，请刷新后重试。")
            graph_input = Command(resume={decision.confirmation_id: decision.model_dump()})
        else:
            if snapshot.interrupts:
                raise HTTPException(409, "请先确认保存方案或选择继续调整。")
            reply = await handle_command(self.profiles, user_id, request.message)
            if reply is not None:
                # 画像命令和回显不复制进会话检查点，避免清除后仍被历史消息带回。
                await self.repository.session.commit()
                return self._command_events(reply)
            graph_input = {"messages": [HumanMessage(content=request.message)]}

        profile = await self.profiles.read(user_id)
        stream = self.agent.astream(
            graph_input,
            config,
            context=InsuranceAgentContext(user_id=user_id, thread_id=request.thread_id,
                                          profile=profile.describe()),
            stream_mode=["messages", "custom", "updates"],
            subgraphs=True,
            version="v2",
        )
        return self._stream_events(stream, snapshot.values.get("messages", []))

    async def _command_events(self, reply: str) -> AsyncIterator[ServerSentEvent]:
        yield ServerSentEvent(data=reply, event="message")
        yield ServerSentEvent(data="[DONE]", event="done")

    async def _stream_events(self, stream, history) -> AsyncIterator[ServerSentEvent]:
        # 检查点已经保存了条款工具消息，不再另存一份原文。仅在需要补发时建索引。
        index = None
        sent = set()
        tail = ""
        async for event in stream:
            data = event["data"]
            if event["type"] == "messages":
                message, _ = data
                if isinstance(message, AIMessage) and message.text:
                    # 引用可能跨多个 token；保留完整的 ref- + 12 位编号及左侧边界。
                    window = tail + message.text
                    tail = window[-17:]
                    if "ref-" in window:
                        if index is None:
                            index = ClauseIndex.from_history(history)
                        missing = {
                            ref: source.model_dump(mode="json")
                            for ref, source in index.cited(window).items() if ref not in sent
                        }
                        if missing:
                            sent.update(missing)
                            yield ServerSentEvent(data=missing, event="additional_info")
                    yield ServerSentEvent(data=message.text, event="message")
            elif event["type"] == "custom":
                if isinstance(data, dict) and data.get("type") == "additional_info":
                    info = data.get("data")
                    if isinstance(info, dict) and info and all(key.startswith("ref-") for key in info):
                        info = {key: value for key, value in info.items() if key not in sent}
                        if not info:
                            continue
                        sent.update(info)
                    yield ServerSentEvent(data=info, event="additional_info")
            elif event["type"] == "updates" and not event["ns"]:
                # 子图中断也会冒泡到主图，只转发一次。
                if pending := data.get("__interrupt__"):
                    yield ServerSentEvent(data=plan_interrupt(pending[0]), event="interrupt")

        yield ServerSentEvent(data="[DONE]", event="done")
