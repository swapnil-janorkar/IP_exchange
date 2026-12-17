"""
Auth router — /auth prefix set in app/main.py (not here to avoid double-prefix).

Endpoints
---------
POST /auth/register         — create account
POST /auth/login            — get access + refresh token pair
POST /auth/refresh          — rotate refresh token
POST /auth/logout           — revoke current refresh token
POST /auth/change-password  — change password (revokes all sessions)
GET  /auth/me               — current user profile
"""

from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.auth.schemas import (
    LoginRequest,
    PasswordChangeRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from app.auth.service import (
    change_password,
    list_active_sessions,
    login_user,
    logout_user,
    refresh_access_token,
    register_user,
    revoke_all_sessions,
)
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import rate_limit

router = APIRouter(
    prefix="/auth",
    tags=["Auth"],
)


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("auth_register", lambda: settings.rate_limit_auth_per_minute, 60))],
)
async def register(
    data: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    try:
        ip = request.client.host if request.client else None
        ua = request.headers.get("user-agent")

        return await register_user(
            db,
            data,
            ip_address=ip,
            user_agent=ua,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )




@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(rate_limit("auth_login", lambda: settings.rate_limit_auth_per_minute, 60))],
)
async def login(
    data: LoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    try:
        ip = request.client.host if request.client else None
        ua = request.headers.get("user-agent")
        access_token, refresh_token = await login_user(
            db, data.email, data.password,
            ip_address=ip, user_agent=ua,
        )
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=settings.access_token_expire_minutes * 60,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=[Depends(rate_limit("auth_refresh", lambda: settings.rate_limit_auth_per_minute * 2, 60))],
)
async def refresh(
    body: RefreshRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    try:
        ip = request.client.host if request.client else None
        ua = request.headers.get("user-agent")
        access_token, new_refresh = await refresh_access_token(
            db,
            body.refresh_token,
            ip_address=ip,
            user_agent=ua,
        )
        return TokenResponse(
            access_token=access_token,
            refresh_token=new_refresh,
            expires_in=settings.access_token_expire_minutes * 60,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def logout(
    body: RefreshRequest,
    db: AsyncSession = Depends(get_db),
):
    await logout_user(db, body.refresh_token)


@router.post(
    "/change-password",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def change_password_endpoint(
    data: PasswordChangeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await change_password(db, current_user, data)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )


@router.get(
    "/me",
    response_model=UserResponse,
)
async def get_me(
    current_user: User = Depends(get_current_user),
):
    return current_user


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    ip_address: str | None
    user_agent: str | None
    expires_at: datetime
    created_at: datetime


@router.get("/sessions", response_model=list[SessionOut])
async def get_my_sessions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List active, unrevoked refresh token sessions for the current user."""
    return await list_active_sessions(db, current_user.id)


@router.post("/logout-all")
async def logout_all_sessions(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Revoke all active sessions for the current user."""
    revoked = await revoke_all_sessions(
        db,
        current_user.id,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    return {"revoked_sessions": revoked}