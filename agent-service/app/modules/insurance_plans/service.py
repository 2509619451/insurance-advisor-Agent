from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.product.models import Product
from .models import InsurancePlan, InsurancePlanItem
from .schemas import InsurancePlanCreate


class InvalidPlanError(ValueError):
    """用户确认的草稿与在售产品或预算不符。"""


class InsurancePlanService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_plan(self, user_id: int, data: InsurancePlanCreate, plan_id: UUID) -> UUID:
        # 调用方开启事务。恢复执行时可能重放工具，同一确认只能写入一次。
        stmt = insert(InsurancePlan).values(
            id=plan_id, user_id=user_id, **data.model_dump(exclude={"items"})
        ).on_conflict_do_nothing(index_elements=[InsurancePlan.id]).returning(InsurancePlan.id)
        if await self.session.scalar(stmt) is None:
            return plan_id

        products = await self.session.scalars(
            select(Product).where(
                Product.id.in_([item.product_id for item in data.items]),
                Product.status == "active",
            ).with_for_update(read=True)
        )
        by_id = {product.id: product for product in products}
        total = Decimal(0)
        for priority, item in enumerate(data.items, start=1):
            product = by_id.get(item.product_id)
            if product is None or product.name != item.product_name:
                raise InvalidPlanError("产品不存在、已停售或名称不匹配，请重新查询候选产品。")
            budget = item.annual_premium_budget
            minimum = product.min_premium
            if budget is not None and minimum is not None and budget < minimum:
                raise InvalidPlanError(f"{product.name} 的预算低于最低参考保费。")
            if data.annual_premium_budget is not None and budget is None and minimum is None:
                raise InvalidPlanError(f"缺少 {product.name} 的年缴预算，无法核对总预算。")
            total += budget if budget is not None else (minimum or Decimal(0))
            self.session.add(InsurancePlanItem(
                id=uuid4(), plan_id=plan_id, priority=priority, product_id=product.id,
                recommendation_reason=item.recommendation_reason, annual_premium_budget=budget,
            ))
        if data.annual_premium_budget is not None and total > data.annual_premium_budget:
            raise InvalidPlanError("各产品预算之和超出方案年缴总预算。")
        return plan_id
