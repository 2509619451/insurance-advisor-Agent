from datetime import datetime
from uuid import UUID

from typing import Literal

from app.common.schemas import BaseSchema
from app.modules.policies.schemas import PolicyResponse
from pydantic import  Field, field_validator


class ChatThreadCreate(BaseSchema):
    """创建会话请求"""

    title: str = Field(default="新会话", min_length=1, max_length=200)
    #去除空格
    @field_validator("title", mode="before")
    @classmethod
    def normalize_title(cls, value: str) -> str:
        return value.strip()


class ChatThreadResponse(BaseSchema):
    """会话响应"""

    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ClauseSource(BaseSchema):
    """条款检索工具返回的单条引用来源。"""
    product_id: int
    clause_name: str
    section_path: list[str]
    content: str


class PolicyInfo(BaseSchema):
    policies: list[PolicyResponse]
    clause_sources: dict[str, ClauseSource] | None = None


class ChatMessageResponse(BaseSchema):
    """历史消息"""
    role: Literal["user", "assistant"]
    content: str
    additional_info: PolicyInfo | dict[str, ClauseSource] | None = None


class ChatHistoryResponse(BaseSchema):
    """会话历史响应"""
    thread_id: UUID
    messages: list[ChatMessageResponse]
    interrupt: dict | None = None