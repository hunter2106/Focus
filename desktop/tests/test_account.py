"""
Tests for signing in on the PC.

Two things here are worth more than the parsing. One is that the desktop
and the phone must agree about which project they are signing in to, in
two languages, with no shared file between them. The other is the
fragment: the tokens arrive in the part of a URL a browser never sends to
a server, so a loopback listener on its own would sit there forever
waiting for something that is never coming.

None of this opens a socket or spawns a browser.
"""

import pathlib
import re
import unittest
from unittest import mock


def repo_root() -> pathlib.Path:
    for candidate in pathlib.Path(__file__).resolve().parents:
        if (candidate / ".git").exists():
            return candidate
    raise AssertionError("no .git above this file")


ROOT = repo_root()

from focus.core import account

KOTLIN = (ROOT / "android" / "app" / "src" / "main" / "java" / "dev" / "rakshit"
          / "focuslock" / "core" / "Account.kt")


class TheAddressItSendsYouTo(unittest.TestCase):

    def test_it_asks_google_and_says_where_to_come_back_to(self):
        url = account.signin_url()
        self.assertTrue(url.startswith(account.ACCOUNT_PROJECT + "/auth/v1/authorize"))
        self.assertIn("provider=google", url)
        # Encoded, not raw. A colon and two slashes in a query value is how
        # you get an address that works in every browser but one.
        self.assertIn("redirect_to=http%3A%2F%2Flocalhost%3A8732%2Fdone", url)

    def test_a_trailing_slash_on_the_project_does_not_double_up(self):
        self.assertNotIn("co//auth", account.signin_url(account.ACCOUNT_PROJECT + "/"))


class WhatComesBack(unittest.TestCase):

    def test_a_session_carries_the_tokens_and_when_they_run_out(self):
        got = account.read_return(
            "access_token=abc&refresh_token=def&expires_in=3600", 1_000,
        )
        self.assertEqual(account.SIGNED_IN, got.what)
        self.assertEqual("abc", got.session.access)
        self.assertEqual("def", got.session.refresh)
        self.assertEqual(1_000 + 3_600_000, got.session.until)

    def test_a_refusal_is_shown_rather_than_swallowed(self):
        got = account.read_return(
            "error=access_denied&error_description=You+said+no", 0,
        )
        self.assertEqual(account.REFUSED, got.what)
        # Spaces come back as spaces. "You+said+no" is the kind of thing
        # nobody notices until a user sends a photograph of it.
        self.assertEqual("You said no", got.why)

    def test_something_else_asking_for_the_page_is_not_a_failed_sign_in(self):
        for other in ("", "#", "state=xyz", "access_token=", "access_token=   "):
            with self.subTest(fragment=other):
                self.assertEqual(account.NOT_OURS, account.read_return(other, 0).what)

    def test_a_leading_hash_is_tolerated(self):
        # Whether it is stripped depends on who hands it over, and both
        # callers should not have to care.
        got = account.read_return("#access_token=abc", 0)
        self.assertEqual(account.SIGNED_IN, got.what)

    def test_a_return_with_no_stated_life_still_gets_a_sensible_one(self):
        for fragment in ("access_token=abc", "access_token=abc&expires_in=nonsense"):
            with self.subTest(fragment=fragment):
                got = account.read_return(fragment, 0)
                self.assertEqual(3_600_000, got.session.until)


class WhenToUseItAndWhenToRenew(unittest.TestCase):

    def test_a_token_about_to_expire_is_not_worth_sending(self):
        now = 1_700_000_000_000
        self.assertFalse(account.usable(account.Session("a", "b", now + 30_000), now))
        self.assertTrue(account.usable(account.Session("a", "b", now + 600_000), now))
        self.assertFalse(account.usable(None, now))
        self.assertFalse(account.usable(account.Session("", "b", now + 600_000), now))

    def test_a_session_with_no_refresh_token_cannot_be_renewed(self):
        self.assertFalse(account.renewable(account.Session("a", "", 0)))
        self.assertFalse(account.renewable(None))
        self.assertTrue(account.renewable(account.Session("a", "b", 0)))


