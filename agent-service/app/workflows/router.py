"""独立申请接口。每次推进都在申请行锁内核对当前 LangGraph 中断。"""
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from langgraph.types import Command
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.infra.database import get_session
from app.modules.insurance_plans.models import InsurancePlan, InsurancePlanItem

from .business import Context
from .models import Application, Document
from .schemas import ApplicationView, FORMS, Resume, Start

router = APIRouter(prefix="/api/v1", tags=["演示申请工作流"])
# 沿用项目的演示用户头。它能用于筛选用户数据，但不能替代正式身份认证。
User = Annotated[int, Header(alias="x-user-id", gt=0)]
DB = Annotated[AsyncSession, Depends(get_session)]
Kind = Literal["claim", "insurance"]


def view(row, pending=None):
    # 列表只返回申请摘要。详情额外携带当前中断，前端据此恢复交互。
    return ApplicationView(application_id=row.id, workflow_type=row.kind, status=row.status,
                           current_step=row.step, updated_at=row.updated_at,
                           interrupt=pending, result=row.result)


def validate_answer(pending, body: Resume):
    # 先对比中断 ID，阻止旧页面或重复点击把上一步答案交给新节点。
    if not pending or pending.id != body.confirmation_id:
        raise HTTPException(409, "这一步已处理或变更，请刷新申请")
    prompt = pending.value
    try:
        # 按当前节点校验，转成 JSON 兼容的 UUID、日期和金额字符串再交给图。
        answer = FORMS[prompt["kind"]].model_validate(body.data).model_dump(mode="json", exclude_none=True)
    except ValidationError as error:
        detail = error.errors(include_input=False)[0]
        raise HTTPException(422, f"{'.'.join(map(str, detail['loc']))} {detail['msg']}") from error
    # 同时匹配所有标识，防止将不同候选项的产品、费率计划和方案项拼在一起。
    if "options" in prompt:
        if prompt["kind"] == "select_product":
            # 无方案项时也要匹配空值，避免缺省 item_id 时选中已有方案。
            answer.setdefault("item_id", None)
        if not any(all(option.get(k) == v for k, v in answer.items()) for option in prompt["options"]):
            raise HTTPException(422, "请选择本次申请提供的保单或产品")
    return answer


async def locked(db, uid, kind, key):
    # 同时校验归属和流程类型，并用行锁串行处理同一份申请的并发请求。
    # 等待用户操作期间没有跨请求的数据库锁。
    row = await db.scalar(select(Application).where(
        Application.id == key, Application.user_id == uid, Application.kind == kind
    ).with_for_update())
    if row is None:
        raise HTTPException(404, "申请不存在")
    return row


async def advance(request, db, row, *, action="read", body=None, upload=None):
    # 一次请求最多推进到下一个中断或终态。已有回执时直接返回，避免重放写入。
    if row.result is not None:
        if action == "upload":
            raise HTTPException(409, "申请已结束")
        return view(row)
    graph = request.app.state.workflows[row.kind]
    # 两张申请图与聊天图共用检查点，独立线程确保不同申请的表单不会互相覆盖。
    config = {"configurable": {"thread_id": f"{row.kind}:{row.id}"}}
    ctx = Context(db, row)
    snap = await graph.aget_state(config)
    pending = next(iter(snap.interrupts), None)
    if action == "upload":
        # 上传只更新附件记录，用户可以在同一个中断里分多次补齐材料。
        category, confirmation_id, raw = upload
        if not pending or pending.id != confirmation_id or pending.value["kind"] != "materials":
            raise HTTPException(409, "当前不在材料上传步骤")
        if category not in pending.value["required"]:
            raise HTTPException(422, "不支持的材料类别")
        # 同一申请同一类别的文件只保留一份，重新上传会覆盖旧内容。
        await db.execute(insert(Document).values(application_id=row.id, category=category, content=raw)
                         .on_conflict_do_update(index_elements=["application_id", "category"],
                                                set_={"content": raw}))
    # 取消也必须匹配当前中断，避免较早打开的页面取消已推进的申请。
    elif action == "cancel":
        if not pending or pending.id != body.confirmation_id:
            raise HTTPException(409, "申请步骤已变化，请刷新后再取消")
        await graph.ainvoke(Command(resume={pending.id: {"action": "reject"}}), config, context=ctx)
    # 将校验后的数据交给指定的 interrupt。恢复时图会重新执行被中断的节点。
    elif action == "resume":
        answer = validate_answer(pending, body)
        await graph.ainvoke(Command(resume={pending.id: answer}), config, context=ctx)
    elif action in ("start", "retry") and not pending:
        # 节点异常或进程退出后，从最后一个已持久化的节点继续。
        # 已有检查点时传 None 接续执行，只有首次启动才提供初始 State。
        initial = None if snap.values else {"application_id": str(row.id)}
        await graph.ainvoke(initial, config, context=ctx)

    if row.result is not None:
        return view(row)
    # 图执行后中断 ID 可能已改变，必须重新读取快照再回给前端。
    if action in ("start", "resume", "retry", "cancel"):
        snap = await graph.aget_state(config)
        pending = next(iter(snap.interrupts), None)
    prompt = None
    if pending:
        # 复制中断内容后再补充界面数据，保持原始检查点内容不变。
        prompt = {**pending.value, "confirmation_id": pending.id}
        if prompt["kind"] == "materials":
            # 附件独立保存，刷新或补传后要查最新类别。
            prompt["uploaded"] = await ctx.documents()
        # 检查点和订单分开提交。若图已暂停在支付页但业务进度尚未更新，可在这里补写订单。
        elif prompt["kind"] == "demo_payment" and row.step != "demo_payment":
            await ctx.prepare_order(snap.values)
        # 报价失效退回表单时，同步关闭上一轮的待支付订单。
        elif prompt["kind"] == "insured_form" and row.step == "demo_payment":
            await ctx.void_order()
        row.step = prompt["kind"]
        row.status = "interrupted"
    else:
        # 既没有终态回执也没有待答中断时，前端可以请求从已记录的执行位置恢复。
        row.status, row.step = "retryable", None
    # 刷新数据库生成的更新时间，避免返回旧时间或在序列化期间触发异步查询。
    if db.is_modified(row):
        await db.flush()
        await db.refresh(row)
    response = view(row, prompt)
    await db.commit()
    return response


