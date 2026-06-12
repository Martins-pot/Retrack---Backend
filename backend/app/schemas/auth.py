"""Auth request/response DTOs (the HTTP edge contract)."""

from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field, field_validator


def _password_complexity(v: str) -> str:
    if not any(c.isalpha() for c in v) or not any(c.isdigit() for c in v):
        raise ValueError("Password must contain both letters and digits.")
    return v


class RegisterRequest(BaseModel):
    model_config = {"extra": "forbid"}

    email: EmailStr
    password: str = Field(min_length=10, max_length=128)

    @field_validator("password")
    @classmethod
    def _complexity(cls, v: str) -> str:
        return _password_complexity(v)


class LoginRequest(BaseModel):
    model_config = {"extra": "forbid"}

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    model_config = {"extra": "forbid"}

    refresh_token: str = Field(min_length=1)


class LogoutRequest(BaseModel):
    model_config = {"extra": "forbid"}

    refresh_token: str = Field(min_length=1)


class ForgotPasswordRequest(BaseModel):
    model_config = {"extra": "forbid"}

    email: EmailStr


class ResetPasswordRequest(BaseModel):
    model_config = {"extra": "forbid"}

    token: str = Field(min_length=1)
    new_password: str = Field(min_length=10, max_length=128)

    @field_validator("new_password")
    @classmethod
    def _complexity(cls, v: str) -> str:
        return _password_complexity(v)


class UserPublic(BaseModel):
    id: str
    email: EmailStr
    email_verified: bool
    home_currency: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    refresh_token: str
    user: UserPublic


class MessageResponse(BaseModel):
    message: str
