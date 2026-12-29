from decimal import Decimal
import json
from uuid import uuid5

from langchain.tools import ToolRuntime, tool
from fastapi.encoders import jsonable_encoder
from langgraph.config import get_stream_writer
from langgraph.types import interrupt

from app.agents.schemas import InsuranceAgentContext
from app.infra.database import AsyncSessionFactory
from app.modules.insurance_plans.schemas import InsurancePlanCreate
from app.modules.insurance_plans.service import InsurancePlanService, InvalidPlanError
from app.modules.product.models import Product
from app.modules.product.service import ProductService

@tool
async def query_candidate_products(
    categories: list[str],
    premium_min: Decimal | None = None,
    limit_per_category: int = 5
):
    """
    根据险种和保费条件查询可用于推荐的候选保险产品。当用户咨询具体保险产品或需要保险产品推荐时使用。

    Args:
        categories: 产品分类列表，可选值为 medical、critical_illness、life、accident。
        premium_min: 最低保费上限，可选参数，只返回最低保费小于该值的产品。
        limit_per_category: 每个险种最多返回的产品数量，可选参数，默认5。
    """

    async with AsyncSessionFactory() as session:
        # 1.初始化Service
        service = ProductService(session)
        # 2.调用Service，得到候选产品
        products: list[Product] = await service.list_candidates(
            categories,
            premium_min,
            limit_per_category
        )
        # 3.返回给AI，最好把Product处理成json返回
        return jsonable_encoder(products)


@tool
async def query_product_clause(
        query: str,
        k: int,
        product_id: int,
) -> str:
    """查询指定保险产品的条款内容。

    Args:
        query: 需要从保险条款中查询的问题。
        product_id: 保险产品ID。
    """
    from app.rag import retriever

    chunks = await retriever.retrieve(query, k, product_id)
    if not chunks:
        return "没有查询到相关保险条款。"

    # 同一轮可能检索多份保单，按知识块生成稳定编号，避免不同结果都从 ref-001 开始。
    sources = {
        f"ref-{chunk.id.hex[:12]}": {
            "product_id": chunk.product_id,
            "clause_name": chunk.clause_name,
            "section_path": chunk.section_path,
            "content": chunk.content,
        }
        for chunk in chunks
    }
    writer = get_stream_writer()
    writer({"type": "additional_info", "data": sources})
    # 以JSON格式返回
    return json.dumps(sources, ensure_ascii=False)


@tool
async def save_insurance_plan(
    plan: InsurancePlanCreate,
    runtime: ToolRuntime[InsuranceAgentContext],
) -> dict[str, str]:
    """单独调用此工具，请用户确认后保存保险推荐方案。保存不代表投保。"""
    if len(runtime.state["messages"][-1].tool_calls) != 1:
        return {"message": "未保存。请单独调用一次 save_insurance_plan 提交一份方案。"}

    # 恢复时工具会从头执行，写库必须放在 interrupt 之后。
    decision = interrupt({
        "plan": plan.model_dump(mode="json"),
        "confirm_info": "是否确认保存这份保险推荐方案？",
        "action": ["approve", "reject"],
    })
    if decision.get("action") != "approve":
        reason = decision.get("reject_reason") or "未填写原因"
        return {"message": f"用户取消保存保险方案，原因：{reason}"}

    context = runtime.context
    plan_id = uuid5(context.thread_id, f"{context.user_id}:{decision['confirmation_id']}")
    try:
        async with AsyncSessionFactory.begin() as session:
            await InsurancePlanService(session).create_plan(context.user_id, plan, plan_id)
    except InvalidPlanError as exc:
        return {"message": f"方案未保存：{exc}"}
    return {"plan_id": str(plan_id), "message": "保险方案保存成功"}


