"""Starts the real app under uvicorn on a temporary ARENA_DB."""
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "Arena-demo-42!"
ROLES = {"lead": "lead", "alex": "engineer", "sam": "engineer"}


class Server:
    def __init__(self, db):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.port = port
        self.log = tempfile.TemporaryFile()  # noqa: SIM115
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env={**os.environ, "ARENA_DB": str(db)},
            stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.time() + 15
        while time.time() < deadline and self.proc.poll() is None:
            try:
                if httpx.get(self.url + "/health", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.05)
        self.log.seek(0)
        output = self.log.read().decode(errors="replace")[-1500:]
        self.stop()
        raise RuntimeError("server did not become ready:\n" + output)

    def stop(self):
        self.proc.kill()
        self.proc.wait(timeout=10)
        self.log.close()


class ApiTest(unittest.TestCase):
    """One server and one fresh database per test class."""

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(tmp.cleanup)
        cls.db = Path(tmp.name) / "arena.db"
        cls.clients = []
        cls.server = Server(cls.db)
        cls.addClassCleanup(cls._shutdown)

    @classmethod
    def _shutdown(cls):
        for c in cls.clients:
            c.close()
        cls.server.stop()

    @classmethod
    def client(cls, user=None):
        c = httpx.Client(base_url=cls.server.url, timeout=10)
        cls.clients.append(c)
        if user:
            r = c.post("/api/login", json={"username": user, "password": PASSWORD})
            assert r.status_code == 200, f"login {user}: {r.status_code} {r.text}"
        return c

    def assertError(self, response, *codes):
        self.assertIn(response.status_code, codes, f"{response.request.method} "
                      f"{response.request.url} -> {response.text[:300]}")
        body = response.json()
        self.assertTrue(body.get("detail") or body.get("message") or body.get("error"), body)

    def create(self, lead, title="Checkout lag", priority="P1", assignee="alex"):
        r = lead.post("/api/incidents",
                      json={"title": title, "priority": priority, "assignee": assignee})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def history(self, client, incident_id):
        r = client.get(f"/api/incidents/{incident_id}/history")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def listing(self, client, **params):
        r = client.get("/api/incidents", params=params)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def snapshot(self, client):
        rows = self.listing(client)
        return rows, {i["id"]: self.history(client, i["id"]) for i in rows}


def tables(db):
    """{table name: rows} for every table, without assuming the schema."""
    con = sqlite3.connect(db)
    try:
        names = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {n: con.execute(f'SELECT * FROM "{n}"').fetchall() for n in names}
    finally:
        con.close()


def user_rows(db):
    found = [rows for rows in tables(db).values()
             if {"lead", "alex", "sam", "engineer"} <= {v for row in rows for v in row
                                                        if isinstance(v, str)}]
    assert len(found) == 1, f"expected one users table, found {len(found)}"
    return found[0]
