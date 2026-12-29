from uuid import UUID

from langchain.tools import tool, ToolRuntime
from langgraph.config import get_stream_writer
from fastapi.encoders import jsonable_encoder

from app.agents.schemas import InsuranceAgentContext
from app.infra.database import AsyncSessionFactory
from app.modules.policies.service import PolicyService
from app.modules.claims.guides import get_claim_guide
from app.modules.claims.service import ClaimService


@tool
async def query_user_policies(
    runtime: ToolRuntime[InsuranceAgentContext],
):
    """查询当前用户拥有的保险保单。

    当用户询问自己的保单、保障情况，
    或需要判断某次事故是否可能理赔时使用。
    """

    # 1.从上下文获取当前用户ID
    user_id = runtime.context.user_id

    # 2.查询用户保单
    async with AsyncSessionFactory() as session:
        service = PolicyService(session)
        policies = await service.list_user_policies(user_id)

    if not policies:
        return {"message": "当前用户暂无保单。", "policies": []}

    # 3.转换为可序列化的脱敏保单摘要
    data = {"policies": jsonable_encoder(policies)}

    # 4.实时卡片和检查点中的工具消息使用同一份脱敏摘要
    writer = get_stream_writer()
    writer({"type": "additional_info", "data": data})

    # 5.返回给大模型
    return data


@tool
async def query_claim_progress(
    runtime: ToolRuntime[InsuranceAgentContext],
    policy_id: UUID | None = None,
):
    """查询当前用户的理赔记录及审核进度。

    Args:
        policy_id: 保单ID，不传则查询当前用户的全部理赔记录。
    """

    user_id = runtime.context.user_id

    async with AsyncSessionFactory() as session:
        service = ClaimService(session)

        claims = await service.list_user_claims(
            user_id=user_id,
            policy_id=policy_id,
        )

    if not claims:
        return {
            "message": "暂未查询到相关理赔记录。",
            "claims": [],
        }

    return {"claims": jsonable_encoder(claims)}


@tool
async def query_claim_guide(
    claim_type: str,
):
    """查询理赔申请流程和所需材料。

    Args:
        claim_type: 理赔类型，可选值为
        medical、accident、critical_illness、life。
    """

    return get_claim_guide(claim_type)