class TheFragmentNeverReachesTheServer(unittest.TestCase):
    """
    The one thing about this flow that is not obvious, and the one that
    would waste an afternoon: a loopback listener cannot see the tokens,
    because a fragment is never sent. The page served at the end of the
    redirect has to read its own address and hand them back.
    """

    def test_the_landing_page_reads_the_fragment_and_hands_it_back(self):
        page = account.LANDING_HTML
        self.assertIn("location.hash", page, "the page does not read the fragment")
        self.assertIn("/handback", page, "the page does not hand anything back")
        self.assertIn("method: 'POST'", page, "a fragment this long does not belong in a query")

    def test_the_landing_page_asks_the_internet_for_nothing(self):
        # It is shown at the moment the internet may be the broken thing,
        # and a sign in page that hangs on a web font is a sign in page
        # that looks like a failed sign in.
        for outside in ("http://", "https://", "//fonts", "<img", "@import"):
            with self.subTest(piece=outside):
                self.assertNotIn(outside, account.LANDING_HTML)

    def test_the_landing_page_says_when_nothing_is_listening(self):
        # The window gives up after a while. Somebody who comes back to a
        # dead tab should be told, not left on "one moment".
        self.assertIn(".catch(", account.LANDING_HTML)
        self.assertIn("not listening", account.LANDING_HTML)


class TheTwoHalvesSignInToTheSameProject(unittest.TestCase):
    """
    Two languages, no shared file, one project. If these drift, the PC and
    the phone sign in to different places and the subscription one of them
    can see is invisible to the other.
    """

    def kotlin(self) -> str:
        return KOTLIN.read_text()

    def test_the_project_is_the_same_on_both(self):
        self.assertIn(f'"{account.ACCOUNT_PROJECT}"', self.kotlin())

    def test_the_publishable_key_is_the_same_on_both(self):
        self.assertIn(f'"{account.ACCOUNT_KEY}"', self.kotlin())

    def test_neither_half_carries_a_secret(self):
        for name, text in (("python", pathlib.Path(account.__file__).read_text()),
                           ("kotlin", self.kotlin())):
            with self.subTest(half=name):
                self.assertTrue(account.ACCOUNT_KEY.startswith("sb_publishable_"))
                self.assertIsNone(re.search(r"service_role|sb_secret_|client_secret", text))

    def test_both_allow_the_same_headroom_on_a_token(self):
        # One of them refusing a token the other would still send is a
        # difference nobody would think to look for.
        found = re.search(r"session\.until - now > ([0-9_]+)L", self.kotlin())
        self.assertIsNotNone(found, "the phone no longer gives a token headroom")
        self.assertEqual(account.HEADROOM_MS, int(found.group(1).replace("_", "")))


if __name__ == "__main__":
    unittest.main()


class TheStoreKeepsItOutOfRootsWay(unittest.TestCase):
    """
    The account describes a person, not this machine, and is read by the
    window running as them. Putting it in /etc/focus would mean running
    the window as root or making credentials world readable.
    """

    def test_it_lives_in_the_users_own_state_directory(self):
        import os
        import tempfile
        from focus import account as plumbing
        with tempfile.TemporaryDirectory() as box:
            was = os.environ.get("XDG_STATE_HOME")
            os.environ["XDG_STATE_HOME"] = box
            try:
                self.assertEqual(
                    pathlib.Path(box) / "focus" / "account.json",
                    plumbing.account_path(),
                )
            finally:
                if was is None:
                    del os.environ["XDG_STATE_HOME"]
                else:
                    os.environ["XDG_STATE_HOME"] = was

    def test_no_path_in_it_points_under_etc(self):
        # Read as code, not as prose: the module's own docstring explains
        # why it is not in /etc/focus, and a plain substring search over
        # the file matches that explanation and fails on the comment that
        # exists to prevent the bug.
        import ast
        from focus import account as plumbing
        tree = ast.parse(pathlib.Path(plumbing.__file__).read_text())
        # The node itself, not its cleaned text: get_docstring dedents,
        # so comparing the strings misses the very ones being excluded.
        docs = set()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)):
                continue
            first = node.body[0] if node.body else None
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                docs.add(id(first.value))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in docs:
                continue
            text = node.value
            with self.subTest(string=text[:40]):
                self.assertNotIn("/etc", text,
                                 "a user's credentials went into root's directory")

    def test_it_is_written_readable_only_by_its_owner(self):
        import stat
        import tempfile
        from focus.account import AccountStore
        with tempfile.TemporaryDirectory() as box:
            store = AccountStore(pathlib.Path(box) / "account.json")
            store.save(account.Session("a", "b", 10), "someone@example.com")
            mode = stat.S_IMODE(store.path.stat().st_mode)
            self.assertEqual(0o600, mode, f"stored {oct(mode)}, which others can read")

    def test_what_went_in_comes_back(self):
        import tempfile
        from focus.account import AccountStore
        with tempfile.TemporaryDirectory() as box:
            store = AccountStore(pathlib.Path(box) / "account.json")
            store.save(account.Session("a", "b", 10), "someone@example.com")
            session, email = store.load()
            self.assertEqual(account.Session("a", "b", 10), session)
            self.assertEqual("someone@example.com", email)

    def test_an_unreadable_or_missing_file_reads_as_signed_out(self):
        import tempfile
        from focus.account import AccountStore
        with tempfile.TemporaryDirectory() as box:
            store = AccountStore(pathlib.Path(box) / "account.json")
            self.assertEqual((None, ""), store.load())
            store.path.write_text("{ not json")
            self.assertEqual((None, ""), store.load())
            store.path.write_text('{"access": "   "}')
            self.assertEqual((None, ""), store.load())

    def test_signing_out_leaves_nothing_behind(self):
        import tempfile
        from focus.account import AccountStore
        with tempfile.TemporaryDirectory() as box:
            store = AccountStore(pathlib.Path(box) / "account.json")
            store.save(account.Session("a", "b", 10))
            store.forget()
            self.assertFalse(store.path.exists())
            store.forget()  # twice is not an error


