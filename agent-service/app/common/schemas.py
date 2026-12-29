from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict


def _mask_number(value: str) -> str:
    """保单号、案件号和电话只展示尾号；短号码不展示原文。"""
    return "****" + value[-4:] if len(value) > 4 else "****"


MaskedNumber = Annotated[str, AfterValidator(_mask_number)]


class BaseSchema(BaseModel):

    model_config = ConfigDict(from_attributes=True)