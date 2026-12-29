from datetime import date, datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.premium.schemas import Money, PremiumFields


# 拒绝表单之外的字段，避免客户端夹带用户 ID、订单状态或保费。
class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


# 一次新申请对应一个请求 ID。网络重发时沿用它，以便找回原申请。
class Start(Input):
    request_id: UUID


# 确认 ID 由 LangGraph 生成，只对应当前暂停的那一步。
class Confirmation(Input):
    confirmation_id: str = Field(min_length=1, max_length=128)


# 先解析外层请求，再按服务端当前中断的 kind 校验 data。
class Resume(Confirmation):
    data: dict = Field(default_factory=dict)


# 只接收保单 ID。所属用户和产品由服务端核对。
class SelectPolicy(Input):
    policy_id: UUID


# 产品和费率计划共同决定试算规则。从推荐方案投保时还要区分具体明细。
class SelectProduct(Input):
    product_id: int = Field(gt=0, le=2**63 - 1, strict=True)
    item_id: UUID | None = None
    plan_code: str = Field(default="standard", min_length=1, max_length=80)


# 复用试算字段，另要求用户明确确认这是本人资料的演示。
class InsuredForm(PremiumFields):
    # 产品与费率计划由已校验的选择步骤确定。
    declaration: Literal["demo_self"]


# 费用字段沿用项目中的金额精度规则，保存用户申报值，不推算赔款。
class Accident(Input):
    accident_date: date
    accident_type: Literal["accident", "illness"]
    total_expense: Money
    medical_reimbursement: Money

    @model_validator(mode="after")
    def valid(self) -> Self:
        # 单个字段解析为日期和金额后，再检查事故时间及两笔费用的关系。
        if self.accident_date > date.today():
            raise ValueError("出险日期不能晚于今天")
        if self.medical_reimbursement > self.total_expense:
            raise ValueError("医保报销金额不能超过总费用")
        return self


# 上传文件走独立接口，这里仅允许用户请求重新核对清单。
class Materials(Input):
    action: Literal["check"]


# 理赔申请和投保报价共用确认、修改、取消三种选择。
class Decision(Input):
    action: Literal["approve", "edit", "reject"]


# 模拟支付单独确认，不能复用上一页的 approve。
class Payment(Input):
    action: Literal["simulate_pay", "reject"]


# 中断名称与校验模型一一对应。路由根据检查点查表，客户端无法自行指定下一步。
FORMS = {
    "select_policy": SelectPolicy,
    "select_product": SelectProduct,
    "insured_form": InsuredForm,
    "accident_form": Accident,
    "materials": Materials,
    "claim_confirmation": Decision,
    "order_confirmation": Decision,
    "demo_payment": Payment,
}


# 列表和详情共用此结构。详情在暂停时附带 interrupt，结束后通过 result 返回回执。
class ApplicationView(BaseModel):
    application_id: UUID
    workflow_type: Literal["insurance", "claim"]
    status: str
    current_step: str | None
    updated_at: datetime
    interrupt: dict | None = None
    result: dict | None = None
