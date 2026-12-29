from uuid import UUID

from sqlalchemy import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from .repository import PolicyRepository
from .schemas import PolicyProduct, PolicyResponse


class PolicyService:
    def __init__(self, session: AsyncSession):
        self.repository = PolicyRepository(session)

    @staticmethod
    def _summary(row: RowMapping) -> PolicyResponse:
        return PolicyResponse.model_validate({**row, "product": PolicyProduct.model_validate(row)})

    async def list_user_policies(self, user_id: int) -> list[PolicyResponse]:
        rows = await self.repository.list_user_policies(user_id)
        return [self._summary(row) for row in rows]

    async def get_user_policy(self, user_id: int, policy_id: UUID) -> PolicyResponse | None:
        row = await self.repository.get_user_policy(user_id, policy_id)
        return self._summary(row) if row is not None else None
