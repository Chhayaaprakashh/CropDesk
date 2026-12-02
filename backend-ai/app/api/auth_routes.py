from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AppError
from app.schemas.v1 import ErrorResponse

router = APIRouter(prefix="/api/v1")


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    role: str


@router.post("/auth/login", response_model=LoginResponse,
             responses={c: {"model": ErrorResponse} for c in (401, 422, 429, 503)})
def login(body: LoginRequest, request: Request):
    ip = request.client.host if request.client else "unknown"
    limiter = request.app.state.limiters["login"]
    if limiter.blocked(ip):
        raise AppError(429, "TOO_MANY_ATTEMPTS", "Too many failed sign-ins. Please wait a few minutes.")
    try:
        token, role, ttl = request.app.state.staff_auth.login(body.username, body.password)
    except AppError as e:
        if e.code == "INVALID_CREDENTIALS":
            limiter.record(ip)  # only failures count
        raise
    return LoginResponse(access_token=token, expires_in=ttl, role=role.value)
