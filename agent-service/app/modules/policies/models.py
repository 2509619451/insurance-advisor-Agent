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
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.common.models import Base, CreateAtMixin, UpdateAtMixin
from app.modules.product.models import Product


class Policy(Base, CreateAtMixin, UpdateAtMixin):
    """用户保单，记录承保信息和投保时的保障快照。"""

    __tablename__ = "policies"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'active', 'expired', 'terminated')",
            name="chk_policies_status",
        ),
        Index("idx_policies_user_status_effective", "user_id", "status", desc("effective_at")),
        Index(
            "uk_policies_application_no",
            "application_no",
            unique=True,
            postgresql_where=text("application_no IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(BigInteger)
    product_id: Mapped[int] = mapped_column(ForeignKey(Product.id))
    policy_number: Mapped[str] = mapped_column(String(60), unique=True)
    application_no: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20), server_default="active")

    # 投保人、被保人及受益人信息
    holder_name: Mapped[str | None] = mapped_column(String(80))
    insured_name: Mapped[str | None] = mapped_column(String(80))
    insured_id_no_masked: Mapped[str | None] = mapped_column(String(40))
    insured_phone: Mapped[str | None] = mapped_column(String(40))
    beneficiary: Mapped[dict | list | None] = mapped_column(JSONB(none_as_null=True))

    # 保额、保费及投保时的快照
    coverage_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    premium_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    payment_frequency: Mapped[str | None] = mapped_column(String(30))
    policy_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    coverage_snapshot: Mapped[dict | list | None] = mapped_column(JSONB(none_as_null=True))

    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
