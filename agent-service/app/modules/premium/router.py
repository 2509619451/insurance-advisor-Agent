from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.database import get_session
from .schemas import PremiumRequest, PremiumResult
from .service import estimate

router = APIRouter(prefix="/api/v1/premiums", tags=["保费试算"])


@router.post("/estimate", summary="按启用的费率表试算，不创建订单")
async def estimate_premium(body: PremiumRequest, session: AsyncSession = Depends(get_session)) -> PremiumResult:
    return await estimate(session, body)
