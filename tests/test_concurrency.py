import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from helpers import ApiTest


class ConcurrentPatchTest(ApiTest):
    def test_two_updates_at_one_version_give_one_200_and_one_409(self):
        lead, second, alex = self.client("lead"), self.client("lead"), self.client("alex")
        races = [(second, {"assignee": "sam"}), (alex, {"status": "resolved"}),
                 (second, {"status": "resolved"})]
        with ThreadPoolExecutor(2) as pool:
            for round_no in range(30):
                item = self.create(lead, f"race {round_no}")
                url = f"/api/incidents/{item['id']}"
                other, change = races[round_no % len(races)]
                barrier = threading.Barrier(2)

                def send(client, body, url=url, barrier=barrier):
                    barrier.wait(timeout=5)
                    return client.patch(url, json={"version": 1, **body})

                jobs = [pool.submit(send, lead, {"status": "resolved"}),
                        pool.submit(send, other, change)]
                replies = [j.result() for j in jobs]
                with self.subTest(round=round_no):
                    self.assertEqual(sorted(r.status_code for r in replies), [200, 409],
                                     [r.text for r in replies])
                    winner = next(r.json() for r in replies if r.status_code == 200)
                    stored = next(i for i in self.listing(lead) if i["id"] == item["id"])
                    self.assertEqual(stored, {**stored, **winner})
                    self.assertEqual(stored["version"], 2)
                    self.assertEqual([e["version"] for e in self.history(lead, item["id"])], [1, 2])


if __name__ == "__main__":
    unittest.main()
