from decimal import Decimal
from typing import Annotated, Self

from pydantic import Field, model_validator

from app.common.schemas import BaseSchema


Budget = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


class InsurancePlanItemCreate(BaseSchema):
    product_id: int = Field(gt=0, le=2**63 - 1)
    product_name: str = Field(min_length=1, max_length=200, description="候选产品的原始名称")
    recommendation_reason: str = Field(min_length=1)
    annual_premium_budget: Budget | None = None


class InsurancePlanCreate(BaseSchema):
    plan_name: str = Field(min_length=1, max_length=120)
    summary: str | None = None
    insured_profile: dict[str, str | int | bool] = Field(default_factory=dict)
    annual_premium_budget: Budget | None = None
    items: list[InsurancePlanItemCreate] = Field(min_length=1, description="按推荐优先级排序")

    @model_validator(mode="after")
    def validate_items(self) -> Self:
        if len({item.product_id for item in self.items}) != len(self.items):
            raise ValueError("同一方案不能重复推荐同一产品")
        return self
