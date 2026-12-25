import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.app.core.config import get_settings
from backend.app.db import get_db
from backend.app.models import LoginAttempt, User, UserSession

password_hasher = PasswordHasher()
COOKIE_NAME = "codex_session"
CSRF_COOKIE_NAME = "codex_csrf"
DUMMY_PASSWORD_HASH = password_hasher.hash("codex-os-invalid-account-password")


def _login_fingerprints(client_host: str, email: str) -> tuple[str, str]:
    secret = get_settings().signing_secret.encode()
    address = hmac.new(secret, f"ip:{client_host.lower()}".encode(), hashlib.sha256).hexdigest()
    account = hmac.new(
        secret,
        f"email:{email.strip().lower()}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return address, account


def record_login_attempt(
    db: Session,
    client_host: str,
    email: str,
    succeeded: bool,
) -> None:
    settings = get_settings()
    address_fingerprint, account_fingerprint = _login_fingerprints(client_host, email)
    cutoff = datetime.now(UTC) - timedelta(minutes=settings.login_window_minutes)
    db.execute(delete(LoginAttempt).where(LoginAttempt.created_at < cutoff))
    db.add_all(
        [
            LoginAttempt(fingerprint=address_fingerprint, succeeded=succeeded),
            LoginAttempt(fingerprint=account_fingerprint, succeeded=succeeded),
        ]
    )
    if succeeded:
        db.execute(
            delete(LoginAttempt).where(
                LoginAttempt.fingerprint == account_fingerprint,
                LoginAttempt.succeeded.is_(False),
            )
        )
    db.commit()


def is_login_limited(db: Session, client_host: str, email: str) -> bool:
    settings = get_settings()
    cutoff = datetime.now(UTC) - timedelta(minutes=settings.login_window_minutes)
    fingerprints = _login_fingerprints(client_host, email)
    failures = db.execute(
        select(LoginAttempt.fingerprint, func.count(LoginAttempt.id))
        .where(
            LoginAttempt.fingerprint.in_(fingerprints),
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.created_at >= cutoff,
        )
        .group_by(LoginAttempt.fingerprint)
    )
    return any(count >= settings.login_max_attempts for _, count in failures)


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def create_session_token(user_id: str, db: Session) -> str:
    settings = get_settings()
    expires = datetime.now(UTC) + timedelta(minutes=settings.jwt_expire_minutes)
    session_id = str(uuid.uuid4())
    db.add(UserSession(id=session_id, user_id=user_id, expires_at=expires))
    db.commit()
    return jwt.encode(
        {"sub": user_id, "exp": expires, "jti": session_id},
        settings.signing_secret,
        algorithm="HS256",
    )


def get_current_user(
    codex_session: str | None = Cookie(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not codex_session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    try:
        payload = jwt.decode(
            codex_session,
            get_settings().signing_secret,
            algorithms=["HS256"],
        )
        user_id = payload.get("sub")
        session_id = payload.get("jti")
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session")
    user_session = db.get(UserSession, session_id) if session_id else None
    if user_session is None or user_session.user_id != user_id or user_session.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked")
    expires_at = user_session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at <= datetime.now(UTC):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has expired")
    user = db.scalar(select(User).where(User.id == user_id))
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User unavailable")
    return user
