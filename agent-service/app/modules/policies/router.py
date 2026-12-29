from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.database import get_session
from app.modules.claims.schemas import ClaimResponse
from app.modules.claims.service import ClaimService
from .schemas import PolicyResponse
from .service import PolicyService

router = APIRouter(prefix="/api/v1/policies", tags=["保单"])
UserId = Annotated[int, Header(alias="x-user-id", gt=0)]
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", summary="查询我的保单")
async def list_policies(user_id: UserId, session: Session) -> list[PolicyResponse]:
    return await PolicyService(session).list_user_policies(user_id)


@router.get("/{policy_id}", summary="查看保单详情")
async def get_policy(policy_id: UUID, user_id: UserId, session: Session) -> PolicyResponse:
    policy = await PolicyService(session).get_user_policy(user_id, policy_id)
    if policy is None:
        raise HTTPException(status_code=404, detail="保单不存在")
    return policy


@router.get("/{policy_id}/claims", summary="查看指定保单的理赔进度")
async def list_policy_claims(
    user_id: UserId, session: Session, policy: Annotated[PolicyResponse, Depends(get_policy)],
) -> list[ClaimResponse]:
    return await ClaimService(session).list_user_claims(user_id, policy.id)
