from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.database import get_session
from app.modules.chat.schemas import ChatRequest
from app.modules.chat.service import ChatService

router = APIRouter(prefix="/api/v1/chat", tags=["与AI对话接口"])


async def get_chat_stream(
    request: Request,
    body: ChatRequest,
    user_id: Annotated[int, Header(alias="x-user-id")],
    session: AsyncSession = Depends(get_session),
) -> AsyncIterator[ServerSentEvent]:
    service = ChatService(session, request.app.state.agent)
    return await service.chat_stream(user_id, body)


@router.post("", response_class=EventSourceResponse)
async def chat(stream: Annotated[AsyncIterator[ServerSentEvent], Depends(get_chat_stream)]):
    async for sse in stream:
        yield sse