class SigningInSaysWhatWentWrong(unittest.TestCase):
    """
    Three things can happen that are not a session, and all three are
    worth different words. None of them is an exception.
    """

    def test_a_taken_port_is_said_rather_than_worked_around(self):
        import socket as sockets
        from focus import account as plumbing
        held = sockets.socket(sockets.AF_INET, sockets.SOCK_STREAM)
        held.setsockopt(sockets.SOL_SOCKET, sockets.SO_REUSEADDR, 1)
        try:
            held.bind((account.LOOPBACK_HOST, account.LOOPBACK_PORT))
            held.listen(1)
        except OSError:
            self.skipTest("the port is already busy on this machine")
        opened = []
        try:
            got = plumbing.sign_in(open_browser=opened.append, wait_seconds=1)
        finally:
            held.close()
        self.assertEqual(account.REFUSED, got.what)
        self.assertIn(str(account.LOOPBACK_PORT), got.why)
        self.assertEqual([], opened, "it sent somebody to a browser it could not hear back from")

    def test_giving_up_is_not_a_refusal_with_no_words(self):
        from focus import account as plumbing
        opened = []
        got = plumbing.sign_in(open_browser=opened.append, wait_seconds=0)
        self.assertEqual(account.REFUSED, got.what)
        self.assertTrue(got.why.strip(), "it gave up and said nothing")
        self.assertEqual(1, len(opened), "it never opened a browser")

    def test_the_browser_is_sent_to_the_address_the_core_builds(self):
        from focus import account as plumbing
        opened = []
        plumbing.sign_in(open_browser=opened.append, wait_seconds=0)
        self.assertEqual([account.signin_url()], opened)


