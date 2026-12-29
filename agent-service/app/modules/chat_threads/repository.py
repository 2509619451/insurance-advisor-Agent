from uuid import UUID

from aiostream import await_
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import ChatThread
from .. import chat_threads


class ChatThreadRepository:

    def __init__(self, session:AsyncSession):
        self.session = session

    #添加会话
    async def add(self, chat_thread: ChatThread):
        self.session.add(chat_thread)

    #查询会话
    async  def list_by_user_id(self,user_id:int):
        result= await self.session.scalars(
        select(ChatThread)
        .where(ChatThread.user_id==user_id)
        .order_by(
            ChatThread.updated_at.desc(),
            ChatThread.created_at.desc()
            )
        )
        return list(result.all())
    #查找相应会话
    async def find_threads(
            self,
            threads_id:UUID,
            user_id: int,
            *,
            for_update: bool = False,
    ) -> ChatThread | None:
        stmt = select(ChatThread).where(
            ChatThread.user_id == user_id, ChatThread.id == threads_id
        )
        if for_update:
            stmt = stmt.with_for_update()
        return await self.session.scalar(stmt)

    #删除会话
    async def delete_threads(self,thread:ChatThread)->None:
       await self.session.delete(thread)