"""工作流只接受当前中断对应的结构化输入，不依赖模型路由。"""
from datetime import UTC, datetime, timedelta
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, RetryPolicy, interrupt

from .business import Context, MATERIALS


# 两个图共用字段定义，每个节点只返回本步发生变化的字段。
# total=False 允许投保图省略材料字段，也允许理赔图省略报价字段。
class State(TypedDict, total=False):
    # 业务申请 ID 在整个流程中保持不变，每次中断则会生成新的确认 ID。
    application_id: str
    # options 是服务端给出的候选快照，choice 保存用户选中的完整记录。
    options: list[dict]
    choice: dict
    # 退回修改时回填上次提交的表单，同时展示上一次试算错误。
    form: dict
    error: str | None
    # 投保专用。确认报价和模拟支付时都要核对有效期。
    quote: dict
    expires_at: str
    # 理赔专用。只记录已上传的材料类别，文件内容留在业务库。
    documents: list[str]
    status: str


async def load_policies(state: State, runtime: Runtime[Context]):
    # 理赔入口从请求上下文获取申请所属用户的保单，包括可能涉及历史事故的过期保单。
    return {"options": await runtime.context.policies()}


async def load_products(state: State, runtime: Runtime[Context]):
    # 投保入口查询可试算的产品，并带上当前用户可关联的方案项。
    return {"options": await runtime.context.products()}

#路由
def select_target(state: State):
    # 两个入口分别返回同一类型的候选项。保单带 policy_id，产品带 plan_code。
    choices = state["options"]
    if not choices:
        return Command(goto="unavailable")
    claim = "policy_id" in choices[0]
    kind = "select_policy" if claim else "select_product"
    # 首次执行时暂停并返回选项。恢复时节点从头执行，interrupt 返回本次选择。
    # 暂停前只读状态，避免恢复时重复写库。
    answer = interrupt({"kind": kind, "options": choices})
    if answer.get("action") == "reject":
        return Command(goto="cancel")
    # 接口已校验提交的标识组合。名称、险种等展示字段从原候选项取回。
    choice = next(option for option in choices if all(option[k] == v for k, v in answer.items()))
    return Command(update={"choice": choice}, goto="accident_form" if claim else "insured_form")


async def unavailable(state: State, runtime: Runtime[Context]):
    # 没有可选项时保存结束原因，避免前端一直等待一个无法完成的选择。
    return await runtime.context.finish("blocked", {"message": "暂无可选保单或可试算产品"})


def collect(state: State):
    # 首次进入和退回修改都走同一个表单节点，前端按 kind 决定显示哪些输入框。
    claim = "policy_id" in state["choice"]
    form = interrupt({
        "kind": "accident_form" if claim else "insured_form", "choice": state["choice"],
        "form": state.get("form", {}), "error": state.get("error"),
    })
    if form.get("action") == "reject":
        return Command(goto="cancel")
    # 提交新表单后清除旧错误。修改过的内容必须重新检查材料或重新试算。
    return Command(update={"form": form, "error": None}, goto="check_materials" if claim else "quote")


async def check_materials(state: State, runtime: Runtime[Context]):
    # 每次补交后重新查询数据库，避免使用浏览器或旧检查点中的材料清单。
    return {"documents": await runtime.context.documents()}


def material_route(state: State):
    # 用险种必需类别减去已上传类别。差集为空时才进入确认页。
    required = MATERIALS[state["choice"]["category"]]
    return "materials" if required.keys() - set(state["documents"]) else "confirm"


def materials(state: State):
    # 文件通过独立上传接口保存。用户点击检查后，图才从这里恢复并重新核对材料。
    answer = interrupt({"kind": "materials", "required": MATERIALS[state["choice"]["category"]]})
    return Command(goto="cancel" if answer["action"] == "reject" else "check_materials")


