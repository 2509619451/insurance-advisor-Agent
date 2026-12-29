from langchain_core.messages import AIMessage, BaseMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import StateGraph,END
from langgraph.types import Command
from .intent_router import intent_router
from app.agents.schemas import InsuranceAgentContext, InsuranceAgentState, Intent
from .chitchat import init_chitchat_agent
from .insurance_advisor import init_insurance_agent
from .claim_advisor import init_claim_agent
from .premium import START_QUOTE, init_premium_workflow
# 一、定义节点

# 1.路由节点
async def route_node(
    state: InsuranceAgentState,
) -> Command[Intent]:
    """显式试算和补充参数直接进入子图，无需模型参与计算。"""
    # 1.获取active_workflow，也就是上一轮会话的工作流
    previous_workflow = state.get("active_workflow", "")
    message = state["messages"][-1].text.strip()
    # 明确的办理指令直接提示页面入口。用户在页面启动申请，聊天消息本身不会创建订单或案件。
    if message.rstrip("。！!") in {"我要投保", "申请投保", "投保申请", "我要申请投保", "我要申请理赔", "我要理赔", "理赔申请", "申请理赔"}:
        kind = "理赔" if "理赔" in message else "投保"
        return Command(update={
            "messages": [AIMessage(f"点击顾问页的「投保与理赔」，选择「{kind}申请」即可开始或继续办理。"
                                   "当前为演示环境，请只使用虚构资料。")],
            "active_workflow": "claim" if kind == "理赔" else "recommendation_plan",
            "previous_workflow": previous_workflow, "premium_draft": None,
        }, goto=END)
    # 新业务交回意图路由，避免未完成的试算拦截报案或转人工。
    new_topic = any(word in message for word in ("理赔", "报案", "保单", "人工", "推荐", "条款", "投诉"))
    if START_QUOTE.match(message) or (state.get("premium_draft") is not None and not new_topic):
        return Command(update={"previous_workflow": previous_workflow, "active_workflow": "premium"},
                       goto="premium")
    # 2.获取上轮AI消息
    previous_ai_message = find_previous_ai_message(state['messages'])
    # 3.拼接上下文
    context = f"上轮对话工作流:{previous_workflow}\n上轮对话AI回复:{previous_ai_message}"
    # 4.意图识别
    result = await intent_router.route(state['messages'][-1].content, context)

    # 4.1.返回str，说明是寒暄，直接返回固定回复，跳至END
    if isinstance(result, str):
        return Command(
            update={
                "messages": [AIMessage(content=result)],
                "previous_workflow": previous_workflow,
                "active_workflow": "chitchat",
                "premium_draft": None,
            },
            goto=END,
        )

    # 4.2.返回RouteResult，记录上轮工作流、本轮工作流
    return Command(
        update={
            "previous_workflow": previous_workflow,
            "active_workflow": result.intent,
            "premium_draft": None,
        },
        goto=result.intent,
    )

def find_previous_ai_message(messages: list[BaseMessage]) -> str:
    """查找本轮用户消息之前最近一条可展示的AI回复"""

    for message in reversed(messages[:-1]):
        # 跳过非AIMessage
        if not isinstance(message, AIMessage):
            continue
        # 跳过工具消息
        if message.tool_calls:
            continue
        # 如果是正常AIMessage，直接返回
        if message.text:
            return message.text
    # 如果是空消息
    return ""


# 5.人工节点
def human_handoff_node(state: InsuranceAgentState) -> dict:
    return {"messages": [AIMessage("已记录转人工请求，后续可接入人工客服系统。")]}


# 6.fallback节点
def fallback_node(state: InsuranceAgentState) -> dict:
    return {"messages": [AIMessage("我还不能确定你的需求，请说明是想咨询保险、推荐方案、查询保单还是了解理赔。")]}

# 二、定义主Graph

def init_insurance_orchestrator(
    checkpointer: AsyncPostgresSaver,
):
    """初始化保险顾问主graph"""
    builder = StateGraph(InsuranceAgentState, context_schema=InsuranceAgentContext)
    builder.add_node("route", route_node)#路由节点
    builder.add_node("chitchat", init_chitchat_agent())#闲聊节点
    builder.add_node("recommendation_plan", init_insurance_agent())#保险推荐节点
    builder.add_node("claim", init_claim_agent())#理赔节点
    builder.add_node("premium", init_premium_workflow())
    builder.add_node("human_handoff", human_handoff_node)
    builder.add_node("fallback", fallback_node)

    builder.set_entry_point("route")
    builder.add_edge("chitchat",END)
    builder.add_edge("recommendation_plan", END)
    builder.add_edge("claim", END)
    builder.add_edge("premium", END)
    builder.add_edge("human_handoff", END)
    builder.add_edge("fallback", END)

    return builder.compile(checkpointer=checkpointer)
