from typing import Annotated

from fastapi import APIRouter, Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.database import get_session
from .schemas import ClaimResponse
from .service import ClaimService

router = APIRouter(prefix="/api/v1/claims", tags=["理赔"])


@router.get("", summary="查询我的全部理赔进度")
async def list_claims(
    user_id: Annotated[int, Header(alias="x-user-id", gt=0)],
    session: AsyncSession = Depends(get_session),
) -> list[ClaimResponse]:
    return await ClaimService(session).list_user_claims(user_id)
