from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID
from langgraph.graph import MessagesState
from pydantic import BaseModel, Field

# 路由意图常量
Intent = Literal[
    "chitchat",
    "recommendation_plan",
    "premium",
    "claim",
    "human_handoff",
    "fallback",
]



@dataclass(frozen=True)
class InsuranceAgentContext:
    """只由服务端在校验会话归属后注入，不作为模型参数。"""
    user_id: int
    thread_id: UUID
    profile: str = ""


AdditionalInfo = dict[str, Any]


def merge_additional_info(
    left: dict[str, AdditionalInfo],
    right: dict[str, AdditionalInfo],
) -> dict[str, AdditionalInfo]:
    """按照AI消息id合并附加信息，不修改原始检查点。"""
    return {**left, **right}

class RouteResult(BaseModel):
    """意图识别结果"""

    intent: Intent = Field(description="本轮消息应该进入的工作流")
    reason: str = Field(description="判断该意图的理由")


class InsuranceAgentState(MessagesState):
    """保险顾问主Graph状态"""

    active_workflow: Intent     # 本轮对话激活的工作流
    previous_workflow: Intent   # 上一轮对话激活的工作流
    premium_draft: dict | None
    additional_info: Annotated[ # 记录AI回答中的引用来源信息
        dict[str, AdditionalInfo],
        merge_additional_info
    ]
