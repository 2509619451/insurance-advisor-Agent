from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import computed_field

from app.common.schemas import BaseSchema, MaskedNumber


CLAIM_STATUS_LABELS = {
    "submitted": "已提交",
    "reviewing": "审核中",
    "approved": "审核通过",
    "rejected": "审核未通过",
    "paid": "已赔付",
}


class ClaimResponse(BaseSchema):
    """进度查询不返回原始事故描述、病情或身份资料。"""

    id: UUID
    # 演示标记与审核状态分开，旧记录缺少标记时仍可读取。
    is_demo: bool = False
    policy_id: UUID | None
    product_name: str | None
    claim_number: MaskedNumber | None
    claim_type: str
    status: str
    amount: Decimal | None
    submitted_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def status_label(self) -> str:
        return CLAIM_STATUS_LABELS.get(self.status, "未知状态")
