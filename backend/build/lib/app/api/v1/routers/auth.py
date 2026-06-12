"""Auth endpoints — register, verify, login, refresh, logout, password reset, me."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.v1.deps import get_current_user
from app.core.container import get_auth_service
from app.core.rate_limit import limiter, login_rate_limit
from app.models.user import User
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshRequest,
    RegisterRequest,
    ResetPasswordRequest,
    TokenResponse,
    UserPublic,
)
from app.services.auth_service import AuditContext, AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


def _public(user: User) -> UserPublic:
    return UserPublic(
        id=user.id,
        email=user.email,
        email_verified=user.email_verified,
        home_currency=user.home_currency,
    )


def _token_response(result) -> TokenResponse:
    return TokenResponse(
        access_token=result.access_token,
        expires_in=result.expires_in,
        refresh_token=result.refresh_token,
        user=_public(result.user),
    )


def _ctx(request: Request) -> AuditContext:
    return AuditContext(
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )


@router.post(
    "/register", status_code=status.HTTP_201_CREATED, response_model=MessageResponse
)
async def register(
    request: Request,
    body: RegisterRequest,
    service: AuthService = Depends(get_auth_service),
) -> MessageResponse:
    await service.register(body.email, body.password, ctx=_ctx(request))
    return MessageResponse(message="Registration successful. Check your email to verify.")


@router.get("/verify", response_model=MessageResponse)
async def verify(
    request: Request,
    token: str,
    service: AuthService = Depends(get_auth_service),
) -> MessageResponse:
    await service.verify_email(token, ctx=_ctx(request))
    return MessageResponse(message="Email verified. You can now log in.")


@router.post("/login", response_model=TokenResponse)
@limiter.limit(login_rate_limit)
async def login(
    request: Request,
    body: LoginRequest,
    service: AuthService = Depends(get_auth_service),
) -> TokenResponse:
    result = await service.login(body.email, body.password, ctx=_ctx(request))
    return _token_response(result)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request,
    body: RefreshRequest,
    service: AuthService = Depends(get_auth_service),
) -> TokenResponse:
    result = await service.refresh(body.refresh_token, ctx=_ctx(request))
    return _token_response(result)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    body: LogoutRequest,
    service: AuthService = Depends(get_auth_service),
) -> Response:
    await service.logout(body.refresh_token, ctx=_ctx(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/password/forgot",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MessageResponse,
)
async def forgot_password(
    request: Request,
    body: ForgotPasswordRequest,
    service: AuthService = Depends(get_auth_service),
) -> MessageResponse:
    await service.request_password_reset(body.email, ctx=_ctx(request))
    return MessageResponse(
        message="If an account exists for that email, a reset link has been sent."
    )


@router.post("/password/reset", response_model=MessageResponse)
async def reset_password(
    request: Request,
    body: ResetPasswordRequest,
    service: AuthService = Depends(get_auth_service),
) -> MessageResponse:
    await service.reset_password(body.token, body.new_password, ctx=_ctx(request))
    return MessageResponse(message="Password updated. Please log in with your new password.")


@router.get("/me", response_model=UserPublic)
async def me(current: User = Depends(get_current_user)) -> UserPublic:
    return _public(current)
