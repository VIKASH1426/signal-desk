"""Story 2 repair: a list load overtaken by sign-out must end quietly."""
import unittest

import test_ui
from playwright.sync_api import expect

setUpModule = test_ui.setUpModule
tearDownModule = test_ui.tearDownModule


class SignOutTest(unittest.TestCase):
    setUp = test_ui.UiTest.setUp
    tearDown = test_ui.UiTest.tearDown  # fails on any page error
    page = test_ui.UiTest.page
    sign_in = test_ui.UiTest.sign_in

    def test_sign_out_while_the_first_list_load_is_held(self):
        page = self.page()
        held = []
        page.route("**/api/incidents", lambda route: held.append(route))
        self.sign_in(page, "lead")
        while not held:
            page.wait_for_timeout(20)
        page.get_by_test_id("logout").click()
        expect(page.get_by_test_id("username")).to_be_visible()
        held[0].continue_()
        expect(page.get_by_test_id("login")).to_be_enabled()  # the sign-in handler has finished
        expect(page.get_by_test_id("login-error")).to_be_hidden()

    def test_session_revoked_mid_use(self):
        page = self.page("lead")
        expect(page.get_by_test_id("empty")).to_be_visible()
        self.assertTrue(page.request.post(self.server.url + "/api/logout").ok)
        page.get_by_test_id("search").fill("x")
        expect(page.get_by_test_id("username")).to_be_visible()
        page.wait_for_timeout(300)  # let the overtaken load settle
        expect(page.get_by_test_id("login-error")).to_have_text("Your session ended. Sign in again.")