class TheLoopbackFlowWorksEndToEnd(unittest.TestCase):
    """
    The one part that cannot be checked by reading: a browser asks for
    the page, the page hands the fragment back, and sign_in returns a
    session. This drives it against the real socket with a stand in for
    the browser, so it proves the wiring rather than the intent.
    """

    def drive(self, fragment: str):
        import threading
        import urllib.error
        import urllib.request
        from focus import account as plumbing
        from focus.core.account import LOOPBACK_PATH, LOOPBACK_PORT

        base = f"http://127.0.0.1:{LOOPBACK_PORT}"
        statuses = []

        def pretend_browser(url_):
            # What a browser does: fetch the landing page, then do what
            # its script does, which is post the fragment back.
            def go():
                try:
                    with urllib.request.urlopen(base + LOOPBACK_PATH, timeout=5) as page:
                        statuses.append(("page", page.status, page.read().decode()))
                    request = urllib.request.Request(
                        base + "/handback", data=fragment.encode(), method="POST",
                    )
                    with urllib.request.urlopen(request, timeout=5) as answer:
                        statuses.append(("handback", answer.status, ""))
                except urllib.error.HTTPError as refused:
                    statuses.append(("handback", refused.code, ""))
                except OSError as broke:
                    statuses.append(("broke", 0, str(broke)))

            threading.Thread(target=go, daemon=True).start()

        got = plumbing.sign_in(open_browser=pretend_browser, wait_seconds=10)
        return got, statuses

    def test_a_real_return_becomes_a_session(self):
        got, statuses = self.drive("access_token=abc&refresh_token=def&expires_in=3600")
        kinds = {kind: status for kind, status, _ in statuses}
        self.assertEqual(200, kinds.get("page"), f"the page was not served: {statuses}")
        self.assertEqual(200, kinds.get("handback"), f"the handback was refused: {statuses}")
        self.assertEqual(account.SIGNED_IN, got.what)
        self.assertEqual("abc", got.session.access)

    def test_the_page_served_is_the_one_that_hands_things_back(self):
        _, statuses = self.drive("access_token=abc")
        page = next(body for kind, _, body in statuses if kind == "page")
        self.assertIn("/handback", page)

    def test_a_refusal_comes_back_as_a_refusal_and_says_so_to_the_page(self):
        got, statuses = self.drive("error=access_denied&error_description=You+said+no")
        kinds = {kind: status for kind, status, _ in statuses}
        # The page shows a different message for each, so the status has
        # to carry the answer rather than always being 200.
        self.assertEqual(400, kinds.get("handback"), f"the page was told it worked: {statuses}")
        self.assertEqual(account.REFUSED, got.what)
        self.assertEqual("You said no", got.why)

    def test_signing_in_twice_in_a_row_works(self):
        """
        The port is fixed, so somebody who signs out and changes their
        mind has to be able to sign in again. This is that, and only
        that.

        It is deliberately not sold as proof that the socket is closed.
        Two earlier attempts at that claim were both wrong: binding a
        bare socket fails on TIME_WAIT even when nothing holds the port,
        and deleting server_close() does not fail this test either,
        because the server object goes out of scope and refcounting
        closes the handle anyway. A test that cannot fail for the bug it
        names is worse than no test, so this one names what it checks.
        """
        first, _ = self.drive("access_token=abc")
        self.assertEqual(account.SIGNED_IN, first.what)
        second, _ = self.drive("access_token=xyz")
        self.assertEqual(
            account.SIGNED_IN, second.what,
            f"the second sign in could not have the port: {second.why}",
        )
        self.assertEqual("xyz", second.session.access, "it answered with the first session")


class BeingOfflineIsNotBeingSignedOut(unittest.TestCase):
    """
    The bug this exists for cost two real sessions before it was found.

    renew() used to return None for everything: a token the project had
    revoked, a 500, and a dead network all looked identical, and the
    caller's only move was to sign you out. With a sign in screen in
    front of the app, a train tunnel would therefore lock somebody out of
    their own timer, task list and hours.

    Three outcomes now, and the two that are not success mean opposite
    things.
    """

    def plumbing(self):
        from focus import account as module
        return module

    def answer(self, reached, status, body):
        """Stand in for _ask, which is the only thing that touches a network."""
        def pretend(method, path, access, sent):
            return reached, status, body
        return pretend

    def renew_with(self, reached, status, body):
        import unittest.mock as mock
        plumbing = self.plumbing()
        with mock.patch.object(plumbing, "_ask", self.answer(reached, status, body)):
            return plumbing.renew("a-refresh-token", 1_000)

    def test_a_refused_token_is_spent(self):
        from focus.core.account import SPENT
        what, session = self.renew_with(True, 400, None)
        self.assertEqual(SPENT, what)
        self.assertIsNone(session)

    def test_nothing_answering_is_unreachable(self):
        from focus.core.account import UNREACHABLE
        what, _ = self.renew_with(False, 0, None)
        self.assertEqual(UNREACHABLE, what)

    def test_the_project_having_a_bad_minute_is_unreachable(self):
        # A 500 is not a verdict on the token, and treating it as one
        # would sign everybody out during an outage.
        from focus.core.account import UNREACHABLE
        for status in (500, 502, 503):
            with self.subTest(status=status):
                self.assertEqual(UNREACHABLE, self.renew_with(True, status, None)[0])

    def test_a_good_answer_renews(self):
        from focus.core.account import RENEWED
        what, session = self.renew_with(
            True, 200, {"access_token": "new", "refresh_token": "next", "expires_in": 60},
        )
        self.assertEqual(RENEWED, what)
        self.assertEqual("new", session.access)
        self.assertEqual("next", session.refresh)

    def test_a_renewal_that_keeps_the_old_refresh_token_keeps_it(self):
        # Some projects rotate and some do not. Dropping the old one when
        # none came back is how an account signs itself out an hour later.
        what, session = self.renew_with(True, 200, {"access_token": "new", "expires_in": 60})
        self.assertEqual("a-refresh-token", session.refresh)

    def test_an_unreachable_project_does_not_sign_you_out(self):
        import tempfile
        import unittest.mock as mock
        from focus.account import AccountStore
        from focus.core.account import Session, UNREACHABLE

        plumbing = self.plumbing()
        with tempfile.TemporaryDirectory() as box:
            store = AccountStore(pathlib.Path(box) / "account.json")
            # Already expired, so it must try to renew.
            store.save(Session("stale", "refresh", 0), "someone@example.com")
            with mock.patch.object(plumbing, "_ask", self.answer(False, 0, None)):
                session, email = plumbing.fresh(store, 10_000_000)
            self.assertIsNotNone(session, "a dropped network signed the user out")
            self.assertEqual("someone@example.com", email)
            self.assertTrue(store.path.exists(), "it deleted the account it could not check")

    def test_a_spent_token_does_sign_you_out(self):
        import tempfile
        import unittest.mock as mock
        from focus.account import AccountStore
        from focus.core.account import Session

        plumbing = self.plumbing()
        with tempfile.TemporaryDirectory() as box:
            store = AccountStore(pathlib.Path(box) / "account.json")
            store.save(Session("stale", "refresh", 0), "someone@example.com")
            with mock.patch.object(plumbing, "_ask", self.answer(True, 400, None)):
                session, _ = plumbing.fresh(store, 10_000_000)
            self.assertIsNone(session)
            self.assertFalse(store.path.exists(), "it kept an account the project refused")


