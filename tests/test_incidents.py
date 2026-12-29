# ruff: noqa: B023  (each lambda is called inside its own loop turn)
import sqlite3
import unittest

from helpers import ApiTest, tables

JSON = {"content-type": "application/json"}


class IncidentTest(ApiTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lead, cls.alex, cls.sam = cls.client("lead"), cls.client("alex"), cls.client("sam")

    def patch(self, client, incident, **body):
        return client.patch(f"/api/incidents/{incident['id']}",
                            json={"version": incident["version"], **body})

    def accepted(self, client, incident, **body):
        r = self.patch(client, incident, **body)
        self.assertEqual(r.status_code, 200, r.text)
        keys = ("id", "title", "priority", "assignee", "status")
        expected = {**{k: incident[k] for k in keys}, **body, "version": incident["version"] + 1}
        self.assertEqual({k: r.json()[k] for k in expected}, expected)
        return r.json()

    def refused(self, request, *codes):
        before = self.snapshot(self.lead)
        self.assertError(request(), *codes)
        self.assertEqual(self.snapshot(self.lead), before, "a refused request changed data")

    def test_create_returns_the_new_object(self):
        item = self.create(self.lead, "  Checkout lag \t", "P2", "sam")
        self.assertIs(type(item["id"]), int)
        self.assertEqual([item[k] for k in ("title", "priority", "assignee", "status", "version")],
                         ["Checkout lag", "P2", "sam", "open", 1])
        self.assertIn(item, self.listing(self.alex))

    def test_title_bounds_duplicates_and_literal_text(self):
        for title, stored in [("a", "a"), ("b" * 100, "b" * 100), (f"  {'c' * 100}  ", "c" * 100),
                              ("<img src=x onerror=alert(1)>", "<img src=x onerror=alert(1)>"),
                              ("Same", "Same"), ("Same", "Same")]:
            with self.subTest(title=title):
                self.assertEqual(self.create(self.lead, title)["title"], stored)

    def test_bad_create_input_gets_422(self):
        good = {"title": "ok", "priority": "P1", "assignee": "alex"}
        bad = [{**good, "title": t} for t in ("", "   ", "d" * 101, None, 7, ["x"])]
        bad += [{**good, "priority": p} for p in ("P0", "P5", "p1", "", 1, None)]
        bad += [{**good, "assignee": a} for a in ("lead", "bob", "", None, "Alex")]
        bad += [{k: v for k, v in good.items() if k != drop} for drop in good]
        bad += [{}, [], "text"]
        for body in bad:
            with self.subTest(body=body):
                self.refused(lambda: self.lead.post("/api/incidents", json=body), 422)
        for raw in (b"{", b"", b'{"title":"\\ud800","priority":"P1","assignee":"alex"}'):
            with self.subTest(raw=raw):
                self.refused(lambda: self.lead.post("/api/incidents", content=raw, headers=JSON),
                             422)

    def test_engineer_cannot_create(self):
        for who in (self.alex, self.sam):
            self.refused(lambda: who.post("/api/incidents", json={
                "title": "no", "priority": "P1", "assignee": "alex"}), 403)

    def test_lead_reassigns_resolves_and_reopens(self):
        item = self.create(self.lead)
        item = self.accepted(self.lead, item, assignee="sam")
        item = self.accepted(self.lead, item, status="resolved")
        item = self.accepted(self.lead, item, status="open")
        self.accepted(self.lead, item, assignee="alex")

    def test_engineer_resolves_own_open_incident_only(self):
        item = self.create(self.lead, assignee="alex")
        self.refused(lambda: self.patch(self.sam, item, status="resolved"), 403)
        self.refused(lambda: self.patch(self.alex, item, assignee="sam"), 403)
        self.refused(lambda: self.patch(self.sam, item, assignee="sam"), 403)
        self.refused(lambda: self.patch(self.alex, item, status="open"), 403, 409)
        done = self.accepted(self.alex, item, status="resolved")
        self.refused(lambda: self.patch(self.alex, done, status="open"), 403)
        self.refused(lambda: self.patch(self.sam, done, status="open"), 403)
        self.refused(lambda: self.patch(self.alex, done, status="resolved"), 409)
        self.refused(lambda: self.patch(self.alex, done, assignee="sam"), 403, 409)

    def test_reassigned_engineer_loses_the_right_to_resolve(self):
        item = self.accepted(self.lead, self.create(self.lead, assignee="alex"), assignee="sam")
        self.refused(lambda: self.patch(self.alex, item, status="resolved"), 403)
        self.accepted(self.sam, item, status="resolved")

    def test_same_state_resolved_reassign_and_stale_version_get_409(self):
        item = self.create(self.lead)
        self.refused(lambda: self.patch(self.lead, item, status="open"), 409)
        self.refused(lambda: self.patch(self.lead, item, assignee="alex"), 409)
        done = self.accepted(self.lead, item, status="resolved")
        self.refused(lambda: self.patch(self.lead, done, status="resolved"), 409)
        self.refused(lambda: self.patch(self.lead, done, assignee="sam"), 409)
        self.refused(lambda: self.patch(self.lead, item, status="open"), 409)  # stale
        for version in (99, 0, -1, 10**30):
            with self.subTest(version=version):
                self.refused(lambda: self.patch(self.lead, {**done, "version": version},
                                                status="open"), 409, 422)

    def test_missing_incident_gets_404(self):
        for who in (self.lead, self.alex):
            self.refused(lambda: self.patch(who, {"id": 999999, "version": 1},
                                            status="resolved"), 404)
            self.assertError(who.get("/api/incidents/999999/history"), 404)
        for bad_id in ("abc", "10000000000000000000000000000"):
            self.assertError(self.lead.get(f"/api/incidents/{bad_id}/history"), 404, 422)
            self.refused(lambda: self.lead.patch(f"/api/incidents/{bad_id}", json={
                "version": 1, "status": "resolved"}), 404, 422)

    def test_bad_patch_input_gets_422(self):
        item = self.create(self.lead)
        url = f"/api/incidents/{item['id']}"
        bad = [{}, {"version": 1}, {"status": "resolved"}, {"assignee": "sam"},
               {"version": 1, "status": "resolved", "assignee": "sam"},
               {"version": 1, "status": "closed"}, {"version": 1, "status": None},
               {"version": 1, "assignee": "lead"}, {"version": 1, "assignee": "bob"},
               {"version": "abc", "status": "resolved"}, {"version": None, "status": "resolved"},
               {"version": 1.5, "status": "resolved"}, {"version": True, "status": "resolved"},
               []]
        for body in bad:
            with self.subTest(body=body):
                self.refused(lambda: self.lead.patch(url, json=body), 422)
        self.refused(lambda: self.lead.patch(url, content=b"{", headers=JSON), 422)


class AtomicWriteTest(ApiTest):
    def test_change_is_rolled_back_when_its_history_event_cannot_be_written(self):
        lead = self.client("lead")
        item = self.create(lead)
        before = self.snapshot(lead)
        history = [n for n, rows in tables(self.db).items()
                   if any("created" in row for row in rows)]
        self.assertTrue(history, "no table stores the 'created' action")
        con = sqlite3.connect(self.db)
        with con:
            for name in history:
                con.execute(f'CREATE TRIGGER fail_{name} BEFORE INSERT ON "{name}" '
                            "BEGIN SELECT RAISE(ABORT, 'forced failure'); END")
        con.close()
        r = lead.patch(f"/api/incidents/{item['id']}", json={"version": 1, "status": "resolved"})
        self.assertGreaterEqual(r.status_code, 400)
        r = lead.post("/api/incidents",
                      json={"title": "orphan", "priority": "P1", "assignee": "alex"})
        self.assertGreaterEqual(r.status_code, 400)
        self.assertEqual(self.snapshot(self.client("lead")), before)


if __name__ == "__main__":
    unittest.main()
