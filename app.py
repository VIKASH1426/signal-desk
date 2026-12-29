"""Signal Desk API: sign-in, roles, incidents, history and metrics."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

DB = os.environ["ARENA_DB"]
STATIC = Path(__file__).resolve().parent / "static"
COOKIE = "session"
DEMO_PASSWORD = "Arena-demo-42!"  # local fixtures only, given in PROJECT.md
USERS = {"lead": "lead", "alex": "engineer", "sam": "engineer"}
ENGINEERS = ("alex", "sam")
PRIORITIES = ("P1", "P2", "P3", "P4")
STATUSES = ("open", "resolved")

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS users (
        username TEXT PRIMARY KEY, role TEXT NOT NULL, salt BLOB NOT NULL, hash BLOB NOT NULL)""",
    # shortcut: sessions live until logout, add an expiry before any non-demo use
    """CREATE TABLE IF NOT EXISTS sessions (
        id_hash TEXT PRIMARY KEY, username TEXT NOT NULL REFERENCES users)""",
    """CREATE TABLE IF NOT EXISTS incidents (
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, priority TEXT NOT NULL,
        assignee TEXT NOT NULL REFERENCES users, status TEXT NOT NULL, version INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS history (
        incident_id INTEGER NOT NULL REFERENCES incidents, version INTEGER NOT NULL,
        actor TEXT NOT NULL REFERENCES users, action TEXT NOT NULL, timestamp TEXT NOT NULL,
        PRIMARY KEY (incident_id, version))""",
)


