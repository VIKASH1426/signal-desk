"""Failed logins must not starve writers; a stale resolve after reassignment is 409."""
import threading
import time

from helpers import ApiTest

LOOPS = 40
SECONDS = 4


class LoginLoadTest(ApiTest):
    def test_wrong_password_flood_does_not_block_lead_creates(self):
        lead = self.client("lead")
        flood = [self.client() for _ in range(LOOPS)]
        stop = threading.Event()
        statuses = []

        def guess(c):
            c.timeout = 30
            while not stop.is_set():
                statuses.append(c.post("/api/login",
                                       json={"username": "lead", "password": "wrong"}).status_code)

        threads = [threading.Thread(target=guess, args=(c,)) for c in flood]
        for t in threads:
            t.start()
        creates = []  # (status, seconds)
        try:
            lead.timeout = 30
            end = time.monotonic() + SECONDS
            while time.monotonic() < end:
                began = time.monotonic()
                r = lead.post("/api/incidents",
                              json={"title": "Under load", "priority": "P2", "assignee": "sam"})
                creates.append((r.status_code, time.monotonic() - began))
        finally:
            stop.set()
            for t in threads:
                t.join()
        self.assertEqual(set(statuses), {401})
        self.assertEqual({s for s, _ in creates}, {201})
        self.assertLess(max(d for _, d in creates), 3)


class StaleResolveTest(ApiTest):
    def test_stale_resolve_after_reassignment_is_409(self):
        lead, alex = self.client("lead"), self.client("alex")
        item = self.create(lead, assignee="alex")
        url = f"/api/incidents/{item['id']}"
        r = lead.patch(url, json={"version": item["version"], "assignee": "sam"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertError(alex.patch(url, json={"version": item["version"], "status": "resolved"}),
                         409)
