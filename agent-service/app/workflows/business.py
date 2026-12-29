"""两个申请流程共用的业务操作。每次请求只推进到下一次中断。"""
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid5

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.claims.models import Claim
from app.modules.insurance_plans.models import InsurancePlan, InsurancePlanItem
from app.modules.policies.models import Policy
from app.modules.policies.service import PolicyService
from app.modules.premium.schemas import PremiumRequest
from app.modules.premium.service import estimate

from .models import Application, Document

# 演示材料清单，只检查材料齐备性，不作核赔判断。
MATERIALS = {
    "medical": {"record": "就诊记录", "invoice": "费用票据"},
    "accident": {"incident": "事故说明", "record": "诊疗记录"},
    "critical_illness": {"diagnosis": "诊断证明", "record": "病历"},
    "life": {"certificate": "身故证明", "beneficiary": "受益人资格证明"},
}


@dataclass
# 每次请求重新构造。db 和已锁定的申请行只在当前运行时使用，不序列化进检查点。
class Context:
    db: AsyncSession
    app: Application

    async def policies(self):
        # 只返回演示清单支持的险种。历史事故也可能需要已到期保单，所以保留保障期间。
        items = await PolicyService(self.db).list_user_policies(self.app.user_id)
        return [
            dict(policy_id=str(p.id), product_id=p.product_id, name=p.product.name,
                 category=p.product.category, number=p.policy_number, status=p.status,
                 start=p.effective_at.date().isoformat(),
                 end=p.expires_at.date().isoformat() if p.expires_at else None)
            for p in items if p.product.category in MATERIALS
        ]

    async def products(self):
        # 先筛选本人未投保的方案项，再左连接在售产品。没有推荐方案也可以直接选产品。
        rows = await self.db.execute(text("""
            SELECT p.id AS product_id, p.name, rp.plan_code, rp.plan_name, rp.required_params,
                   CAST(pi.id AS text) AS item_id, pi.plan_name AS recommendation
            FROM products p JOIN rate_plans rp ON rp.product_id=p.id AND rp.status='active'
            LEFT JOIN (
                SELECT i.id, i.product_id, a.plan_name FROM insurance_plan_items i
                JOIN insurance_plans a ON i.plan_id=a.id
                WHERE a.user_id=:uid AND i.status='uninsured'
            ) pi ON pi.product_id=p.id
            WHERE p.status='active' AND rp.currency='CNY'
            ORDER BY p.id, rp.plan_code, pi.id
        """), {"uid": self.app.user_id})
        return [dict(row) for row in rows.mappings()]

    async def documents(self):
        # 只读取当前申请的材料类别，供缺件判断和前端展示使用。
        return list(await self.db.scalars(select(Document.category).where(
            Document.application_id == self.app.id).order_by(Document.category)))

    async def quote(self, choice, form):
        # 声明字段只用于交互确认。试算所用的产品和计划取自服务端给出的候选项。
        params = {k: v for k, v in form.items() if k != "declaration"}
        req = PremiumRequest(**params, product_id=choice["product_id"], plan_code=choice["plan_code"])
        # 沿用保费模块的匹配规则。共享锁让同一事务内的复核和出单使用一致费率。
        result = await estimate(self.db, req, lock_rates=True)
        if result.status != "calculated":
            return None, result.message
        # 用命中费率的主键和产品 ID 回查保障期、缴费期等出单所需字段。
        rate = (await self.db.execute(text("""
            SELECT coverage_amount, coverage_period, payment_period, deductible
            FROM rate_table_items WHERE id=:rate AND product_id=:product AND status='active'
        """), {"rate": UUID(result.rate_item_id), "product": req.product_id})).one_or_none()
        if rate is None:
            return None, "费率已变更，请重新试算"
        # 按保额计价时使用表单值，固定计划可以从费率行取得保额。
        amount = req.coverage_amount or rate.coverage_amount
        return {
            "rate_id": result.rate_item_id, "premium": str(result.total_premium),
            "coverage": str(amount) if amount is not None else None,
            "period": rate.coverage_period, "payment_period": rate.payment_period,
            "deductible": str(rate.deductible) if rate.deductible is not None else None,
            "message": result.message,
        }, None

    async def finish(self, status, result):
        # 业务结果与回执原子提交。即使随后的检查点写入失败，重放也直接返回回执。
        # 投保取消或被阻止时一起关闭待支付订单，避免残留可支付状态。
        if self.app.kind == "insurance" and status != "completed":
            await self.void_order()
        self.app.status, self.app.result, self.app.step = status, result, None
        await self.db.commit()
        return {"status": status}

    async def cancel(self):
        # 删除这份申请的附件，随后由 finish 将清理操作和取消回执一起提交。
        await self.db.execute(delete(Document).where(Document.application_id == self.app.id))
        return await self.finish("cancelled", {"message": "已取消申请"})

    async def submit_claim(self, state):
        # 用户确认时重新检查保单归属、候选快照和已上传材料，防止沿用过期表单。
        choice = state["choice"]
        policy_id = UUID(choice["policy_id"])
        policy = await self.db.scalar(select(Policy.id).where(
            Policy.user_id == self.app.user_id, Policy.id == policy_id,
            Policy.product_id == choice["product_id"]).with_for_update(read=True))
        if policy is None or choice not in await self.policies():
            return await self.finish("blocked", {"message": "保单已变更，请重新选择保单申请"})
        # 页面展示的材料清单可能已过期，提交前以业务库中的实际类别为准。
        if set(await self.documents()) != set(MATERIALS[choice["category"]]):
            return await self.finish("blocked", {"message": "材料已变更，请重新申请"})
        number = f"DEMO-CLM-{self.app.id.hex}"
        form = state["form"]
        # 申请 UUID 同时是案件主键。医疗总费用不代表申请金额或赔付金额。
        self.db.add(Claim(id=self.app.id, user_id=self.app.user_id, policy_id=policy_id,
                          product_id=choice["product_id"], claim_number=number,
                          claim_type=choice["category"], status="submitted",
                          description=f"演示申请 {form['accident_date']} {form['accident_type']} "
                                      f"总费用 {form['total_expense']} 医保 {form['medical_reimbursement']}"))
        return await self.finish("submitted", {
            "claim_id": str(self.app.id), "claim_number": number,
            "message": "演示案件已提交，可在理赔进度中查询。未向保险公司报案。",
        })

    async def prepare_order(self, state):
        """确认后将报价和待支付订单落库。检查点先于业务事务提交时可安全补写。"""
        choice, quote = state["choice"], state["quote"]
        # 同一申请和同一报价截止时间生成相同的报价 ID，重放时可复用原报价。
        quote_id = uuid5(self.app.id, state["expires_at"])
        # 每份申请对应一张演示订单。报价过期重新确认后，只有已关闭的订单能重新待支付。
        params = dict(id=self.app.id, uid=self.app.user_id, number=f"DEMO-{self.app.id.hex}",
                      key=f"demo:{self.app.id}", product=choice["product_id"], quote_id=quote_id,
                      premium=Decimal(quote["premium"]), expiry=datetime.fromisoformat(state["expires_at"]),
                      items=json.dumps([choice]), form=json.dumps(state["form"]), result=json.dumps(quote))
        await self.db.execute(text("""
            INSERT INTO premium_quotes(id,user_id,product_id,request_params,result,total_premium,pricing_mode,expires_at)
            VALUES (:quote_id,:uid,:product,CAST(:form AS jsonb),CAST(:result AS jsonb),:premium,'table',:expiry)
            ON CONFLICT (id) DO NOTHING
        """), params)
        await self.db.execute(text("""
            INSERT INTO orders(id,user_id,order_number,idempotency_key,items,total_premium,quote_ids,status)
            VALUES (:id,:uid,:number,:key,CAST(:items AS jsonb),:premium,ARRAY[CAST(:quote_id AS uuid)],'pending_payment')
            ON CONFLICT (id) DO UPDATE SET quote_ids=excluded.quote_ids, total_premium=excluded.total_premium,
                status='pending_payment', updated_at=now()
            WHERE orders.user_id=excluded.user_id AND orders.status='cancelled'
        """), params)

    async def void_order(self):
        # 限定原用户和待支付状态，重复关闭不会影响已完成的订单。
        await self.db.execute(text("""
            UPDATE orders SET status='cancelled', updated_at=now()
            WHERE id=:id AND user_id=:uid AND status='pending_payment'
        """), {"id": self.app.id, "uid": self.app.user_id})

    async def issue(self, state):
        # 模拟支付后，在一笔事务内复核报价、完成订单、创建保单并回写方案。
        choice, quote = state["choice"], state["quote"]
        item = plan = None
        if choice["item_id"]:
            # 锁定整个方案，串行汇总不同方案项的投保状态。
            pair = (await self.db.execute(select(InsurancePlan, InsurancePlanItem)
                .join(InsurancePlanItem).where(
                    InsurancePlan.user_id == self.app.user_id,
                    InsurancePlanItem.id == UUID(choice["item_id"]),
                    InsurancePlanItem.product_id == choice["product_id"],
                    InsurancePlanItem.status == "uninsured",
                ).with_for_update())).one_or_none()
            if pair is None:
                return await self.finish("blocked", {"message": "方案项不存在或已投保"})
            plan, item = pair
        # 用户停留在支付页期间，产品可能停售，方案项也可能已由另一份申请投保。
        if choice not in await self.products():
            return await self.finish("blocked", {"message": "产品或方案已变更，请重新申请"})
        # 再次计算并比较完整报价，保费相同也可能对应不同的保障期或责任限额。
        current, _ = await self.quote(choice, state["form"])
        now = datetime.now(UTC)
        if current != quote or now >= datetime.fromisoformat(state["expires_at"]):
            await self.void_order()
            return None  # 返回表单，强制重新试算、确认。
        key = self.app.id
        premium = Decimal(quote["premium"])
        order_number = f"DEMO-{key.hex}"
        number = f"DEMO-POL-{key.hex}"
        # 把订单状态、用户、金额和报价 ID 都放进更新条件。只有更新成功才能继续出单。
        order = await self.db.scalar(text("""
            UPDATE orders SET status='completed', updated_at=now()
            WHERE id=:id AND user_id=:uid AND status='pending_payment'
              AND total_premium=:premium AND :quote_id=ANY(quote_ids)
            RETURNING id
        """), dict(id=key, uid=self.app.user_id, premium=premium, quote_id=uuid5(key, state["expires_at"])))
        if order is None:
            return await self.finish("blocked", {"message": "订单状态或金额已变化，未出单"})
        period = quote["period"]
        expires = None
        # 按日历年计算有明确年限的保障期，避免直接按每年 365 天换算。
        if period and period.endswith("y") and period[:-1].isdigit():
            expires = await self.db.scalar(text(
                "SELECT CAST(:start AS timestamptz) + make_interval(years => :years)"
            ), {"start": now, "years": int(period[:-1])})
        # 保存本次确认的保障快照，后续查询不依赖产品当前的费率。
        self.db.add(Policy(id=key, application_no=order_number, policy_number=number,
                           user_id=self.app.user_id, product_id=choice["product_id"],
                           status="active", paid_at=now, issued_at=now, effective_at=now,
                           expires_at=expires, premium_amount=premium,
                           coverage_amount=Decimal(quote["coverage"]) if quote["coverage"] else None,
                           payment_frequency=quote["payment_period"], coverage_snapshot=quote,
                           policy_snapshot={"demo": True, "product_name": choice["name"],
                                            "order_number": order_number}))
        if item:
            item.status = "insured"
            # 本次方案项已在内存中改为 insured。查询时排除它，检查其他项是否全部完成。
            pending = await self.db.scalar(select(InsurancePlanItem.id).where(
                InsurancePlanItem.plan_id == plan.id, InsurancePlanItem.id != item.id,
                InsurancePlanItem.status == "uninsured").limit(1))
            plan.status = "applying" if pending else "insured"
        return await self.finish("completed", {
            "policy_id": str(key), "policy_number": number, "order_number": order_number,
            "premium": quote["premium"], "message": "模拟支付完成，已生成演示保单。无真实扣款或承保。",
        })
