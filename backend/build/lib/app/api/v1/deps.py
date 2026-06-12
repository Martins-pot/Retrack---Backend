"""Shared FastAPI dependencies for the v1 API."""

from __future__ import annotations

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import Settings, get_settings
from app.core.container import get_user_repo
from app.core.errors import UnauthorizedError
from app.core.security import decode_access_token
from app.models.user import User
from app.repositories.user_repo import UserRepository

_bearer = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    users: UserRepository = Depends(get_user_repo),
    settings: Settings = Depends(get_settings),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Missing or invalid Authorization header.")
    claims = decode_access_token(credentials.credentials, settings)
    if claims is None:
        raise UnauthorizedError("Invalid or expired token.")
    user = await users.get_by_id(claims.get("sub", ""))
    if user is None:
        raise UnauthorizedError("User not found.")
    if claims.get("token_version") != user.token_version:
        raise UnauthorizedError("Token has been revoked.")
    return user
