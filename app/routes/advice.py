"""HTTP endpoint for tailored household air quality advice."""

from fastapi import APIRouter, Depends

from app.dependencies import enforce_rate_limit, get_advice_service
from app.models.schemas import AdviceRequest, AdviceResponse
from app.services.advice_service import AdviceService

router = APIRouter(prefix="/api/v1", tags=["advice"])


@router.post(
    "/advice",
    response_model=AdviceResponse,
    dependencies=[Depends(enforce_rate_limit)],
)
async def generate_advice(
    payload: AdviceRequest,
    advice_service: AdviceService = Depends(get_advice_service),
) -> AdviceResponse:
    """Generate personalized daily routine, indoor hacks, and sustainable swaps."""
    return await advice_service.get_advice(payload)
