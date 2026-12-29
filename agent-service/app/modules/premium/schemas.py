from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


Money = Annotated[Decimal, Field(max_digits=14, decimal_places=2, ge=0)]


# 聊天试算和投保表单复用同一套参数约束，产品和计划由各自的入口提供。
class PremiumFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    age: int | None = Field(None, ge=0, le=120, strict=True)
    gender: Literal["male", "female"] | None = None
    social_security: Literal["yes", "no"] | None = None
    occupation_class: str | None = Field(None, pattern=r"^[1-6]$")
    coverage_amount: Money | None = Field(None, gt=0, description="保额，元")
    deductible: Money | None = Field(None, description="免赔额，元")
    payment_period: str | None = Field(None, pattern=r"^(annual|single|[1-9][0-9]?y)$")
    coverage_period: str | None = Field(None, pattern=r"^(lifetime|[1-9][0-9]?y)$")


# 聊天可以分轮补齐参数，草稿阶段允许尚未选择产品。
class PremiumDraft(PremiumFields):
    product_id: int | None = Field(None, gt=0, le=2**63 - 1, strict=True)
    plan_code: str = Field(default="standard", min_length=1, max_length=80)


# 进入费率查询前必须有明确的产品 ID。
class PremiumRequest(PremiumDraft):
    product_id: int = Field(gt=0, le=2**63 - 1, strict=True)


class PremiumResult(BaseModel):
    status: Literal["missing", "unavailable", "calculated"]
    message: str
    missing: list[str] = Field(default_factory=list)
    total_premium: Decimal | None = None
    currency: Literal["CNY"] = "CNY"
    rate_item_id: str | None = None
    source_file: str | None = None
    source_page: int | None = None
    formula: str | None = None
