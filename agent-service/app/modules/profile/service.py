from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import BigInteger, JSON, delete, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from app.common.models import Base, CreateAtMixin, UpdateAtMixin


class UserProfile(Base, CreateAtMixin, UpdateAtMixin):
    __tablename__ = "user_profiles"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    age: Mapped[int | None]
    age_recorded_on: Mapped[date | None]
    annual_budget: Mapped[int | None]
    has_social_insurance: Mapped[bool | None]
    interests: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True))


Interest = Literal["医疗险", "重疾险", "意外险", "寿险", "年金险", "养老险", "财产险"]


class ProfilePatch(BaseModel):
    """仅修改传入字段，显式传 null 清除该项。"""

    model_config = ConfigDict(extra="forbid", strict=True, from_attributes=True)
    age: int | None = Field(None, ge=0, le=120, description="本人周岁")
    annual_budget: int | None = Field(None, ge=0, le=100_000_000, description="年保费预算（元）")
    has_social_insurance: bool | None = None
    interests: list[Interest] | None = Field(None, min_length=1, max_length=7)


class Profile(ProfilePatch):
    age_recorded_on: date | None = None

    def describe(self) -> str:
        parts = []
        if self.age is not None:
            parts.append(f"本人{self.age}岁（记录于{self.age_recorded_on}）")
        if self.annual_budget is not None:
            parts.append(f"年预算{self.annual_budget}元")
        if self.has_social_insurance is not None:
            parts.append("有社保" if self.has_social_insurance else "无社保")
        if self.interests:
            parts.append("关注" + "、".join(self.interests))
        return "，".join(parts)


class ProfileService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def read(self, user_id: int) -> Profile:
        row = await self.session.get(UserProfile, user_id)
        return Profile.model_validate(row) if row is not None else Profile()

    async def update(self, user_id: int, patch: ProfilePatch) -> Profile:
        values = patch.model_dump(exclude_unset=True)
        if not values:
            return await self.read(user_id)
        if "age" in values:
            values["age_recorded_on"] = date.today() if patch.age is not None else None
        # 并发会话仅覆盖各自明确指定的字段。
        stmt = insert(UserProfile).values(user_id=user_id, **values)
        stmt = stmt.on_conflict_do_update(
            index_elements=[UserProfile.user_id],
            set_={**values, "updated_at": func.now()},
        ).returning(UserProfile)
        row = await self.session.scalar(stmt, execution_options={"populate_existing": True})
        return Profile.model_validate(row)

    async def clear(self, user_id: int) -> None:
        await self.session.execute(delete(UserProfile).where(UserProfile.user_id == user_id))
