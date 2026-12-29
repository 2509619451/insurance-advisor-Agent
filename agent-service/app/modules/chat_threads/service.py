from uuid import UUID

from langchain.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.chat.schemas import plan_interrupt
from .repository import ChatThreadRepository
from .models import ChatThread
from .exceptions import ChatThreadNotFoundError
from langgraph.graph.state import CompiledStateGraph

from .citations import ClauseIndex
from .schemas import ChatMessageResponse, ChatHistoryResponse, PolicyInfo


class ChatThreadService:

    def __init__(
            self,
            session: AsyncSession,
            agent:CompiledStateGraph,
    ):
        self.session = session
        self.repository = ChatThreadRepository(session)
        self.agent=agent
    #添加会话service
    async def add(self, user_id: int , title: str)->ChatThread:
        # 用上下文管理，开启事务，运行完成，自动commit，出现异常，自动rollback
        async with self.session.begin():
            # 创建对象，对象 映射 到数据库 一条数据
            chat_thread = ChatThread(user_id = user_id, title = title)
            # 新增对象，就是插入一条数据
            await self.repository.add(chat_thread)

            return chat_thread

    #展示会话service
    async def list_user_id(self,user_id:int)->list[ChatThread]:
        return await self.repository.list_by_user_id(user_id)

    #重命名会话service
    async def rename(
            self,
            thread_id:UUID,
            user_id:int,
            title:str
    )->ChatThread:
        async with self.session.begin():
            thread=await self.repository.find_threads(thread_id,user_id)
            if thread is None:
               #未查询到会话，抛出异常
                raise ChatThreadNotFoundError

            thread.title=title
            await self.session.flush()
            await self.session.refresh(thread)
        return thread

    #删除会话
    async def delete_threads(
            self,
            thread_id:UUID,
            user_id:int,
    )->None:
        async with self.session.begin():
            thread=await self.repository.find_threads(thread_id,user_id)
            if thread is None:
               #未查询到会话，抛出异常
                raise ChatThreadNotFoundError
            await self.agent.checkpointer.adelete_thread(str(thread_id))
            await self.session.delete(thread)

    async def get_history(
            self,
            thread_id:UUID,
            user_id:int,
    ):
        # 1.校验会话归属
        thread = await self.repository.find_threads(thread_id, user_id)
        if thread is None:
            raise ChatThreadNotFoundError
        # 顺序重放，历史回复只能使用当时已经检索过的条款。
        config = {"configurable": {"thread_id": str(thread_id)}}
        snapshot = await self.agent.aget_state(config)
        messages = []
        sources = ClauseIndex()
        policy_info = None
        for message in snapshot.values.get("messages", []):
            sources.observe(message)
            if isinstance(message, HumanMessage):
                policy_info = None
                if message.text:
                    messages.append(ChatMessageResponse(role="user", content=message.text))
            elif isinstance(message, ToolMessage) and message.name == "query_user_policies":
                try:
                    policy_info = PolicyInfo.model_validate_json(message.text)
                except ValidationError:
                    policy_info = None
            elif isinstance(message, AIMessage) and message.text:
                info = sources.cited(message.text) or None
                if policy_info and policy_info.policies and not message.tool_calls:
                    policy_info.clause_sources = info
                    info = policy_info
                    policy_info = None
                messages.append(ChatMessageResponse(
                    role="assistant",
                    content=message.text,
                    additional_info=info,
                ))
        return ChatHistoryResponse(
            thread_id=thread_id,
            messages=messages,
            interrupt=plan_interrupt(snapshot.interrupts[0]) if snapshot.interrupts else None,
        )