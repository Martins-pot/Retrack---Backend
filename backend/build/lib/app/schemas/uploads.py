"""Upload request/response DTOs."""

from __future__ import annotations

from pydantic import BaseModel, Field


class PresignUploadRequest(BaseModel):
    model_config = {"extra": "forbid"}

    content_type: str = Field(min_length=1)
    size: int = Field(gt=0)
    filename: str | None = Field(default=None, max_length=255)


class PresignUploadResponse(BaseModel):
    upload_url: str
    key: str
    method: str = "PUT"
    headers: dict[str, str]
    max_bytes: int
    expires_in: int
