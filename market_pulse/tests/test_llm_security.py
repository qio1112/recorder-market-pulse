import base64
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import HTTPException

from main.llm.security import (
    AuthContext,
    TOKEN_AUDIENCE,
    TOKEN_ISSUER,
    decode_auth_token,
    require_llm_auth,
    require_qdrant_auth,
)


def _secret():
    raw = b"0123456789abcdef0123456789abcdef"
    return raw, base64.b64encode(raw).decode()


def test_decode_auth_token_validates_identity_and_audience(monkeypatch):
    raw, encoded = _secret()
    monkeypatch.setenv("MARKET_PULSE_AUTH_SECRET", encoded)
    now = datetime.now(timezone.utc)
    token = jwt.encode({
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_AUDIENCE,
        "sub": "42",
        "username": "admin",
        "admin": True,
        "scope": "llm",
        "iat": now,
        "exp": now + timedelta(minutes=2),
    }, raw, algorithm="HS256")

    context = decode_auth_token(token)

    assert context.user_id == "42"
    assert context.username == "admin"
    assert context.is_admin is True


def test_decode_auth_token_rejects_expired_token(monkeypatch):
    raw, encoded = _secret()
    monkeypatch.setenv("MARKET_PULSE_AUTH_SECRET", encoded)
    now = datetime.now(timezone.utc)
    token = jwt.encode({
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_AUDIENCE,
        "sub": "42",
        "scope": "llm",
        "iat": now - timedelta(minutes=2),
        "exp": now - timedelta(minutes=1),
    }, raw, algorithm="HS256")

    with pytest.raises(HTTPException) as error:
        decode_auth_token(token)

    assert error.value.status_code == 401


def test_endpoint_scopes_are_not_interchangeable():
    llm_auth = AuthContext(user_id="42", username="admin", scope="llm", is_admin=True)
    qdrant_auth = AuthContext(user_id="42", username="admin", scope="qdrant")

    assert require_llm_auth(llm_auth) == llm_auth
    assert require_qdrant_auth(qdrant_auth) == qdrant_auth

    with pytest.raises(HTTPException) as llm_error:
        require_llm_auth(qdrant_auth)
    with pytest.raises(HTTPException) as qdrant_error:
        require_qdrant_auth(llm_auth)

    assert llm_error.value.status_code == 403
    assert qdrant_error.value.status_code == 403
