from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .schemas import PremiumRequest, PremiumResult


LABELS = {
    "age": "被保人年龄（如30岁）", "gender": "性别（男/女）",
    "social_security": "社保（有社保/无社保）", "occupation_class": "职业类别（如1类职业）",
    "coverage_amount": "保额（如保额50万）", "deductible": "免赔额（如免赔额1万）",
    "payment_period": "缴费期（如20年交）", "coverage_period": "保障期（如保终身）",
}
UNITS = {"per_1000_sum_assured": 1000, "per_10000_sum_assured": 10000}

# 一次查询固定产品、计划、费率文件和明细的版本，禁止跨产品拼接。
RATES = text("""
    SELECT p.name, rp.plan_name, rp.required_params, f.file_name,
           i.id, i.rate_type, i.age_min, i.age_max, i.gender, i.occupation_class,
           i.social_security, i.payment_period, i.coverage_period, i.coverage_amount,
           i.deductible, i.dimensions, i.rate_value, i.premium, i.source_page
    FROM products p
    JOIN rate_plans rp ON rp.product_id = p.id
    JOIN rate_table_items i ON i.product_id = p.id AND i.plan_code = rp.plan_code
                           AND i.rate_type = rp.rate_type
    JOIN rate_table_files f ON f.id = i.rate_file_id AND f.product_id = p.id
    WHERE p.id = :product_id AND rp.plan_code = :plan_code AND rp.currency = 'CNY'
      AND p.status = 'active' AND rp.status = 'active'
      AND i.status = 'active' AND f.status = 'active'
""")


def matches(row, req: PremiumRequest) -> bool:
    if row.age_min is not None and (req.age is None or req.age < row.age_min):
        return False
    if row.age_max is not None and (req.age is None or req.age > row.age_max):
        return False
    if row.gender not in ("all", "unisex", req.gender):
        return False
    if row.social_security not in ("all", req.social_security):
        return False
    if row.occupation_class not in ("all", req.occupation_class):
        return False
    for key in ("payment_period", "coverage_period", "coverage_amount", "deductible"):
        value = getattr(req, key)
        if value is None or (key == "coverage_amount" and row.rate_type in UNITS and row.coverage_amount is None):
            continue
        if value != getattr(row, key):
            return False
    return True


async def estimate(session: AsyncSession, req: PremiumRequest, *, lock_rates: bool = False) -> PremiumResult:
    # 出单时直到业务事务结束前固定产品、计划、文件和费率行。普通试算无需加锁。
    # FOR SHARE 同时保护查询命中的四张表中的行，随当前事务提交或回滚释放。
    statement = text(RATES.text + " FOR SHARE OF p, rp, i, f") if lock_rates else RATES
    rows = (await session.execute(statement, {"product_id": req.product_id, "plan_code": req.plan_code})).all()
    if not rows:
        return PremiumResult(status="unavailable", message="该产品或计划暂无启用的费率表，无法试算。")
    plan = rows[0]
    if (plan.rate_type not in (*UNITS, "fixed_plan_premium", "age_band_plan_premium")
            or not isinstance(plan.required_params, list)
            or any(key not in LABELS for key in plan.required_params)):
        return PremiumResult(status="unavailable", message="暂不支持该费率规则。")
    required = list(plan.required_params)
    if plan.rate_type in UNITS and "coverage_amount" not in required:
        required.append("coverage_amount")
    missing = [key for key in required if getattr(req, key) is None]
    if missing:
        labels = "、".join(LABELS[key] for key in missing)
        return PremiumResult(status="missing", missing=missing,
                             message=f"{plan.name} · {plan.plan_name}，请补充{labels}。可分次填写，或发送“取消试算”。")
    hits = [row for row in rows if matches(row, req)]
    if not hits:
        return PremiumResult(status="unavailable", message="没有匹配这些条件的费率，请核对参数后重新试算。")
    if len(hits) != 1:
        return PremiumResult(status="unavailable", message="匹配到多条费率，无法唯一确定保费。")
    row = hits[0]
    if not isinstance(row.dimensions, dict) or row.dimensions.keys() - {"note"}:
        return PremiumResult(status="unavailable", message="费率包含暂不支持的附加条件。")
    unit = UNITS.get(row.rate_type)
    rate = row.rate_value if unit else row.premium
    if rate is None or not rate.is_finite() or rate < 0:
        return PremiumResult(status="unavailable", message="缺少有效的费率数据。")
    if unit:
        amount = req.coverage_amount / unit * rate
        formula = f"保额{req.coverage_amount:f}元 ÷ {unit} × {rate:f}"
    else:
        amount = rate
        formula = "按年龄段查表" if row.rate_type == "age_band_plan_premium" else "固定计划查表"
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    page = f"第{row.source_page}页" if row.source_page else ""
    terms = []
    if row.coverage_amount is not None:
        terms.append(f"保额{row.coverage_amount:f}元")
    if row.deductible is not None:
        terms.append(f"免赔额{row.deductible:f}元")
    detail = "，".join([formula, *terms])
    return PremiumResult(
        status="calculated", total_premium=amount, rate_item_id=str(row.id),
        source_file=row.file_name, source_page=row.source_page, formula=formula,
        message=f"{row.name} · {row.plan_name}，样例试算保费 {amount:.2f} 元。"
                f"\n{detail}。\n来源：{row.file_name} {page}。仅供演示，不是正式报价。",
    )