@router.post("/{kind}-applications")
async def start(kind: Kind, body: Start, request: Request, user_id: User, db: DB) -> ApplicationView:
    # 通过唯一约束处理并发创建，随后按原请求 ID 取回同一份申请。
    stmt = insert(Application).values(id=uuid4(), user_id=user_id, kind=kind, request_id=body.request_id)
    await db.execute(stmt.on_conflict_do_nothing(index_elements=["user_id", "kind", "request_id"]))
    # 先持久化归属，重复创建和进程重启均可找到同一个线程。
    await db.commit()
    row = await db.scalar(select(Application).where(
        Application.user_id == user_id, Application.kind == kind,
        Application.request_id == body.request_id).with_for_update())
    return await advance(request, db, row, action="start")


@router.get("/{kind}-applications")
async def applications(kind: Kind, user_id: User, db: DB) -> list[ApplicationView]:
    # 只查业务表生成「我的申请」，避免逐个加载完整的 LangGraph 检查点。
    rows = await db.scalars(select(Application).where(
        Application.user_id == user_id, Application.kind == kind).order_by(Application.updated_at.desc()))
    return [view(row) for row in rows]


@router.get("/{kind}-applications/{key}")
async def progress(kind: Kind, key: UUID, request: Request, user_id: User, db: DB) -> ApplicationView:
    # 刷新页面时读取最新进度和中断，不代替用户回答当前问题。
    return await advance(request, db, await locked(db, user_id, kind, key))


@router.post("/{kind}-applications/{key}/resume")
async def resume(kind: Kind, key: UUID, body: Resume, request: Request, user_id: User, db: DB) -> ApplicationView:
    # 提交表单或确认决定。工作流类型和申请 ID 来自路径，下一步由图决定。
    return await advance(request, db, await locked(db, user_id, kind, key), action="resume", body=body)


@router.post("/{kind}-applications/{key}/cancel")
async def cancel(kind: Kind, key: UUID, body: Resume, request: Request, user_id: User, db: DB) -> ApplicationView:
    # 将取消转换为当前节点的 reject 分支，复用图中的清理逻辑。
    return await advance(request, db, await locked(db, user_id, kind, key), action="cancel", body=body)


@router.post("/{kind}-applications/{key}/retry")
async def retry(kind: Kind, key: UUID, request: Request, user_id: User, db: DB) -> ApplicationView:
    # 仅接续没有待答中断的流程。若仍有待办，返回该步骤供用户处理。
    return await advance(request, db, await locked(db, user_id, kind, key), action="retry")


@router.post("/claim-applications/{key}/documents")
async def upload_document(key: UUID, category: str, confirmation_id: str, request: Request,
                          user_id: User, db: DB) -> ApplicationView:
    """仅用于虚构材料。限制流大小，不信任客户端文件名，也不在服务器执行文件。"""
    # 先按块接收并限制大小，传输完成后再取申请行锁，避免上传期间占用锁。
    raw = bytearray()
    async for part in request.stream():
        if len(raw) + len(part) > 5 * 1024 * 1024:
            raise HTTPException(413, "单份材料最大 5 MB")
        raw.extend(part)
    # 只检查常见文件头，未校验文档内容、真实性或安全性。
    if not raw.startswith((b"%PDF-", b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
        raise HTTPException(415, "仅支持 PDF、PNG 或 JPEG 演示材料")
    return await advance(request, db, await locked(db, user_id, "claim", key),
                         action="upload", upload=(category, confirmation_id, bytes(raw)))


@router.get("/insurance-plans/{key}")
async def plan_detail(key: UUID, user_id: User, db: DB):
    # 顾问页重载方案时读取明细的最新状态，已投保的方案项无需再次申请。
    plan = await db.scalar(select(InsurancePlan).where(InsurancePlan.id == key, InsurancePlan.user_id == user_id))
    if plan is None:
        raise HTTPException(404, "方案不存在")
    items = await db.scalars(select(InsurancePlanItem).where(InsurancePlanItem.plan_id == key)
                             .order_by(InsurancePlanItem.priority))
    return {"id": key, "status": plan.status, "items": [
        {"id": item.id, "product_id": item.product_id, "status": item.status, "plan_id": key} for item in items]}
