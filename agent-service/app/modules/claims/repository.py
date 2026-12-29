from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.policies.models import Policy
from app.modules.product.models import Product
from .models import Claim


class ClaimRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def list_user_claims(self, user_id: int):
        return await self._list_claims(user_id)

    async def _list_claims(self, user_id: int, policy_id: UUID | None = None):
        # 兼容未绑定保单的历史案件；已有保单的案件必须同时校验两张表的归属。
        stmt = (
            select(
                Claim.id, Claim.policy_id, Claim.claim_number, Claim.claim_type,
                # 在案件号脱敏前识别工作流生成的演示案件，尚无编号的历史记录按 False 处理。
                func.coalesce(Claim.claim_number.startswith("DEMO-CLM-"), False).label("is_demo"),
                Claim.status, Claim.amount, Claim.submitted_at, Claim.updated_at,
                Product.name.label("product_name"),
            )
            .outerjoin(Policy, Claim.policy_id == Policy.id)
            .outerjoin(Product, Product.id == func.coalesce(Policy.product_id, Claim.product_id))
            .where(
                Claim.user_id == user_id,
                or_(Claim.policy_id.is_(None), Policy.user_id == user_id),
            )
            .order_by(Claim.updated_at.desc(), Claim.id)
        )
        if policy_id is not None:
            stmt = stmt.where(Claim.policy_id == policy_id)
        return (await self.session.execute(stmt)).mappings().all()

    async def list_policy_claims(self, user_id: int, policy_id: UUID):
        return await self._list_claims(user_id, policy_id)
