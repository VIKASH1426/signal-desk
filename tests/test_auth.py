import re
import unittest

from helpers import PASSWORD, ApiTest, user_rows

PROTECTED = [
    ("GET", "/api/me", None),
    ("GET", "/api/incidents", None),
    ("POST", "/api/incidents", {"title": "x", "priority": "P1", "assignee": "alex"}),
    ("POST", "/api/incidents", {}),
    ("PATCH", "/api/incidents/1", {"version": 1, "status": "resolved"}),
    ("PATCH", "/api/incidents/999", {"version": 1, "status": "resolved"}),
    ("GET", "/api/incidents/1/history", None),
    ("GET", "/api/metrics", None),
]


class AuthTest(ApiTest):
    def login(self, client, username="lead", password=PASSWORD):
        return client.post("/api/login", json={"username": username, "password": password})

    def test_login_returns_identity_and_a_protected_cookie(self):
        c = self.client()
        r = self.login(c)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["username"], r.json()["role"]), ("lead", "lead"))
        cookie = r.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertRegex(cookie, r"samesite=(lax|strict)")
        for response in (r, c.get("/api/me")):
            keys = " ".join(response.json()).lower()
            self.assertIsNone(re.search("password|hash|salt|session|token", keys), keys)

    def test_wrong_credentials_get_401_and_no_cookie(self):
        for username, password in [("lead", "wrong"), ("lead", ""), ("lead", PASSWORD + " "),
                                   ("nobody", PASSWORD), ("' OR 1=1 --", PASSWORD)]:
            with self.subTest(username=username, password=password):
                r = self.login(self.client(), username, password)
                self.assertError(r, 401, 422) if not password else self.assertError(r, 401)
                self.assertNotIn("set-cookie", r.headers)

    def test_malformed_login_gets_422(self):
        c = self.client()
        for body in ({}, {"username": "lead"}, {"password": PASSWORD},
                     {"username": 1, "password": 2}, []):
            with self.subTest(body=body):
                self.assertError(c.post("/api/login", json=body), 422)
        self.assertError(c.post("/api/login", content=b"{not json",
                                headers={"content-type": "application/json"}), 422)

    def test_every_protected_route_needs_a_valid_session(self):
        lead = self.client("lead")
        self.create(lead)
        name = next(iter(lead.cookies))
        before = self.snapshot(lead)
        for label, headers in [("none", {}), ("forged", {"cookie": f"{name}=forged"}),
                               ("empty", {"cookie": f"{name}="}),
                               ("role claim", {"cookie": "role=lead; username=lead"})]:
            for method, path, body in PROTECTED:
                with self.subTest(session=label, method=method, path=path):
                    r = self.client().request(method, path, json=body, headers=headers)
                    self.assertError(r, 401)
        self.assertEqual(self.snapshot(lead), before)

    def test_logout_revokes_that_session_only(self):
        first, other = self.client("alex"), self.client("alex")
        name, value = next(iter(first.cookies.items()))
        self.assertNotEqual(value, other.cookies[name])
        self.assertIn(first.post("/api/logout").status_code, (200, 204))
        replay = self.client().get("/api/me", headers={"cookie": f"{name}={value}"})
        self.assertError(replay, 401)
        self.assertEqual(other.get("/api/me").status_code, 200)
        self.assertIn(self.client().post("/api/logout").status_code, (200, 204, 401))

    def test_database_holds_no_plain_password_or_raw_session_id(self):
        session = next(iter(self.client("sam").cookies.values())).strip('"')
        self.assertGreaterEqual(len(session), 20)
        stored = b"".join(p.read_bytes() for p in self.db.parent.iterdir() if p.is_file())
        self.assertNotIn(PASSWORD.encode(), stored)
        self.assertNotIn(session.encode(), stored)
        # same demo password, so any long value shared by all three users is an unsalted hash
        columns = list(zip(*user_rows(self.db)))
        shared = [c[0] for c in columns
                  if len(set(c)) == 1 and isinstance(c[0], (str, bytes)) and len(c[0]) >= 32
                  and not re.match(r"\d{4}-\d\d-", str(c[0]))]
        self.assertEqual(shared, [])


if __name__ == "__main__":
    unittest.main()
