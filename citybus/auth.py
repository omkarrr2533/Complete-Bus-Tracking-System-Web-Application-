"""Server-side sessions shared by the REST API and the tracking socket."""

import hashlib
import re
import secrets
import time
from collections import OrderedDict, deque
from threading import BoundedSemaphore, Lock
from typing import Annotated

from anyio import from_thread
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import delete, select
from sqlalchemy.orm import joinedload

from .db import DB, Account, Bus, LoginSession
from .schemas import Login, PasswordChange

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])
bearer = HTTPBearer(auto_error=False)
hasher = PasswordHasher()
_dummy_hash = hasher.hash(secrets.token_urlsafe(32))
_hash_slots = BoundedSemaphore(4)
SESSION_QUERY = select(LoginSession).options(
    joinedload(LoginSession.account).joinedload(Account.bus).joinedload(Bus.route)
)


class LoginLimiter:
    """Count attempts before verification, including concurrent requests."""

    def __init__(self):
        self.lock = Lock()
        self.attempts = OrderedDict()

    def check(self, request, username):
        ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        with self.lock:
            for key, limit in ((("ip", ip), 30), (("user", username), 10)):
                hits = self.attempts.setdefault(key, deque())
                self.attempts.move_to_end(key)
                if len(self.attempts) > 10000:
                    self.attempts.popitem(last=False)
                while hits and now - hits[0] >= 60:
                    hits.popleft()
                if len(hits) >= limit:
                    raise HTTPException(
                        429, "Too many attempts. Try again later.", headers={"Retry-After": "60"}
                    )
                hits.append(now)


def hash_password(password: str, username: str):
    if (
        not 15 <= len(password) <= 128
        or not password.strip()
        or password.casefold() == username.casefold()
    ):
        raise ValueError("Use a passphrase of 15–128 characters different from your username.")
    with _hash_slots:
        return hasher.hash(password)


def verify(account, password):
    with _hash_slots:
        try:
            valid = hasher.verify(account.password_hash if account else _dummy_hash, password)
        except VerificationError:
            return False
    return bool(valid and account and account.enabled)


def digest(token: str):
    return hashlib.sha256(token.encode()).hexdigest()


def lookup(db, key, browser):
    login = db.scalar(SESSION_QUERY.where(LoginSession.digest == key))
    if (
        not login
        or login.expires <= time.time()
        or login.browser != browser
        or not login.account.enabled
        or login.account_version != login.account.version
    ):
        return None
    return login


def portal(request):
    role = request.headers.get("x-citybus-portal")
    if role is not None and role not in ("ADMIN", "DRIVER"):
        raise HTTPException(400, "Unknown portal")
    return role


def authenticate(
    request: Request,
    db: DB,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    role = portal(request)
    if role:
        token = request.cookies.get(request.app.state.settings.cookie(role))
    else:
        token = credentials.credentials if credentials else None
    login = None
    if token and re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
        login = lookup(db, digest(token), role is not None)
    if not login or (role and login.account.role != role):
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    return login


Current = Annotated[LoginSession, Depends(authenticate)]


def admin(login: Current):
    if login.account.role != "ADMIN":
        raise HTTPException(403, "Administrator access required")
    return login.account


def profile(login):
    user = login.account
    result = dict(
        username=user.username,
        displayName=user.display_name,
        role=user.role,
        expiresInSeconds=max(0, login.expires - int(time.time())),
    )
    if user.bus:
        result.update(
            busCode=user.bus.code,
            routeNumber=user.bus.route.route_number,
            routeName=user.bus.route.name,
        )
    return result


@router.post("/login")
def login(payload: Login, request: Request, response: Response, db: DB):
    role = portal(request)
    username = payload.username.lower()
    request.app.state.limiter.check(request, username)
    user = db.scalar(select(Account).where(Account.username == username))
    if not verify(user, payload.password.get_secret_value()):
        raise HTTPException(401, "Invalid username or password")
    if role and role != user.role:
        raise HTTPException(403, "This account does not have access to this portal.")
    if user.role == "DRIVER" and not (user.bus and user.bus.active and user.bus.route.active):
        raise HTTPException(403, "No active bus and route assigned. Contact your administrator.")

    settings = request.app.state.settings
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.execute(delete(LoginSession).where(LoginSession.expires <= now))
    old = request.cookies.get(settings.cookie(role)) if role else None
    if old:
        db.execute(
            delete(LoginSession).where(LoginSession.digest == digest(old), LoginSession.browser)
        )
    session = LoginSession(
        digest=digest(token),
        account=user,
        account_version=user.version,
        expires=now + settings.session_seconds,
        browser=bool(role),
    )
    db.add(session)
    db.commit()
    data = profile(session)
    if role:
        response.set_cookie(
            settings.cookie(role),
            token,
            httponly=True,
            secure=settings.production,
            samesite="strict",
            max_age=settings.session_seconds,
        )
        if old:
            from_thread.run_sync(request.app.state.hub.revoke, digest(old))
    else:
        data.update(accessToken=token, tokenType="Bearer")
    return data


@router.get("/me")
def me(login: Current):
    return profile(login)


def clear_cookie(request, response):
    settings = request.app.state.settings
    if role := portal(request):
        response.delete_cookie(
            settings.cookie(role), secure=settings.production, httponly=True, samesite="strict"
        )


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: DB, login: Current):
    db.delete(login)
    db.commit()
    clear_cookie(request, response)
    from_thread.run_sync(request.app.state.hub.revoke, login.digest)


def revoke_account(db, user):
    db.execute(delete(LoginSession).where(LoginSession.account_id == user.id))


@router.post("/password", status_code=204)
def change_password(
    payload: PasswordChange, request: Request, response: Response, db: DB, login: Current
):
    user = login.account
    request.app.state.limiter.check(request, user.username)
    old, new = payload.current_password.get_secret_value(), payload.new_password.get_secret_value()
    if not verify(user, old):
        raise HTTPException(403, "Current password is incorrect")
    if old == new:
        raise HTTPException(400, "Choose a different password")
    try:
        user.password_hash = hash_password(new, user.username)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    revoke_account(db, user)
    db.commit()
    clear_cookie(request, response)
    from_thread.run_sync(request.app.state.hub.revoke_user, user.username)
