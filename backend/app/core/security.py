from datetime import datetime, timedelta, timezone
from typing import Optional
from jose import JWTError, jwt
from passlib.context import CryptContext
from app.core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    )
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.secret_key, algorithm=ALGORITHM)


def decode_access_token(token: str) -> Optional[dict]:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
    except JWTError:
        return None


# ── Phase 5: One-click email feedback tokens ────────────────────────────────
#
# Email "Traded" / "Skipped" buttons are plain <a href> links -- a browser
# click can only ever fire a simple GET request, with no Authorization
# header and no JSON body. So these buttons cannot use the normal
# POST /signals/{id}/feedback endpoint directly.
#
# Instead we embed a short-lived, signed token in the link itself. The
# token carries signal_id + user_id + action (+ skip_reason if present)
# and is verified server-side on click -- no login required, and it can't
# be tampered with or reused past its expiry.

FEEDBACK_TOKEN_ALGORITHM = "HS256"
FEEDBACK_TOKEN_EXPIRE_HOURS = 72  # generous window since users check email late


def create_feedback_token(
    signal_id: str,
    user_id: str,
    action: str,
    skip_reason: Optional[str] = None,
) -> str:
    """
    Create a signed, short-lived token for one-click email feedback links.
    `action` is "traded" or "skipped" (matches UserAction enum values).
    """
    payload = {
        "sig": signal_id,
        "uid": user_id,
        "act": action,
        "typ": "email_feedback",
        "exp": datetime.now(timezone.utc) + timedelta(hours=FEEDBACK_TOKEN_EXPIRE_HOURS),
    }
    if skip_reason:
        payload["rsn"] = skip_reason
    return jwt.encode(payload, settings.secret_key, algorithm=FEEDBACK_TOKEN_ALGORITHM)


def decode_feedback_token(token: str) -> Optional[dict]:
    """
    Decode + validate a one-click feedback token.
    Returns None if expired, tampered, or not a feedback-type token.
    Returns dict: {signal_id, user_id, action, skip_reason}
    """
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[FEEDBACK_TOKEN_ALGORITHM])
    except JWTError:
        return None

    if payload.get("typ") != "email_feedback":
        return None

    return {
        "signal_id": payload.get("sig"),
        "user_id": payload.get("uid"),
        "action": payload.get("act"),
        "skip_reason": payload.get("rsn"),
    }