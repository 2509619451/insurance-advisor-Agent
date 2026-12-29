from uuid import UUID

from sqlalchemy import BigInteger, ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.common.models import Base, CreateAtMixin, UpdateAtMixin


class Application(Base, CreateAtMixin, UpdateAtMixin):
    """申请归属、进度索引和最终业务回执。检查点只负责节点恢复。"""

    __tablename__ = "workflow_applications"
    # 让 ORM 在写入时取回数据库生成的时间戳，便于异步接口直接返回最新进度。
    __mapper_args__ = {"eager_defaults": True}
    # 同一用户对同类申请重复使用请求 ID 时，数据库只允许创建一行。
    __table_args__ = (UniqueConstraint("user_id", "kind", "request_id"),)

    # 服务端生成的主键同时用于定位工作流线程、关联附件和最终业务记录。
    id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))
    request_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(32), default="draft")
    # 列表只读这份进度摘要，恢复时以 LangGraph 检查点中的实际中断为准。
    step: Mapped[str | None] = mapped_column(String(40))
    # 没有回执时存 SQL NULL。终态重放可直接返回这份结果，避免再次出单或建案。
    result: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))


class Document(Base, CreateAtMixin):
    """演示材料仅存在业务库中，不发送给模型或写入 LangGraph。"""

    __tablename__ = "workflow_documents"
    # 申请 ID 和材料类别组成联合主键，同一类别补传时替换旧文件。
    application_id: Mapped[UUID] = mapped_column(ForeignKey(Application.id), primary_key=True)
    category: Mapped[str] = mapped_column(String(32), primary_key=True)
    # deferred=True 避免查询材料清单时加载大块二进制内容。
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
