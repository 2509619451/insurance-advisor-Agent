from typing import Annotated

from fastapi import APIRouter, Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.database import get_session
from .service import Profile, ProfilePatch, ProfileService

router = APIRouter(prefix="/api/v1/profile", tags=["用户画像与长期记忆"])
UserId = Annotated[int, Header(alias="x-user-id")]
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", summary="查看我的画像")
async def read_profile(user_id: UserId, session: Session) -> Profile:
    return await ProfileService(session).read(user_id)


@router.patch("", summary="更新我的画像，传 null 清除单项")
async def update_profile(user_id: UserId, patch: ProfilePatch, session: Session) -> Profile:
    async with session.begin():
        return await ProfileService(session).update(user_id, patch)


@router.delete("", status_code=204, summary="清除我的长期画像，保留历史会话")
async def clear_profile(user_id: UserId, session: Session) -> None:
    async with session.begin():
        await ProfileService(session).clear(user_id)