class RenewingHappensBeforeItIsTooLate(unittest.TestCase):
    """
    The window a renewal gets.

    A refresh token can be spent once, so a renewal that fails has to
    leave room for another. Renewing only after the token has expired
    makes the first attempt the last one, and that is how both of the
    real sessions were lost: nothing tried until the hour was already up.
    """

    def test_a_fresh_session_is_left_alone(self):
        now = 1_700_000_000_000
        session = account.Session("a", "b", now + 3_600_000)
        self.assertFalse(account.worth_renewing(session, now))
        self.assertTrue(account.usable(session, now))

    def test_a_session_near_the_end_is_renewed_while_it_still_works(self):
        now = 1_700_000_000_000
        session = account.Session("a", "b", now + 300_000)   # five minutes left
        self.assertTrue(account.worth_renewing(session, now),
                        "it waits until the token is dead before trying")
        self.assertTrue(account.usable(session, now),
                        "this test no longer covers renewing a working token")

    def test_renewing_starts_well_before_expiry(self):
        # Minutes, not seconds. One attempt on a bad network should not
        # use up the whole window.
        self.assertGreaterEqual(account.RENEW_BEFORE_MS, 300_000)
        self.assertGreater(account.RENEW_BEFORE_MS, account.HEADROOM_MS)

    def test_nothing_to_renew_is_not_worth_renewing(self):
        now = 1_700_000_000_000
        self.assertFalse(account.worth_renewing(None, now))
        self.assertFalse(account.worth_renewing(account.Session("", "b", now), now))

    def test_a_working_session_is_renewed_rather_than_used_until_it_dies(self):
        import tempfile
        import unittest.mock as mock
        from focus.account import AccountStore
        from focus.core.account import Session

        from focus import account as plumbing
        with tempfile.TemporaryDirectory() as box:
            store = AccountStore(pathlib.Path(box) / "account.json")
            now = 1_700_000_000_000
            # Still usable, but inside the renewal window.
            store.save(Session("old", "refresh", now + 120_000), "someone@example.com")
            asked = []

            def pretend(method, path, access, body):
                asked.append(path)
                return True, 200, {"access_token": "new", "refresh_token": "next",
                                   "expires_in": 3600}

            with mock.patch.object(plumbing, "_ask", pretend):
                session, _ = plumbing.fresh(store, now)
            self.assertTrue(
                any("grant_type=refresh_token" in path for path in asked),
                "a session two minutes from death was not renewed",
            )
            self.assertEqual("new", session.access)
            self.assertEqual("next", store.load()[0].refresh, "the new token was not stored")

    def test_both_halves_renew_at_the_same_point(self):
        # One of them renewing earlier than the other is a difference
        # nobody would think to look for until a session is lost.
        found = re.search(r"RENEW_BEFORE_MS = ([0-9_]+)L", KOTLIN.read_text())
        self.assertIsNotNone(found, "the phone no longer renews early")
        self.assertEqual(account.RENEW_BEFORE_MS, int(found.group(1).replace("_", "")))


