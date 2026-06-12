"""API v1. New versions get a sibling package; v1 stays additive-only."""
from fastapi import APIRouter

from app.api.v1.routers import (
    account,
    analytics,
    analytics_plus,
    auth,
    billing,
    budgets,
    events,
    health,
    oauth,
    plans,
    receipts,
    receipts_plus,
    uploads,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(oauth.router)
api_router.include_router(plans.router)
api_router.include_router(billing.router)
api_router.include_router(events.router)
api_router.include_router(uploads.router)
api_router.include_router(receipts_plus.router)
api_router.include_router(receipts.router)
api_router.include_router(analytics.router)
api_router.include_router(analytics_plus.router)
api_router.include_router(budgets.router)
api_router.include_router(account.router)
