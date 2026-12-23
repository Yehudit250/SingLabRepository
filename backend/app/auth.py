"""User accounts: a name and a password, no e-mail. The browser holds a random session token in an HttpOnly cookie."""

import hashlib
import hmac
import secrets
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Request, Response

from . import db
from .schemas import Credentials, NewAccount, SessionOut

COOKIE = "singlab_session"
SESSION_DAYS = 30
# Everything else needs a login (see `guard`): a new route is private unless it is listed here.
PUBLIC_PATHS = {"/health", "/config", "/auth/register", "/auth/login", "/auth/logout", "/auth/me"}
GUEST_PREFIX = "/join/"  # invite links: a friend records without an account

router = APIRouter(prefix="/auth")


# ---------- passwords ----------

_N, _R, _P = 2 ** 15, 8, 3


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(unicodedata.normalize("NFKC", password).encode(), salt=salt, n=n, r=r, p=p,
                          maxmem=256 * n * r, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${_scrypt(password, salt, _N, _R, _P).hex()}"


def verify_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, expected = stored.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p)), bytes.fromhex(expected))


# Checked when the name does not exist, so the answer takes as long as for a wrong password.
_DUMMY_HASH = hash_password(secrets.token_hex(16))


# ---------- guessing protection ----------

MAX_FAILURES = 8
FAILURE_WINDOW = 10 * 60
_failures: dict[str, list[float]] = {}
_failures_lock = threading.Lock()


def _check_throttle(key: str) -> None:
    cutoff = time.monotonic() - FAILURE_WINDOW
    with _failures_lock:
        for name in [n for n, times in _failures.items() if times[-1] < cutoff]:
            del _failures[name]
        if len([t for t in _failures.get(key, []) if t >= cutoff]) >= MAX_FAILURES:
            raise HTTPException(status_code=429, detail="יותר מדי ניסיונות כניסה. נסו שוב בעוד כמה דקות")


def _record_failure(key: str) -> None:
    with _failures_lock:
        _failures[key] = [*_failures.get(key, []), time.monotonic()][-MAX_FAILURES:]


# ---------- sessions ----------

def username_key(username: str) -> str:
    return unicodedata.normalize("NFKC", username).casefold()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _is_https(request: Request) -> bool:
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


def _start_session(conn, user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now.isoformat(),))
    conn.execute("INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                 (_token_hash(token), user_id, now.isoformat(), (now + timedelta(days=SESSION_DAYS)).isoformat()))
    return token


def _set_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax",
                        secure=_is_https(request))


def _session_user(conn, request: Request):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    return conn.execute("SELECT u.id, u.username FROM sessions s JOIN users u ON u.id = s.user_id "
                        "WHERE s.token_hash=? AND s.expires_at > ?", (_token_hash(token), _now().isoformat())).fetchone()


def guard(request: Request) -> None:
    """Runs before every route: requires a login, and that the project / file / job belongs to this user."""
    path = getattr(request.scope.get("route"), "path", None)
    if path is not None and (path in PUBLIC_PATHS or path.startswith(GUEST_PREFIX)):
        return
    with db.connection() as conn:
        user = _session_user(conn, request)
        if user is None:
            raise HTTPException(status_code=401, detail="יש להיכנס לחשבון")
        request.state.user_id = user["id"]
        params = request.path_params
        checks = (
            ("project_id", "SELECT user_id FROM projects WHERE id=?", "הפרויקט לא נמצא"),
            ("asset_id", "SELECT p.user_id FROM assets a JOIN projects p ON p.id=a.project_id WHERE a.id=?", "הקובץ לא נמצא"),
            ("job_id", "SELECT p.user_id FROM jobs j JOIN projects p ON p.id=j.project_id WHERE j.id=?", "העבודה לא נמצאה"),
        )
        for name, sql, missing in checks:
            if name in params:
                row = conn.execute(sql, (params[name],)).fetchone()
                if row is None or row["user_id"] != user["id"]:
                    raise HTTPException(status_code=404, detail=missing)


# ---------- routes ----------

@router.post("/register", response_model=SessionOut, status_code=201)
def register(payload: NewAccount, request: Request, response: Response) -> dict:
    user_id = str(uuid.uuid4())
    password_hash = hash_password(payload.password)
    try:
        with db.connection() as conn:
            first = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None
            conn.execute("INSERT INTO users(id,username,username_key,password_hash,created_at) VALUES(?,?,?,?,?)",
                         (user_id, payload.username, username_key(payload.username), password_hash, _now().isoformat()))
            if first:  # songs made before there were accounts go to whoever opens the first one
                conn.execute("UPDATE projects SET user_id=? WHERE user_id IS NULL", (user_id,))
            token = _start_session(conn, user_id)
    except db.UniqueViolation as exc:
        raise HTTPException(status_code=409, detail="השם הזה כבר תפוס. בחרו שם אחר") from exc
    _set_cookie(request, response, token)
    return {"username": payload.username}


@router.post("/login", response_model=SessionOut)
def login(payload: Credentials, request: Request, response: Response) -> dict:
    key = username_key(payload.username)
    _check_throttle(key)
    with db.connection() as conn:
        user = conn.execute("SELECT * FROM users WHERE username_key=?", (key,)).fetchone()
    if not verify_password(payload.password, user["password_hash"] if user else _DUMMY_HASH) or user is None:
        _record_failure(key)
        raise HTTPException(status_code=401, detail="השם או הסיסמה אינם נכונים")
    with db.connection() as conn:
        token = _start_session(conn, user["id"])
    _set_cookie(request, response, token)
    return {"username": user["username"]}


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    token = request.cookies.get(COOKIE)
    if token:
        with db.connection() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
    response.delete_cookie(COOKIE, httponly=True, samesite="lax", secure=_is_https(request))


@router.get("/me", response_model=SessionOut)
def me(request: Request) -> dict:
    """Who is logged in (username is null for a visitor)."""
    with db.connection() as conn:
        user = _session_user(conn, request)
    return {"username": user["username"] if user else None}
