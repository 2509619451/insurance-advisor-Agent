from typing import Literal, Self
from uuid import UUID

from langgraph.types import Interrupt
from pydantic import Field, model_validator

from app.common.schemas import BaseSchema


def plan_interrupt(pending: Interrupt) -> dict:
    """实时事件与历史消息使用同一个由 LangGraph 生成的确认 ID。"""
    return {**pending.value, "confirmation_id": pending.id}


class PlanDecision(BaseSchema):
    confirmation_id: str = Field(min_length=1)
    action: Literal["approve", "reject"]
    reject_reason: str | None = Field(default=None, max_length=1000)


class ChatRequest(BaseSchema):
    """一条新消息，或对当前待确认方案的决定。"""

    thread_id: UUID
    message: str | None = Field(default=None, min_length=1)
    decision: PlanDecision | None = None

    @model_validator(mode="after")
    def check_input(self) -> Self:
        if (self.message is None) == (self.decision is None):
            raise ValueError("message 和 decision 必须且只能提供一个")
        return self
