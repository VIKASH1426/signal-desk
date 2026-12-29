import http.client
import unittest

from helpers import ROLES, ApiTest, Server, user_rows


class StartupTest(ApiTest):
    def test_health_body(self):
        r = self.client().get("/health")
        self.assertEqual((r.status_code, r.json()), (200, {"ok": True}))

    def test_root_serves_local_html(self):
        r = self.client().get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers["content-type"])
        self.assertNotIn("https://", r.text)

    def test_fresh_database_has_three_users_and_no_incidents(self):
        self.assertEqual(len(user_rows(self.db)), 3)
        for name, role in ROLES.items():
            me = self.client(name).get("/api/me").json()
            self.assertEqual((me["username"], me["role"]), (name, role))
        self.assertEqual(self.listing(self.client("lead")), [])

    def test_files_outside_static_are_never_served(self):
        self.assertTrue(self.db.exists())
        paths = ["/app.py", "/PROJECT.md", "/docs/state.md", "/docs/.workflow/context-buffon.md",
                 "/arena.db", "/static/arena.db", "/static/../app.py", "/static/%2e%2e/app.py",
                 "/static/..%2fapp.py", "/static/..%5capp.py", "/static/..%2fPROJECT.md",
                 "/%2e%2e/app.py", "/static/" + str(self.db).replace("\\", "/")]
        for path in paths:
            with self.subTest(path=path):
                con = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
                con.request("GET", path)  # sent raw, so ".." is not normalised away
                status = con.getresponse().status
                con.close()
                self.assertIn(status, (400, 404))

    def test_no_page_loads_from_a_cdn(self):
        for path in ("/docs", "/redoc"):
            self.assertNotIn("cdn.", self.client().get(path).text, path)


class RestartTest(ApiTest):
    def test_restart_keeps_incidents_history_and_three_users(self):
        lead = self.client("lead")
        first = self.create(lead, "Before restart")
        self.create(lead, "Second", "P3", "sam")
        r = lead.patch(f"/api/incidents/{first['id']}", json={"version": 1, "status": "resolved"})
        self.assertEqual(r.status_code, 200, r.text)
        before = self.snapshot(lead)
        users = user_rows(self.db)

        self.server.stop()  # hard kill: committed data must already be on disk
        type(self).server = Server(self.db)

        lead = self.client("lead")
        self.assertEqual(self.snapshot(lead), before)
        self.assertEqual(user_rows(self.db), users)
        self.assertEqual(len(users), 3)
        self.assertGreater(self.create(lead)["id"], max(i["id"] for i in before[0]))


if __name__ == "__main__":
    unittest.main()
