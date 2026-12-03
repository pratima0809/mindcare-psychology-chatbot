"""Admin password hashing (bcrypt) and JWT HttpOnly cookie authentication."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import User

COOKIE_NAME = "admin_token"
JWT_ALGORITHM = "HS256"


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    return bcrypt.checkpw(
        plain_password.encode("utf-8"),
        password_hash.encode("utf-8"),
    )


def create_access_token(username: str) -> str:
    """Create a signed JWT expiring after `settings.jwt_expire_minutes`."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": username,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> str | None:
    """Decode and validate a JWT token, returning the username or None."""
    try:
        payload = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[JWT_ALGORITHM]
        )
        return payload.get("sub")
    except jwt.PyJWTError:
        return None


def get_admin_from_request(request: Request, db: Session) -> User | None:
    """Look up an authenticated admin user from the HttpOnly JWT cookie."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    username = decode_access_token(token)
    if not username:
        return None
    user = db.query(User).filter(User.username == username, User.is_admin.is_(True)).first()
    return user


def get_current_admin(
    request: Request,
    db: Session = Depends(get_db),
) -> User:
    """FastAPI dependency enforcing admin authentication via HttpOnly JWT cookie."""
    user = get_admin_from_request(request, db)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin authentication required.",
        )
    return user
