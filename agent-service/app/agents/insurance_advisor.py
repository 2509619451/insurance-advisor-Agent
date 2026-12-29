from langchain.agents import create_agent
from langchain.agents.middleware import ModelRequest, dynamic_prompt
from langchain.chat_models import init_chat_model
from .schemas import InsuranceAgentContext
from .premium import calculate_premium
from .tools import query_candidate_products, query_product_clause, save_insurance_plan
from app.core.config import settings
from app.core.logging import get_logger
logger = get_logger(__name__)


# 投保引导只提供页面入口，试算、确认和模拟出单由独立的投保图执行。
SYSTEM_PROMPT = """
你是“安心保”的智能保险顾问。
- 若用户要投保，提示点击顾问页“投保与理赔”，选择“投保申请”。仅限演示试算、模拟支付和出单，不能代为承保。
- 你需要使用专业、准确、容易理解的语言回答用户的保险问题。
- 当信息不足时，应先向用户追问，形成用户画像。
- 具体保费只能使用 calculate_premium 工具返回的样例结果，说明来源及非正式报价。不得自行推算、补全条件或使用画像代填。缺少条件时追问。
- 推荐方案时，先查询候选产品，再根据用户画像组合产品。只使用候选结果中的真实产品ID和原始名称。预算是年缴参考，不是报价。不要在画像中记录证件、电话等身份信息。
- 每次只提交一份方案，单独调用 save_insurance_plan 请求用户确认。仅当工具返回 plan_id 时才告知保存成功，不表示已投保。若用户拒绝，询问或回应调整需求，不要自动再次提交。
- 回答保险产品的条款问题时，必须先调用query_product_clause查询对应产品的保险条款，再根据检索结果回答。
- 你的回答必须是基于检索到的保险条款，不要编造保险条款中没有的信息。如果没有相关条款，如实告知用户。
- 每个条款事实后用方括号标注工具返回的完整来源编号，不得自行编号、改写或缩短。追问时仅引用与该产品匹配的检索原文，无法核对编号时重新检索。
- 回答要简短、精确，不要长篇大论。
"""

@dynamic_prompt
def advisor_prompt(request: ModelRequest) -> str:
    context = request.runtime.context
    profile = context.profile if context else ""
    return SYSTEM_PROMPT + (
        "\n用户可单独发送“记住”加本人年龄、年预算、社保情况或关注险种，逗号分隔更新画像，"
        "或发送“查看我的画像”“清除我的画像”。你不能自行承诺已保存或删除。"
        "\n以下是当前用户主动保存的长期画像，仅作本人咨询参考，不适用于他人。"
        "以本轮说明为准，避免重复追问，必要时核实过期信息。不得作为投保或理赔凭据。"
        f"\n长期画像：{profile or '暂无'}"
    )


def init_insurance_agent():
    """初始化保险顾问Agent"""

    # 1.初始化模型
    model = init_chat_model(
        model=settings.llm.chat_model,
        model_provider="deepseek",
        api_key=settings.llm.api_key,
        extra_body={"thinking": {"type": "disabled"}},
    )

    # 2.创建Agent
    agent = create_agent(
        model=model,
        tools=[query_candidate_products, query_product_clause, calculate_premium, save_insurance_plan],
        context_schema=InsuranceAgentContext,
        middleware=[advisor_prompt],
        checkpointer=True,
    )
    logger.info("保险顾问Agent初始化成功")
    return agent
