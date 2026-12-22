import base64
import hashlib
import hmac
import os
import time

import jwt
from fastapi import Cookie, Depends, HTTPException
from sqlalchemy.orm import Session

from .config import env
from .db import get_db
from .models import User

COOKIE = "corgarr_session"
TTL = 30 * 24 * 3600


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_b64, digest_b64 = stored.split("$")
        salt = base64.b64decode(salt_b64)
        digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
        return hmac.compare_digest(digest, base64.b64decode(digest_b64))
    except Exception:
        return False


def _mark(user: User) -> str:
    """Ties a session to this account and password: ids of removed users are used again."""
    return hashlib.sha256(f"{user.username}|{user.pw_hash}".encode()).hexdigest()[:24]


def make_token(user: User) -> str:
    return jwt.encode({"sub": str(user.id), "acc": _mark(user), "exp": int(time.time()) + TTL}, env.secret(), algorithm="HS256")


def current_user(corgarr_session: str | None = Cookie(default=None), db: Session = Depends(get_db)) -> User:
    if not corgarr_session:
        raise HTTPException(401, "Not signed in")
    try:
        payload = jwt.decode(corgarr_session, env.secret(), algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "Session expired")
    user = db.get(User, int(payload["sub"]))
    if not user or not hmac.compare_digest(str(payload.get("acc", "")), _mark(user)):
        raise HTTPException(401, "Session expired")
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Admin only")
    return user
