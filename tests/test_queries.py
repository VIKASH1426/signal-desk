import unittest
from datetime import UTC, datetime, timedelta

from helpers import ApiTest

SEED = [  # title, priority, assignee, resolved
    ("100% disk", "P1", "alex", False),
    ("100 disk", "P2", "sam", False),
    ("db_primary", "P3", "alex", False),
    ("dbXprimary", "P4", "sam", False),
    ("ΟΔΟΣ outage", "P1", "sam", True),
    ("Straße closed", "P2", "alex", True),
    ("Checkout LAG", "P2", "alex", False),
]


class QueryTest(ApiTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lead, cls.alex = cls.client("lead"), cls.client("alex")
        for title, priority, assignee, resolved in SEED:
            item = cls.lead.post("/api/incidents", json={
                "title": title, "priority": priority, "assignee": assignee}).json()
            if resolved:
                r = cls.lead.patch(f"/api/incidents/{item['id']}",
                                   json={"version": 1, "status": "resolved"})
                assert r.status_code == 200, r.text

    def titles(self, **params):
        return [i["title"] for i in self.listing(self.alex, **params)]

    def test_newest_first_and_empty_q_matches_all(self):
        newest = [s[0] for s in reversed(SEED)]
        self.assertEqual(self.titles(), newest)
        self.assertEqual(self.titles(q=""), newest)
        ids = [i["id"] for i in self.listing(self.alex)]
        self.assertEqual(ids, sorted(ids, reverse=True))

    def test_q_is_a_literal_casefolded_substring(self):
        cases = {"%": ["100% disk"], "0% d": ["100% disk"], "_": ["db_primary"],
                 "b_p": ["db_primary"], "checkout lag": ["Checkout LAG"],
                 "οδος": ["ΟΔΟΣ outage"], "οδοσ": ["ΟΔΟΣ outage"], "ΟΔΟΣ": ["ΟΔΟΣ outage"],
                 "ς": ["ΟΔΟΣ outage"], "STRASSE": ["Straße closed"],
                 "' OR 1=1 --": [], "\\": [], "*": []}
        for q, expected in cases.items():
            with self.subTest(q=q):
                self.assertEqual(self.titles(q=q), expected)

    def test_filters_combine_with_and(self):
        self.assertEqual(self.titles(status="resolved"), ["Straße closed", "ΟΔΟΣ outage"])
        self.assertEqual(self.titles(priority="P1"), ["ΟΔΟΣ outage", "100% disk"])
        self.assertEqual(self.titles(assignee="sam"), ["ΟΔΟΣ outage", "dbXprimary", "100 disk"])
        self.assertEqual(self.titles(status="open", priority="P2", assignee="alex", q="lag"),
                         ["Checkout LAG"])
        self.assertEqual(self.titles(status="open", q="οδος"), [])

    def test_unknown_filter_value_gets_422(self):
        for params in ({"status": "closed"}, {"priority": "P9"}, {"assignee": "bob"}):
            with self.subTest(params=params):
                self.assertError(self.alex.get("/api/incidents", params=params), 422)

    def test_metrics_are_global_and_urgent_is_open_p1_and_p2(self):
        # open P1/P2: "100% disk", "100 disk", "Checkout LAG"; resolved P1 and P2 do not count
        expected = {"total": 7, "open": 5, "resolved": 2, "urgent": 3}
        for who, params in ((self.lead, {}), (self.alex, {"status": "resolved", "q": "disk"})):
            body = who.get("/api/metrics", params=params).json()
            self.assertEqual({k: body[k] for k in expected}, expected)
            self.assertTrue(all(type(body[k]) is int for k in expected), body)


class HistoryTest(ApiTest):
    def test_empty_database_metrics_are_zero(self):
        body = self.client("sam").get("/api/metrics").json()
        self.assertEqual([body[k] for k in ("total", "open", "resolved", "urgent")], [0, 0, 0, 0])

    def test_history_lists_who_did_what_oldest_first(self):
        start = datetime.now(UTC) - timedelta(seconds=5)
        lead, sam = self.client("lead"), self.client("sam")
        item = self.create(lead, assignee="alex")
        url = f"/api/incidents/{item['id']}"
        for client, version, change in [(lead, 1, {"assignee": "sam"}),
                                        (sam, 2, {"status": "resolved"}),
                                        (lead, 3, {"status": "open"})]:
            r = client.patch(url, json={"version": version, **change})
            self.assertEqual(r.status_code, 200, r.text)
        events = self.history(sam, item["id"])
        self.assertEqual([(e["actor"], e["action"], e["version"]) for e in events],
                         [("lead", "created", 1), ("lead", "assigned", 2),
                          ("sam", "resolved", 3), ("lead", "reopened", 4)])
        times = [datetime.fromisoformat(e["timestamp"]) for e in events]
        for when in times:
            self.assertEqual(when.utcoffset(), timedelta(0), "timestamp must be UTC")
            self.assertTrue(start <= when <= datetime.now(UTC) + timedelta(seconds=5))
        self.assertEqual(times, sorted(times))


if __name__ == "__main__":
    unittest.main()
