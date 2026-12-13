"""Validation for short-lived Spring Boot to Market Pulse authorization tokens."""

from __future__ import annotations

import base64
import binascii
import os
from typing import Annotated

import jwt
from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, Field

TOKEN_AUDIENCE = "market-pulse"
TOKEN_ISSUER = "recorder-backend"


class AuthContext(BaseModel):
    user_id: str = Field(min_length=1)
    username: str = Field(min_length=1)
    is_admin: bool = False
    scope: str = Field(min_length=1)


def _signing_key() -> bytes:
    encoded = os.getenv("MARKET_PULSE_AUTH_SECRET") or os.getenv("JWT_SECRET")
    if not encoded:
        raise RuntimeError("MARKET_PULSE_AUTH_SECRET is not configured")
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise RuntimeError("MARKET_PULSE_AUTH_SECRET must be Base64 encoded") from exc


def decode_auth_token(token: str) -> AuthContext:
    try:
        claims = jwt.decode(
            token,
            _signing_key(),
            algorithms=["HS256"],
            audience=TOKEN_AUDIENCE,
            issuer=TOKEN_ISSUER,
            options={"require": ["exp", "iat", "sub", "aud", "iss", "scope"]},
        )
        return AuthContext(
            user_id=str(claims["sub"]),
            username=str(claims.get("username") or claims["sub"]),
            is_admin=claims.get("admin") is True,
            scope=str(claims["scope"]),
        )
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired Market Pulse token") from exc


def require_auth_context(
    authorization: Annotated[str | None, Header()] = None,
) -> AuthContext:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Market Pulse bearer token required")
    return decode_auth_token(token)


def _require_scope(auth: AuthContext, expected: str) -> AuthContext:
    scopes = set(auth.scope.split())
    if expected not in scopes:
        raise HTTPException(status_code=403, detail=f"Market Pulse {expected} scope required")
    return auth


def require_llm_auth(auth: AuthContext = Depends(require_auth_context)) -> AuthContext:
    if not auth.is_admin:
        raise HTTPException(status_code=403, detail="Admin LLM access required")
    return _require_scope(auth, "llm")


def require_qdrant_auth(
    auth: AuthContext = Depends(require_auth_context),
) -> AuthContext:
    return _require_scope(auth, "qdrant")


def require_symbol_admin(auth: AuthContext = Depends(require_auth_context)) -> AuthContext:
    if not auth.is_admin:
        raise HTTPException(status_code=403, detail="Admin symbol access required")
    return _require_scope(auth, "symbols")
