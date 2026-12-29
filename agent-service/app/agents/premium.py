"""保费试算子图。追问使用普通聊天消息，由主图检查点保存本会话的草稿。"""
import re
from decimal import Decimal

from langchain.tools import tool
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, MessagesState, StateGraph

from app.infra.database import AsyncSessionFactory
from app.modules.premium.schemas import PremiumDraft, PremiumRequest
from app.modules.premium.service import estimate


@tool
async def calculate_premium(params: PremiumRequest) -> dict:
    """根据产品ID与用户明确提供的被保人条件查表试算。金额单位元，年交annual、20年交20y、终身lifetime。不得猜测缺失字段。"""
    async with AsyncSessionFactory() as session:
        result = await estimate(session, params)
        return result.model_dump(mode="json")


class PremiumState(MessagesState):
    premium_draft: dict | None
    result: dict


START_QUOTE = re.compile(r"^(?:请)?(?:帮我)?(?:保费试算|试算(?:一下)?(?:保费)?|算一下(?:保费|(?=产品)))")
CANCEL = {"取消试算", "退出试算", "取消", "不算了"}
HELP = ("请按示例分项输入，可分多轮补充：试算产品6，30岁，有社保，免赔额1万。"
        "也可以发送“取消试算”。")


def parse_field(part: str) -> tuple[str, object]:
    if m := re.fullmatch(r"产品(?:编号|ID)?[:：]?(\d{1,19})(?:的?保费)?", part, re.I):
        return "product_id", int(m[1])
    if m := re.fullmatch(r"(?:被保人|年龄|我)?(\d{1,3})周?岁", part):
        return "age", int(m[1])
    if part in ("男", "女", "男性", "女性"):
        return "gender", "male" if part.startswith("男") else "female"
    if part in ("无社保", "有社保", "没有社保"):
        return "social_security", "yes" if part == "有社保" else "no"
    if m := re.fullmatch(r"(?:职业)?([1-6])类(?:职业)?", part):
        return "occupation_class", m[1]
    if m := re.fullmatch(r"(保额|免赔额?)(\d{1,12}(?:\.\d{1,2})?)(万)?元?", part):
        amount = Decimal(m[2]) * (10000 if m[3] else 1)
        return "coverage_amount" if m[1] == "保额" else "deductible", str(amount)
    if m := re.fullmatch(r"(\d{1,2})年[交缴]", part):
        return "payment_period", m[1] + "y"
    if part in ("年交", "年缴", "趸交"):
        return "payment_period", "single" if part == "趸交" else "annual"
    if part in ("终身", "保终身", "保障终身"):
        return "coverage_period", "lifetime"
    if m := re.fullmatch(r"保障?(\d{1,2})年", part):
        return "coverage_period", m[1] + "y"
    raise ValueError


def collect(state: PremiumState) -> dict:
    message = state["messages"][-1].text.strip().rstrip("。！!？?")
    if message in CANCEL:
        return {"premium_draft": None, "result": {"message": "已取消试算。"}}
    draft = state.get("premium_draft") or {}
    if START_QUOTE.match(message):
        draft = {}
        message = START_QUOTE.sub("", message).lstrip("：:，, ")
    fields = {}
    try:
        message = re.sub(r"(?<=产品)\s+(?=\d)", "", message)
        for part in re.split(r"[，,、；;\s]+", message):
            if not part:
                continue
            key, value = parse_field(part)
            if key in fields:
                raise ValueError
            fields[key] = value
        if "product_id" in fields and "product_id" in draft and fields["product_id"] != draft["product_id"]:
            draft = {}
        merged = {**draft, **fields}
        PremiumDraft.model_validate(merged)
    except ValueError:
        return {"premium_draft": draft, "result": {"message": "本轮条件未识别或有冲突。" + HELP}}
    if "product_id" not in merged:
        return {"premium_draft": merged, "result": {"message": "请提供产品编号。" + HELP}}
    return {"premium_draft": merged, "result": {}}


async def price(state: PremiumState) -> dict:
    return {"result": await calculate_premium.ainvoke({"params": state["premium_draft"]})}


def reply(state: PremiumState) -> dict:
    result = state["result"]
    keep = result.get("status") in (None, "missing")
    return {"messages": [AIMessage(content=result["message"])],
            "premium_draft": state["premium_draft"] if keep else None}


def init_premium_workflow():
    builder = StateGraph(PremiumState)
    builder.add_node("collect", collect)
    builder.add_node("price", price)
    builder.add_node("reply", reply)
    builder.add_edge(START, "collect")
    builder.add_conditional_edges("collect", lambda s: "reply" if s["result"] else "price",
                                  ["reply", "price"])
    builder.add_edge("price", "reply")
    builder.add_edge("reply", END)
    return builder.compile()
