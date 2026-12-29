from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    desc,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.common.models import Base, UpdateAtMixin
from app.modules.policies.models import Policy
from app.modules.product.models import Product


class Claim(Base, UpdateAtMixin):
    """理赔案件，以 submitted_at 记录申请时间，updated_at 记录进度更新时间。"""

    __tablename__ = "claims"
    __table_args__ = (
        CheckConstraint(
            "claim_type IN ('medical', 'accident', 'critical_illness', 'life')",
            name="chk_claims_type",
        ),
        CheckConstraint(
            "status IN ('submitted', 'reviewing', 'approved', 'rejected', 'paid')",
            name="chk_claims_status",
        ),
        Index("idx_claims_user", "user_id"),
        Index("idx_claims_user_policy_updated", "user_id", "policy_id", desc("updated_at")),
        Index(
            "uk_claims_claim_number",
            "claim_number",
            unique=True,
            postgresql_where=text("claim_number IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(BigInteger)
    policy_id: Mapped[UUID | None] = mapped_column(ForeignKey(Policy.id))
    product_id: Mapped[int | None] = mapped_column(ForeignKey(Product.id))
    claim_number: Mapped[str | None] = mapped_column(String(60))
    claim_type: Mapped[str] = mapped_column(String(50))

    # 可能是申请金额或已赔付金额，不能仅凭该字段判断是否已赔付。
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), server_default="submitted")
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