@contextmanager
def database(write=False):
    """One connection and one transaction; any exception rolls it back."""
    con = sqlite3.connect(DB, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con
        con.execute("COMMIT")
    finally:
        con.close()  # closing without COMMIT discards the transaction


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def session_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


with database(write=True) as setup:
    for statement in SCHEMA:
        setup.execute(statement)
    if not setup.execute("SELECT 1 FROM users").fetchone():
        for name, role in USERS.items():
            salt = secrets.token_bytes(16)
            setup.execute("INSERT INTO users VALUES (?, ?, ?, ?)",
                          (name, role, salt, password_hash(DEMO_PASSWORD, salt)))


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def revalidate_pages(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


def current_user(request: Request):
    token = request.cookies.get(COOKIE)
    if token:
        with database() as con:
            row = con.execute(
                "SELECT username, role FROM sessions JOIN users USING (username) WHERE id_hash = ?",
                (session_hash(token),)).fetchone()
        if row:
            return dict(row)
    raise HTTPException(401, "Sign in to continue")


async def raw_body(request: Request):
    # Bodies are parsed by hand so that a missing session is 401 before any 422.
    return await request.body()


User = Annotated[dict, Depends(current_user)]
RawBody = Annotated[bytes, Depends(raw_body)]


def fields(raw):
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Body must be valid JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(422, "Body must be a JSON object")
    return body


def text(value, name):
    """A string that can be stored: lone surrogates cannot be encoded."""
    if isinstance(value, str):
        try:
            value.encode()
            return value
        except UnicodeEncodeError:
            pass
    raise HTTPException(422, f"{name} must be text")


def choice(value, allowed, name):
    if value not in allowed:
        raise HTTPException(422, f"{name} must be one of: {', '.join(allowed)}")
    return value


def record(con, incident_id, version, actor, action):
    con.execute("INSERT INTO history VALUES (?, ?, ?, ?, ?)",
                (incident_id, version, actor, action, datetime.now(UTC).isoformat()))


def find(con, incident_id):
    # ids beyond SQLite's 64-bit range cannot exist
    if incident_id.isascii() and incident_id.isdigit() and len(incident_id) < 19:
        row = con.execute("SELECT * FROM incidents WHERE id = ?", (int(incident_id),)).fetchone()
        if row:
            return dict(row)
    raise HTTPException(404, "Incident not found")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.post("/api/login")
def login(response: Response, raw: RawBody):
    body = fields(raw)
    username = text(body.get("username"), "username")
    password = text(body.get("password"), "password")
    with database() as con:
        user = con.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    # hash outside any transaction: scrypt is slow and must not hold a database lock
    if not user or not hmac.compare_digest(user["hash"], password_hash(password, user["salt"])):
        raise HTTPException(401, "Wrong username or password")
    token = secrets.token_urlsafe(32)
    with database(write=True) as con:
        con.execute("INSERT INTO sessions VALUES (?, ?)", (session_hash(token), username))
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict")
    return {"username": username, "role": user["role"]}


@app.get("/api/me")
def me(user: User):
    return user


@app.post("/api/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        with database(write=True) as con:
            con.execute("DELETE FROM sessions WHERE id_hash = ?", (session_hash(token),))
    response.delete_cookie(COOKIE, httponly=True, samesite="strict")
    return {"ok": True}


@app.get("/api/incidents")
def list_incidents(user: User, q: str = "", status: str = "", priority: str = "",
                   assignee: str = ""):
    wanted = {name: choice(value, allowed, name) for name, value, allowed in (
        ("status", status, STATUSES), ("priority", priority, PRIORITIES),
        ("assignee", assignee, ENGINEERS)) if value}
    with database() as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM incidents ORDER BY id DESC")]
    # casefold in Python: SQLite only folds ASCII
    needle = q.casefold()
    return [r for r in rows
            if needle in r["title"].casefold() and all(r[k] == v for k, v in wanted.items())]


@app.post("/api/incidents", status_code=201)
def create_incident(user: User, raw: RawBody):
    if user["role"] != "lead":
        raise HTTPException(403, "Only a lead can create incidents")
    body = fields(raw)
    title = text(body.get("title"), "title").strip()
    if not 1 <= len(title) <= 100:
        raise HTTPException(422, "title must be 1 to 100 characters")
    priority = choice(body.get("priority"), PRIORITIES, "priority")
    assignee = choice(body.get("assignee"), ENGINEERS, "assignee")
    with database(write=True) as con:
        new_id = con.execute(
            "INSERT INTO incidents (title, priority, assignee, status, version) "
            "VALUES (?, ?, ?, 'open', 1)", (title, priority, assignee)).lastrowid
        record(con, new_id, 1, user["username"], "created")
    return {"id": new_id, "title": title, "priority": priority, "assignee": assignee,
            "status": "open", "version": 1}


@app.patch("/api/incidents/{incident_id}")
def update_incident(incident_id: str, user: User,
                    raw: RawBody):
    body = fields(raw)
    version = body.get("version")
    if type(version) is not int:  # bool is an int subclass
        raise HTTPException(422, "version must be an integer")
    if ("status" in body) == ("assignee" in body):
        raise HTTPException(422, "Send exactly one of status or assignee")
    field = "status" if "status" in body else "assignee"
    value = choice(body[field], STATUSES if field == "status" else ENGINEERS, field)
    engineer = user["role"] != "lead"
    with database(write=True) as con:
        item = find(con, incident_id)
        if engineer and (field != "status" or value != "resolved"):
            raise HTTPException(403, "Engineers can only resolve their own incidents")
        # before the ownership check: losing a race with a reassignment is a stale edit
        if version != item["version"]:
            raise HTTPException(409, "This incident changed. Reload it and try again")
        if engineer and item["assignee"] != user["username"]:
            raise HTTPException(403, "Engineers can only resolve their own incidents")
        if field == "assignee" and item["status"] != "open":
            raise HTTPException(409, "A resolved incident cannot be reassigned")
        if item[field] == value:
            raise HTTPException(409, f"The {field} is already {value}")
        # field is one of two literals chosen above, never request text
        changed = con.execute(
            f"UPDATE incidents SET {field} = ?, version = version + 1 "
            "WHERE id = ? AND version = ?", (value, item["id"], version))
        if changed.rowcount != 1:
            raise HTTPException(409, "This incident changed. Reload it and try again")
        action = ("assigned" if field == "assignee"
                  else "resolved" if value == "resolved" else "reopened")
        record(con, item["id"], version + 1, user["username"], action)
    return {**item, field: value, "version": version + 1}


@app.get("/api/incidents/{incident_id}/history")
def incident_history(incident_id: str, user: User):
    with database() as con:
        item = find(con, incident_id)
        return [dict(r) for r in con.execute(
            "SELECT actor, action, version, timestamp FROM history "
            "WHERE incident_id = ? ORDER BY version", (item["id"],))]


@app.get("/api/metrics")
def metrics(user: User):
    with database() as con:
        return dict(con.execute(
            """SELECT COUNT(*) AS total,
                      COUNT(*) FILTER (WHERE status = 'open') AS open,
                      COUNT(*) FILTER (WHERE status = 'resolved') AS resolved,
                      COUNT(*) FILTER (WHERE status = 'open' AND priority IN ('P1', 'P2')) AS urgent
               FROM incidents""").fetchone())


app.mount("/static", StaticFiles(directory=STATIC), name="static")
