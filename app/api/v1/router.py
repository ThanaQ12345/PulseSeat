"""Version 1 API router."""

from fastapi import APIRouter

from app.api.v1.admin import router as admin_router
from app.api.v1.payments import router as payments_router
from app.api.v1.shows import router as shows_router

router = APIRouter()
router.include_router(shows_router)
router.include_router(payments_router)
router.include_router(admin_router)