async def quote(state: State, runtime: Runtime[Context]):
    # 试算条件不足时带着原因退回原表单，成功时将报价和截止时间一起存入检查点。
    result, error = await runtime.context.quote(state["choice"], state["form"])
    if error:
        return Command(update={"error": error}, goto="insured_form")
    return Command(update={"quote": result,
                           "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat()},
                   goto="confirm")


def confirm(state: State):
    # 直接展示已核对的表单和业务数据，用户的决定只控制下一步。
    choice = state["choice"]
    claim = "policy_id" in choice
    summary = {"choice": choice, "form": state["form"]}
    if claim:
        # 日期均为 YYYY-MM-DD。日期超出保障期只提示人工核实，流程不会自动拒赔。
        day = state["form"]["accident_date"]
        if day < choice["start"] or (choice["end"] and day > choice["end"]):
            summary["notice"] = "出险日期不在所示保障期间内，需人工核实，不代表拒赔。"
        summary["materials"] = list(MATERIALS[choice["category"]].values())
    else:
        summary.update(quote=state["quote"], expires_at=state["expires_at"])
    answer = interrupt({"kind": "claim_confirmation" if claim else "order_confirmation", **summary})
    # 用户可能在确认页停留很久，恢复后再读取当前时间检查报价。
    if not claim and answer["action"] == "approve" and datetime.now(UTC) >= datetime.fromisoformat(state["expires_at"]):
        return Command(goto="insured_form", update={"error": "试算已过期，请重新试算并确认"})
    # 修改会重新走表单和校验。确认理赔可以建案，确认投保还需单独模拟支付。
    destinations = {
        "reject": "cancel",
        "edit": "accident_form" if claim else "insured_form",
        "approve": "submit_claim" if claim else "payment",
    }
    return Command(goto=destinations[answer["action"]])


def payment(state: State):
    # 到达这个中断后，接口层会保存待支付订单。只有 simulate_pay 才会进入出单节点。
    answer = interrupt({"kind": "demo_payment", "choice": state["choice"],
                        "quote": state["quote"], "expires_at": state["expires_at"]})
    return Command(goto="issue" if answer["action"] == "simulate_pay" else "cancel")


async def issue(state: State, runtime: Runtime[Context]):
    # 业务层返回 None 表示需要重新报价，已有终态回执时结束工作流。
    result = await runtime.context.issue(state)
    if result is None:
        return Command(goto="insured_form", update={"error": "试算已过期或费率变更，请重新试算并确认"})
    return Command(goto=END, update=result)


async def submit_claim(state: State, runtime: Runtime[Context]):
    # 案件创建和终态回执在同一笔业务事务提交。
    return await runtime.context.submit_claim(state)


async def cancel(state: State, runtime: Runtime[Context]):
    # 所有可取消的中断共用一个出口，由业务层清理附件或关闭待支付订单。
    return await runtime.context.cancel()


# 仅对无副作用的读取重试。业务写入的恢复由申请行锁和同事务回执保护。
READ_RETRY = RetryPolicy(max_attempts=3, retry_on=(TimeoutError, ConnectionError))


def build_workflows(checkpointer):
    # 分别编译两张图。共享检查点存储，接口层按业务类型和申请 ID 隔离执行历史。
    graphs = {}
    for kind in ("claim", "insurance"):
        claim = kind == "claim"
        form = "accident_form" if claim else "insured_form"
        # State 随检查点保存，Context 中的数据库会话和申请行在每次请求时重新注入。
        graph = StateGraph(State, context_schema=Context)
        graph.add_node("load", load_policies if claim else load_products, retry_policy=READ_RETRY)
        # destinations 用于绘制可能的路径，实际分支由节点返回的 Command.goto 决定。
        graph.add_node("select", select_target, destinations=(form, "cancel", "unavailable"))
        graph.add_node(form, collect, destinations=("check_materials" if claim else "quote", "cancel"))
        graph.add_node("confirm", confirm, destinations=(form, "cancel", "submit_claim" if claim else "payment"))
        graph.add_node("cancel", cancel)
        graph.add_node("unavailable", unavailable)
        # 固定边让两张图都先加载候选项，再等待用户选择。
        graph.add_edge(START, "load")
        graph.add_edge("load", "select")
        graph.add_edge("unavailable", END)
        graph.add_edge("cancel", END)
        if claim:
            graph.add_node("check_materials", check_materials, retry_policy=READ_RETRY)
            graph.add_node("materials", materials, destinations=("cancel", "check_materials"))
            # 材料不全时回到上传节点等待用户操作，避免在图内反复空查。
            graph.add_conditional_edges("check_materials", material_route, ["materials", "confirm"])
            graph.add_node("submit_claim", submit_claim)
            graph.add_edge("submit_claim", END)
        else:
            # 投保路径由试算、确认、模拟支付和出单组成，报价失效时可退回表单。
            graph.add_node("quote", quote, retry_policy=READ_RETRY, destinations=(form, "confirm"))
            graph.add_node("payment", payment, destinations=("cancel", "issue"))
            graph.add_node("issue", issue, destinations=(form, END))
        graphs[kind] = graph.compile(checkpointer=checkpointer, name=f"{kind}_application")
    return graphs
