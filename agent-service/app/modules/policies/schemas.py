from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import field_validator

from app.common.schemas import BaseSchema, MaskedNumber


class PolicyProduct(BaseSchema):
    name: str
    category: str
    insurer: str


class PolicyResponse(BaseSchema):
    """接口、模型工具和保单卡片共用的脱敏摘要。"""

    id: UUID
    product_id: int
    # 旧会话的保单卡片没有此字段，默认值允许恢复这些历史消息。
    is_demo: bool = False
    product: PolicyProduct
    policy_number: MaskedNumber
    status: str
    insured_name: str | None
    insured_phone: MaskedNumber | None
    effective_at: datetime
    expires_at: datetime | None
    coverage_amount: Decimal | None
    premium_amount: Decimal | None
    payment_frequency: str | None

    @field_validator("insured_name")
    @classmethod
    def mask_name(cls, value: str | None) -> str | None:
        if not value:
            return None
        return value[0] + "**" if len(value) > 1 and value[0] != "*" else "**"
