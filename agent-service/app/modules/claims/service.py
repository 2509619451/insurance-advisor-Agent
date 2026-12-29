from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from .repository import ClaimRepository
from .schemas import ClaimResponse


class ClaimService:
    def __init__(self, session: AsyncSession):
        self.repository = ClaimRepository(session)

    async def list_user_claims(
        self, user_id: int, policy_id: UUID | None = None,
    ) -> list[ClaimResponse]:
        if policy_id is None:
            rows = await self.repository.list_user_claims(user_id)
        else:
            rows = await self.repository.list_policy_claims(user_id, policy_id)
        return [ClaimResponse.model_validate(row) for row in rows]
