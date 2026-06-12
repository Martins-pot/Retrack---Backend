"""Federated sign-in endpoints — POST /auth/oauth/{google|apple}.

Returns the SAME TokenResponse shape as /auth/login, so clients reuse their
existing session machinery unchanged.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.core.container import get_auth_service, get_oauth_service
from app.schemas.auth import TokenResponse, UserPublic
from app.services.auth_service import AuditContext, AuthService
from app.services.oauth_service import OAuthService

router = APIRouter(prefix="/auth", tags=["auth"])


class OAuthSignInRequest(BaseModel):
    model_config = {"extra": "forbid"}

    id_token: str = Field(min_length=1)
    # Raw nonce from the client (Apple flows). Accepted for forward
    # compatibility; hash-comparison enforcement is a follow-up.
    nonce: str | None = Field(default=None, max_length=256)


def _ctx(request: Request) -> AuditContext:
    return AuditContext(
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )


@router.post("/oauth/{provider}", response_model=TokenResponse)
async def oauth_sign_in(
    request: Request,
    provider: Literal["google", "apple"],
    body: OAuthSignInRequest,
    oauth: OAuthService = Depends(get_oauth_service),
    auth: AuthService = Depends(get_auth_service),
) -> TokenResponse:
    user = await oauth.authenticate(provider, body.id_token)
    result = await auth.login_oauth(user, provider, ctx=_ctx(request))
    return TokenResponse(
        access_token=result.access_token,
        expires_in=result.expires_in,
        refresh_token=result.refresh_token,
        user=UserPublic(
            id=result.user.id,
            email=result.user.email,
            email_verified=result.user.email_verified,
            home_currency=result.user.home_currency,
        ),
    )
