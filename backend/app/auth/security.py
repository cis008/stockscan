from __future__ import annotations

import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

JWT_SECRET = os.environ.get("STOCKSCAN_JWT_SECRET", "stockscan-dev-secret-change-in-prod-32bytes")
JWT_ALGORITHM = "HS256"
TOKEN_TTL_HOURS = 24

_bearer_scheme = HTTPBearer(auto_error=False)


class UserProfile(BaseModel):
    user_id: str
    email: str
    full_name: str


def hash_password(password: str, salt: str = "stockscan-salt") -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()


def verify_password(password: str, expected_hash: str) -> bool:
    candidate = hash_password(password)
    return hmac.compare_digest(candidate, expected_hash)


def create_access_token(user: UserProfile) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": user.user_id,
        "email": user.email,
        "name": user.full_name,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=TOKEN_TTL_HOURS)).timestamp()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> UserProfile:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return UserProfile(
            user_id=str(payload["sub"]),
            email=str(payload.get("email", "")),
            full_name=str(payload.get("name", "")),
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired authentication token: {exc}",
        ) from exc


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> UserProfile:
    if creds is not None and creds.credentials:
        return decode_access_token(creds.credentials)
    # Allow explicit query param token for SSE/download if needed, otherwise reject
    token_q = request.query_params.get("token")
    if token_q:
        return decode_access_token(token_q)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing authentication token",
    )
