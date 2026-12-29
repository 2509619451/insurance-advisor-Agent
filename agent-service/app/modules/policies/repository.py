from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.product.models import Product
from .models import Policy


class PolicyRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def _user_policies(user_id: int):
        # 已停售产品和过期保单仍可能涉及保障期内发生的事故。
        return (
            select(
                Policy.id, Policy.product_id, Policy.policy_number, Policy.status,
                # 在保单号脱敏前识别模拟出单记录，前端凭这个布尔值展示演示标记。
                Policy.policy_number.startswith("DEMO-POL-").label("is_demo"),
                Policy.insured_name, Policy.insured_phone, Policy.effective_at, Policy.expires_at,
                Policy.coverage_amount, Policy.premium_amount, Policy.payment_frequency,
                Product.name, Product.category, Product.insurer,
            )
            .join(Product, Policy.product_id == Product.id)
            .where(Policy.user_id == user_id)
        )

    async def list_user_policies(self, user_id: int):
        stmt = self._user_policies(user_id).order_by(Policy.effective_at.desc(), Policy.id)
        return (await self.session.execute(stmt)).mappings().all()

    async def get_user_policy(self, user_id: int, policy_id: UUID):
        stmt = self._user_policies(user_id).where(Policy.id == policy_id)
        return (await self.session.execute(stmt)).mappings().one_or_none()