class ThePlanLookupAsksForEveryTerm(unittest.TestCase):
    """
    A lookup that takes the first row started quietly hiding the second
    term the moment one existed, and nothing would have said so.
    """

    def test_the_query_has_no_limit_on_it(self):
        import inspect
        from focus import account
        query = inspect.getsource(account.plans)
        self.assertIn("order=sort.asc", query)
        self.assertNotIn("limit=", query,
                         "the plans query caps its rows, so a term can go missing")

    def test_it_returns_every_row_the_project_sent(self):
        from focus import account
        sent = [
            {"code": "relay-monthly", "minor_units": 9900,
             "currency": "INR", "period": "month"},
            {"code": "relay-yearly", "minor_units": 99900,
             "currency": "INR", "period": "year"},
        ]
        with mock.patch.object(account, "_ask", return_value=(True, 200, sent)):
            got = account.plans()
        self.assertEqual(["relay-monthly", "relay-yearly"], [one.code for one in got])
        self.assertEqual([9900, 99900], [one.minor_units for one in got])

    def test_an_unreachable_project_is_no_plans_rather_than_a_crash(self):
        from focus import account
        for answer in ((False, 0, None), (True, 500, None), (True, 200, [])):
            with self.subTest(answer=answer):
                with mock.patch.object(account, "_ask", return_value=answer):
                    self.assertEqual([], account.plans())


class StartingACheckoutNamesThePlanAndNothingElse(unittest.TestCase):
    """
    A caller who could name the owner could buy a subscription for
    somebody else, or attach their own payment to another account. This
    machine is a caller like any other, so it sends the plan and lets
    the relay work the rest out from the token.
    """

    def sent(self):
        """The body the function would post."""
        from focus import account
        seen = {}

        def spy(method, path, access, body):
            seen.update({"method": method, "path": path, "access": access, "body": body})
            return True, 200, {"url": "https://rzp.io/i/abc"}

        with mock.patch.object(account, "_ask", spy):
            account.start_checkout("a-token", "relay-yearly")
        return seen

    def test_it_posts_the_plan_to_the_relay(self):
        seen = self.sent()
        self.assertEqual("POST", seen["method"])
        self.assertIn("/functions/v1/billing/checkout", seen["path"])
        self.assertEqual({"plan": "relay-yearly"}, seen["body"],
                         "the body carries more than the plan")

    def test_the_token_goes_in_but_the_account_id_does_not(self):
        seen = self.sent()
        self.assertEqual("a-token", seen["access"])
        for named in ("owner", "user", "account", "email"):
            with self.subTest(field=named):
                self.assertNotIn(named, seen["body"])

    def test_a_link_comes_back_with_no_trouble_beside_it(self):
        from focus import account
        with mock.patch.object(account, "_ask",
                               return_value=(True, 200, {"url": "https://rzp.io/i/abc"})):
            url, trouble = account.start_checkout("t", "relay-monthly")
        self.assertEqual("https://rzp.io/i/abc", url)
        self.assertEqual("", trouble)

    def test_the_relays_own_sentence_is_passed_on(self):
        from focus import account
        with mock.patch.object(
            account, "_ask",
            return_value=(True, 503, {"error": "no payment processor is wired up yet"}),
        ):
            url, trouble = account.start_checkout("t", "relay-monthly")
        self.assertEqual("", url)
        self.assertEqual("no payment processor is wired up yet", trouble)

    def test_a_success_with_no_link_is_a_trouble_not_an_empty_browser(self):
        from focus import account
        with mock.patch.object(account, "_ask", return_value=(True, 200, {})):
            url, trouble = account.start_checkout("t", "relay-monthly")
        self.assertEqual("", url)
        self.assertTrue(trouble.strip())

    def test_an_unreachable_relay_says_nothing_was_charged(self):
        from focus import account
        with mock.patch.object(account, "_ask", return_value=(False, 0, None)):
            url, trouble = account.start_checkout("t", "relay-monthly")
        self.assertEqual("", url)
        self.assertIn("Nothing has been charged", trouble)
