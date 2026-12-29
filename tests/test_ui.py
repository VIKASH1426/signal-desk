"""Story 2: the on-call desk in a real browser against the real app."""
import contextlib
import re
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from helpers import PASSWORD, ROOT, ApiTest, Server
from playwright.sync_api import Error, expect, sync_playwright

XSS = "<img src=x onerror=alert(1)>"
SOME_TEXT = re.compile(r"\S")
NO_SCROLL = "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
STYLE = """e => { const s = getComputedStyle(e); return [s.outlineStyle, s.outlineWidth,
  s.outlineColor, s.boxShadow, s.borderColor, s.backgroundColor].join('|') }"""
expect.set_options(timeout=4000)


def setUpModule():
    global pw, browser
    pw = sync_playwright().start()
    browser = pw.chromium.launch()


def tearDownModule():
    browser.close()
    pw.stop()


class UiTest(unittest.TestCase):
    """Fresh database per test. Every page is watched for dialogs, errors and foreign requests."""

    create = ApiTest.create
    history = ApiTest.history
    listing = ApiTest.listing

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.server = Server(Path(tmp.name) / "arena.db")
        self.addCleanup(self.server.stop)
        self.problems = []

    def tearDown(self):
        self.assertEqual(self.problems, [])

    def api(self, user):
        """A signed-in API client, to arrange data and confirm what was saved."""
        c = httpx.Client(base_url=self.server.url, timeout=10)
        self.addCleanup(c.close)
        r = c.post("/api/login", json={"username": user, "password": PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        return c

    def page(self, user=None, width=1280):
        context = browser.new_context(viewport={"width": width, "height": 800})
        self.addCleanup(context.close)
        context.set_default_timeout(4000)
        page = context.new_page()

        def dialog(d):
            self.problems.append("dialog: " + d.message)
            d.dismiss()

        def request(r):
            if not r.url.startswith((self.server.url + "/", "data:", "blob:")):
                self.problems.append("foreign request: " + r.url)

        page.on("dialog", dialog)
        context.on("request", request)
        page.on("pageerror", lambda e: self.problems.append(f"page error: {e}"))
        page.goto(self.server.url + "/")
        if user:
            self.sign_in(page, user)
        return page

    def sign_in(self, page, user, password=PASSWORD):
        page.get_by_test_id("username").fill(user)
        page.get_by_test_id("password").fill(password)
        page.get_by_test_id("login").click()
        if password == PASSWORD:
            expect(page.get_by_test_id("identity")).to_contain_text(user)

    def rows(self, page):
        return page.locator('[data-testid="incident"]:visible')

    def row(self, page, title):
        return self.rows(page).filter(
            has=page.get_by_test_id("name").get_by_text(title, exact=True))

    def names(self, page, *titles):
        expect(self.rows(page).get_by_test_id("name")).to_have_text(list(titles))

    def counts(self, page, total, open_, resolved, urgent):
        for name, value in (("total", total), ("open", open_), ("resolved", resolved),
                            ("urgent", urgent)):
            expect(page.get_by_test_id(name)).to_have_text(str(value))

    def events(self, page, client, incident_id, *expected):
        events = page.locator('[data-testid="history"]:visible').get_by_test_id("event")
        expect(events).to_have_count(len(expected))
        saved = self.history(client, incident_id)
        for n, (actor, action) in enumerate(expected):
            expect(events.nth(n)).to_contain_text(actor)
            expect(events.nth(n)).to_contain_text(re.compile(action, re.IGNORECASE))
            expect(events.nth(n).locator("time")).to_have_attribute(
                "datetime", saved[n]["timestamp"])

    def test_lead_flow(self):
        page = self.page()
        for field, label in (("username", "user"), ("password", "password")):
            expect(page.get_by_test_id(field)).to_have_accessible_name(re.compile(label, re.IGNORECASE))
        self.sign_in(page, "lead")
        expect(page.get_by_test_id("identity")).to_contain_text(re.compile("lead", re.IGNORECASE))
        self.counts(page, 0, 0, 0, 0)
        expect(page.get_by_test_id("empty")).to_have_text(SOME_TEXT)

        page.get_by_test_id("title").fill("  Checkout lag  ")
        page.get_by_test_id("priority").select_option("P1")
        page.get_by_test_id("assignee").select_option("alex")
        page.get_by_test_id("create").click()
        self.names(page, "Checkout lag")
        expect(page.get_by_test_id("empty")).to_be_hidden()
        self.counts(page, 1, 1, 0, 1)
        row = self.row(page, "Checkout lag")
        for text in ("P1", "alex"):
            expect(row).to_contain_text(text)

        row.get_by_test_id("reassign").click()
        expect(row).to_contain_text("sam")
        toggle = row.get_by_test_id("toggle")
        expect(toggle).to_have_accessible_name(re.compile("resolve", re.IGNORECASE))
        toggle.click()
        expect(toggle).to_have_accessible_name(re.compile("reopen", re.IGNORECASE))
        expect(row.get_by_test_id("reassign")).to_be_hidden()
        self.counts(page, 1, 0, 1, 0)
        toggle.click()
        expect(toggle).to_have_accessible_name(re.compile("resolve", re.IGNORECASE))
        self.counts(page, 1, 1, 0, 1)

        page.reload()
        self.names(page, "Checkout lag")
        expect(row).to_contain_text("sam")
        self.counts(page, 1, 1, 0, 1)
        row.get_by_test_id("details").click()
        lead = self.api("lead")
        self.events(page, lead, self.listing(lead)[0]["id"], ("lead", "created"),
                    ("lead", "assigned"), ("lead", "resolved"), ("lead", "reopened"))

        page.get_by_test_id("logout").click()
        expect(page.get_by_test_id("username")).to_be_visible()
        expect(self.rows(page)).to_have_count(0)
        page.reload()
        expect(page.get_by_test_id("username")).to_be_visible()
        expect(page.get_by_test_id("logout")).to_be_hidden()

    def test_engineer_sees_only_allowed_controls(self):
        lead = self.api("lead")
        mine = self.create(lead, "Mine", "P2", "alex")
        self.create(lead, "Theirs", "P3", "sam")
        done = self.create(lead, "Done already", "P4", "alex")
        lead.patch(f"/api/incidents/{done['id']}", json={"version": 1, "status": "resolved"})
        page = self.page("lead")
        expect(page.get_by_test_id("create")).to_be_visible()
        page.get_by_test_id("logout").click()
        self.sign_in(page, "alex")  # same page: nothing of the lead's may linger
        expect(page.get_by_test_id("identity")).to_contain_text(re.compile("engineer", re.IGNORECASE))
        self.names(page, "Done already", "Theirs", "Mine")
        for control in ("title", "priority", "assignee", "create", "reassign"):
            expect(page.locator(f'[data-testid="{control}"]:visible')).to_have_count(0)
        for title in ("Theirs", "Done already"):
            expect(self.row(page, title).get_by_test_id("toggle")).to_be_hidden()
        row = self.row(page, "Mine")
        row.get_by_test_id("toggle").click()
        expect(row.get_by_test_id("toggle")).to_be_hidden()
        self.counts(page, 3, 1, 2, 0)
        page.reload()
        self.counts(page, 3, 1, 2, 0)
        row.get_by_test_id("details").click()
        self.events(page, lead, mine["id"], ("lead", "created"), ("alex", "resolved"))
        page.get_by_test_id("logout").click()
        expect(page.get_by_test_id("username")).to_be_visible()

    def test_search_and_filters_combine_and_counts_stay_global(self):
        lead = self.api("lead")
        self.create(lead, "Disk full", "P1", "alex")
        self.create(lead, "Disk slow", "P3", "sam")
        cache = self.create(lead, "Cache miss", "P2", "alex")
        lead.patch(f"/api/incidents/{cache['id']}", json={"version": 1, "status": "resolved"})
        page = self.page("lead")
        self.names(page, "Cache miss", "Disk slow", "Disk full")
        search = page.get_by_test_id("search")
        search.press_sequentially("DISK")
        self.names(page, "Disk slow", "Disk full")
        self.counts(page, 3, 2, 1, 1)
        page.get_by_test_id("filter-priority").select_option("P1")
        self.names(page, "Disk full")
        page.get_by_test_id("filter-priority").select_option("all")
        page.get_by_test_id("filter-assignee").select_option("sam")
        self.names(page, "Disk slow")
        page.get_by_test_id("filter-assignee").select_option("all")
        page.get_by_test_id("filter-status").select_option("resolved")
        self.names(page)
        expect(page.get_by_test_id("empty")).to_have_text(SOME_TEXT)
        no_matches = page.get_by_test_id("empty").inner_text()
        self.counts(page, 3, 2, 1, 1)
        search.fill("")
        self.names(page, "Cache miss")
        page.get_by_test_id("filter-status").select_option("open")
        self.names(page, "Disk slow", "Disk full")
        page.get_by_test_id("filter-status").select_option("all")
        self.names(page, "Cache miss", "Disk slow", "Disk full")

        # a second, empty database: the "no incidents" wording must differ
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        other = Server(Path(tmp.name) / "empty.db")
        self.addCleanup(other.stop)
        self.server = other
        empty_page = self.page("lead")
        expect(empty_page.get_by_test_id("empty")).to_have_text(SOME_TEXT)
        self.assertNotEqual(empty_page.get_by_test_id("empty").inner_text(), no_matches)

    def test_late_search_response_does_not_overwrite_newer_one(self):
        lead = self.api("lead")
        self.create(lead, "Disk full")
        self.create(lead, "Cache miss")
        page = self.page("lead")
        self.names(page, "Cache miss", "Disk full")
        held = []

        def slow_disk(route):
            if parse_qs(urlsplit(route.request.url).query).get("q") == ["disk"]:
                held.append(route)
            else:
                route.continue_()

        page.route("**/api/incidents?*", slow_disk)
        page.get_by_test_id("search").fill("disk")
        page.wait_for_timeout(700)  # outlast any debounce
        page.get_by_test_id("search").fill("cache")
        self.names(page, "Cache miss")
        for route in held:
            with contextlib.suppress(Error):  # the UI may have aborted it
                route.continue_()
        page.wait_for_timeout(500)
        self.names(page, "Cache miss")

    def test_stale_edit_explains_shows_current_data_and_next_attempt_works(self):
        lead_api = self.api("lead")
        item = self.create(lead_api, "Queue stuck", "P1", "alex")
        lead, alex = self.page("lead"), self.page("alex")
        lead_row, alex_row = self.row(lead, "Queue stuck"), self.row(alex, "Queue stuck")
        expect(lead_row).to_be_visible()
        alex_row.get_by_test_id("toggle").click()
        expect(alex_row.get_by_test_id("toggle")).to_be_hidden()

        lead_row.get_by_test_id("reassign").click()  # lead's row is out of date
        notice = lead.get_by_test_id("notice")
        expect(notice).to_be_visible()
        expect(notice).to_have_text(SOME_TEXT)
        expect(notice).to_have_attribute("role", re.compile("status|alert"))
        toggle = lead_row.get_by_test_id("toggle")
        expect(toggle).to_have_accessible_name(re.compile("reopen", re.IGNORECASE))
        self.counts(lead, 1, 0, 1, 0)
        toggle.click()
        expect(toggle).to_have_accessible_name(re.compile("resolve", re.IGNORECASE))

        # the other way round: alex's row is out of date after a reassignment
        alex.reload()
        expect(alex_row.get_by_test_id("toggle")).to_be_visible()
        with lead.expect_response(lambda r: r.request.method == "PATCH") as reassigned:
            lead_row.get_by_test_id("reassign").click()
        self.assertEqual(reassigned.value.status, 200)
        alex_row.get_by_test_id("toggle").click()
        expect(alex.get_by_test_id("notice")).to_have_text(SOME_TEXT)
        expect(alex_row).to_contain_text("sam")
        expect(alex_row.get_by_test_id("toggle")).to_be_hidden()
        self.assertEqual(self.listing(lead_api)[0],
                         {**item, "assignee": "sam", "version": 4})

    def test_wrong_password_failed_request_and_lost_session(self):
        page = self.page()
        self.sign_in(page, "lead", "wrong-password")
        error = page.get_by_test_id("login-error")
        expect(error).to_have_text(SOME_TEXT)
        wrong = error.inner_text()
        expect(page.get_by_test_id("logout")).to_be_hidden()
        self.sign_in(page, "lead")
        expect(error).to_be_hidden()
        expect(page.get_by_test_id("password")).to_be_hidden()
        lead = self.api("lead")

        page.route("**/api/incidents", lambda route: route.abort()
                   if route.request.method == "POST" else route.continue_())
        page.get_by_test_id("title").fill("Lost in transit")
        page.get_by_test_id("create").click()
        notice = page.get_by_test_id("notice")
        expect(notice).to_be_visible()
        expect(notice).to_have_text(SOME_TEXT)
        self.assertNotIn(notice.inner_text(), (wrong, ""))
        expect(page.get_by_test_id("title")).to_have_value("Lost in transit")  # not lost
        self.assertEqual(self.listing(lead), [])
        page.unroute("**/api/incidents")
        page.get_by_test_id("create").click()  # retry without reload
        self.names(page, "Lost in transit")

        page.context.clear_cookies()  # session gone mid-use
        self.row(page, "Lost in transit").get_by_test_id("toggle").click()
        expect(page.get_by_test_id("username")).to_be_visible()
        expect(self.rows(page)).to_have_count(0)
        self.sign_in(page, "lead")
        self.names(page, "Lost in transit")
        self.assertEqual(self.listing(lead)[0]["status"], "open")

    def test_markup_in_a_title_is_shown_literally(self):
        page = self.page("lead")
        page.get_by_test_id("title").fill(XSS)
        page.get_by_test_id("create").click()
        self.names(page, XSS)
        row = self.row(page, XSS)
        row.get_by_test_id("details").click()
        expect(page.locator('[data-testid="event"]:visible')).to_have_count(1)
        row.get_by_test_id("toggle").click()
        expect(row.get_by_test_id("toggle")).to_have_accessible_name(re.compile("reopen", re.IGNORECASE))
        page.reload()
        self.names(page, XSS)
        expect(page.locator('img[src="x"]')).to_have_count(0)

    def test_no_horizontal_scroll_at_1280_and_390(self):
        lead = self.api("lead")
        self.create(lead, "Checkout latency above threshold in eu-west", "P1", "alex")
        self.create(lead, "W" * 100, "P2", "sam")
        shots = ROOT / "docs" / "screenshots"
        shots.mkdir(exist_ok=True)
        for width in (1280, 390):
            page = self.page(width=width)
            expect(page.get_by_test_id("login")).to_be_visible()
            self.assertTrue(page.evaluate(NO_SCROLL), f"sign-in scrolls at {width}")
            self.sign_in(page, "lead")
            expect(self.rows(page)).to_have_count(2)
            self.rows(page).first.get_by_test_id("details").click()
            expect(page.locator('[data-testid="event"]:visible')).to_have_count(1)
            self.assertTrue(page.evaluate(NO_SCROLL), f"desk scrolls at {width}")
            for control in ("logout", "create", "search", "filter-status"):
                expect(page.get_by_test_id(control)).to_be_visible()
            page.screenshot(path=shots / f"story-2-{width}.png", full_page=True)

    def tab_to(self, page, target):
        """Reach the control with Tab alone and check that focus can be seen."""
        expect(target).to_be_visible()
        for _ in range(60):
            if target.evaluate("e => e === document.activeElement"):
                break
            page.keyboard.press("Tab")
        else:
            self.fail(f"Tab never reaches {target}")
        page.wait_for_timeout(200)
        focused = target.evaluate(STYLE)
        target.evaluate("e => e.blur()")
        page.wait_for_timeout(200)
        self.assertNotEqual(focused, target.evaluate(STYLE), f"no visible focus: {target}")
        target.focus()

    def test_keyboard_only_pass(self):
        page = self.page()
        by = page.get_by_test_id

        def use(target, keys=None, text=None):
            self.tab_to(page, target)
            if text:
                page.keyboard.type(text)
            if keys:
                page.keyboard.press(keys)

        use(by("username"), text="lead")
        use(by("password"), text=PASSWORD)
        use(by("login"), "Enter")
        use(by("title"), text="Keyboard only")
        use(by("priority"), text="P1")
        use(by("assignee"), text="sam")
        use(by("create"), "Enter")
        self.names(page, "Keyboard only")
        self.assertEqual(self.listing(self.api("lead"))[0]["assignee"], "sam")
        row = self.row(page, "Keyboard only")
        use(by("search"), text="key")
        use(by("filter-status"), text="open")
        use(by("filter-priority"), text="P1")
        use(by("filter-assignee"), text="sam")
        self.names(page, "Keyboard only")
        expect(by("filter-status")).to_have_value("open")
        use(row.get_by_test_id("reassign"), "Enter")
        expect(self.rows(page)).to_have_count(0)  # no longer matches the sam filter
        use(by("filter-assignee"), text="all")
        use(by("filter-status"), text="all")
        use(row.get_by_test_id("details"), "Enter")
        expect(page.locator('[data-testid="event"]:visible')).to_have_count(2)
        use(row.get_by_test_id("toggle"), "Enter")
        expect(row.get_by_test_id("toggle")).to_have_accessible_name(re.compile("reopen", re.IGNORECASE))
        use(row.get_by_test_id("toggle"), "Space")
        expect(row.get_by_test_id("toggle")).to_have_accessible_name(re.compile("resolve", re.IGNORECASE))
        use(by("logout"), "Enter")
        expect(by("username")).to_be_visible()


class ReadmeTest(unittest.TestCase):
    def test_readme_covers_start_tests_roles_and_limitations(self):
        self.assertTrue((ROOT / "README.md").is_file(), "README.md is missing")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for needed in ("uvicorn app:app", "ARENA_DB", "unittest discover -s tests",
                       "requirements-dev.txt", "playwright install", "lead", "engineer",
                       "alex", "sam"):
            self.assertIn(needed, readme)
        self.assertRegex(readme, r"(?im)^#+ .*limitation")
