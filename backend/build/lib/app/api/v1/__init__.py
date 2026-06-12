"""API v1. New versions get a sibling package; v1 stays additive-only."""
from fastapi import APIRouter

from app.api.v1.routers import (
    account,
    analytics,
    auth,
    health,
    receipts,
    uploads,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(uploads.router)
api_router.include_router(receipts.router)
api_router.include_router(analytics.router)
api_router.include_router(account.router)
