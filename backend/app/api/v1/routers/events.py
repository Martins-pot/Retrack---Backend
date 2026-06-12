"""First-party telemetry ingest + engagement streak."""

from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from app.api.v1.deps import get_current_user
from app.core.container import get_engagement_service, get_event_repo
from app.models.event import AppEvent
from app.models.user import User
from app.repositories.event_repo import EventRepository
from app.services.engagement import EngagementService

router = APIRouter(tags=["events"])

_MAX_PROPS_JSON = 2048


class ClientEvent(BaseModel):
    model_config = {"extra": "forbid"}

    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_.]+$")
    props: dict = Field(default_factory=dict)
    ts: datetime | None = None

    @field_validator("props")
    @classmethod
    def _props_small(cls, v: dict) -> dict:
        if len(json.dumps(v, default=str)) > _MAX_PROPS_JSON:
            raise ValueError("props too large")
        return v


class EventsBatch(BaseModel):
    model_config = {"extra": "forbid"}

    events: list[ClientEvent] = Field(min_length=1, max_length=50)


@router.post("/events")
async def ingest_events(
    body: EventsBatch,
    current: User = Depends(get_current_user),
    repo: EventRepository = Depends(get_event_repo),
) -> dict:
    accepted = await repo.insert_many(
        [
            AppEvent(
                user_id=current.id,
                name=e.name,
                props=e.props,
                client_ts=e.ts,
            )
            for e in body.events
        ]
    )
    return {"accepted": accepted}


@router.get("/engagement/streak")
async def weekly_streak(
    current: User = Depends(get_current_user),
    service: EngagementService = Depends(get_engagement_service),
) -> dict:
    return await service.weekly_streak(current.id)
