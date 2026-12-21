"""Admin-only mock payment chaos controls."""

import hmac

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.api.v1.schemas import ChaosRequest
from app.core.config import settings

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/chaos")
async def configure_chaos(
    body: ChaosRequest,
    request: Request,
    admin_token: str = Header(alias="X-Admin-Token"),
) -> dict[str, str | float]:
    """Set mock payment behavior; disabled unless an admin token is configured."""
    if not settings.admin_token:
        raise HTTPException(status_code=404, detail="Not found")
    if not hmac.compare_digest(admin_token, settings.admin_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid admin token",
        )
    request.app.state.payment_scenario = body.scenario
    request.app.state.payment_delay_seconds = body.delay_seconds
    return {
        "scenario": body.scenario,
        "delay_seconds": body.delay_seconds,
    }
