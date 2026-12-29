"""No credentials, devices, network requests or calls to GitHub Actions."""
from contextlib import redirect_stdout
import hashlib
from http.client import IncompleteRead
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
import nightly
import nightly_dispatch as bridge
import nightly_github as github
import nightly_wheel as wheel
from run_options import Selection

START = 1798138800  # 03:00 Beijing
DAY = "20261225"
REPO = wheel.contract.repository()
API = "https://api.github.com/repos/" + REPO
ENV = {wheel.CHANNEL: "nightly", github.DISPATCH: "1", github.USER: "operator"}


class Dispatch(unittest.TestCase):
    def setUp(self):
        bridge.remote_source.cache_clear()
        self.addCleanup(bridge.remote_source.cache_clear)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        path = self.folder / "github-nightly-dispatch.token"
        path.write_text("secret-for-tests")
        path.chmod(0o600)
        self.env = {**ENV, github.TOKEN_FILE: str(path)}
        self.receipt = self.folder / "nightly-dispatch.json"

    def select(self, **kwargs):
        return wheel.select(START, "a5", wait=18000, interval=600, env=self.env,
                            dispatch_receipt=self.receipt, **kwargs)

    def test_only_enabled_full_timer_gets_the_dispatch_capability(self):
        for name, env, opts, check, timed, allowed in [
                ("a5", self.env, Selection(), False, True, True),
                ("a5", self.env, Selection(), False, False, False),
                ("a5", self.env, Selection(), True, True, False),
                ("a5", self.env, Selection(shared=True), False, True, False),
                ("a5", self.env, Selection(cases=("TC-02",)), False, True, False),
                ("a5", dict(self.env, UCM_DAILY_DRILL="1"), Selection(), False, True, False),
                ("a5", {wheel.CHANNEL: "nightly"}, Selection(), False, True, False),
                ("a2", self.env, Selection(), False, True, True),
                ("a2", self.env, Selection(), False, False, False),
                ("a2", self.env, Selection(), True, True, False),
                ("a2", self.env, Selection(cases=("TC-02",)), False, True, False),
                ("a2", self.env, Selection(shared=True), False, True, False),
                ("a2", dict(self.env, UCM_DAILY_DRILL="1"), Selection(), False, True, False),
                ("a2", {wheel.CHANNEL: "nightly"}, Selection(), False, True, False)]:
            with self.subTest(name=name, opts=opts, check=check, timed=timed), patch.object(wheel, "select") as call:
                nightly.candidate_inputs.select(opts, {"wheel"}, env, self.folder, {"environment": name},
                                                check, {}, started=START, timed=timed)
                self.assertEqual(call.call_args.kwargs.get("dispatch_receipt"), self.receipt if allowed else None)
        self.assertNotIn(github.DISPATCH, nightly.batch_cases.child_environment(self.env))

    def test_no_token_no_fallback(self):
        self.env = {wheel.CHANNEL: "nightly", github.DISPATCH: "1"}
        with patch.object(wheel, "resolve") as read, self.assertRaisesRegex(ValueError, "令牌"):
            self.select()
        read.assert_not_called()

    def test_never_dispatch_when_published_invalid_or_checking_build(self):
        for steps, error in [([{}], False), ([ValueError("invalid")], True),
                             ([wheel.NotReady(), wheel.MissingNightly(), {}], False),
                             ([HTTPError(API, 403, "forbidden", {}, None)], True)]:
            with patch.object(github, "metadata_reader"), patch.object(wheel, "resolve", side_effect=steps), \
                    patch.object(wheel.time, "sleep"), patch.object(bridge, "request") as request:
                if error:
                    with self.assertRaises((ValueError, HTTPError)):
                        self.select()
                else:
                    self.assertEqual(self.select(), {})
                request.assert_not_called()

    def test_dedup_wait_and_recheck_known_day_after_quota(self):
        for status in ("dispatched", "in_progress", "already_published", "unconfirmed"):
            quota = HTTPError(API, 429, "limited", {"Retry-After": "701"}, None)
            steps = [quota, wheel.MissingNightly(), wheel.MissingNightly(), {"verified": True}]
            with patch.object(github, "metadata_reader"), patch.object(wheel, "resolve", side_effect=steps) as get, \
                    patch.object(wheel.time, "sleep") as sleep, patch.object(bridge, "request", return_value=status) as post:
                deadline = wheel.time.monotonic() + 18000
                self.assertEqual(self.select(deadline=deadline), {"verified": True})
                post.assert_called_once_with(self.folder, "secret-for-tests", DAY, self.receipt,
                                             chip="A5", deadline=deadline, cancel=None)
                self.assertEqual([c.args[0] for c in sleep.call_args_list],
                                 [701, 600] if status == "already_published" else [701, 600, 600])
                self.assertEqual([c.args for c in get.call_args_list], [(DAY, "a5")] * 4)

    def test_no_fast_retry_for_rate_limits(self):
        error = HTTPError(API, 429, "limit", {}, None)
        with patch.object(wheel.download, "urlopen", side_effect=error) as get, \
                patch.object(wheel.time, "sleep") as sleep, self.assertRaises(HTTPError):
            wheel.download.fetch(API)
        get.assert_called_once()
        sleep.assert_not_called()
        self.assertGreaterEqual(github.retry_seconds(error), 60)

    def test_log_only_quota_counters_on_rejection(self):
        headers = {"X-RateLimit-Limit": "5000", "X-RateLimit-Used": "5000",
                   "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1798164600",
                   "Other": "not-public"}
        with redirect_stdout(io.StringIO()) as log:
            github.log_quota(HTTPError(API + "?key=hidden", 403, "private", headers, None))
            github.log_quota(HTTPError("https://other.invalid/", 429, "hidden", headers, None))
        self.assertEqual(log.getvalue().strip(), "NIGHTLY_API_HTTP=403 LIMIT=5000 USED=5000 REMAINING=0 RESET=1798164600")

    def test_producer_source_is_checked_before_use(self):
        with self.assertRaisesRegex(ValueError, "摘要"):
            bridge.producer(b"raise AssertionError('untrusted code ran')")
        with patch.object(bridge.download, "fetch", return_value=b"unexpected"), \
                self.assertRaisesRegex(ValueError, "摘要"):
            bridge.configure(self.folder, "secret-for-tests", chip="A5")
        self.assertFalse((self.folder / bridge.NAME).exists())

    def test_dispatch_guards_before_any_write_and_does_not_replay_on_restart(self):
        from threading import Event
        from types import SimpleNamespace
        stopped = Event()
        stopped.set()
        route = "/actions/workflows/kvclient-wheel.yml/dispatches"
        inputs = {"target": "nightly", "chip": "A2", "daily_date": DAY}

        def reject(api, *, run, chip, day):
            api("/branches/develop")
            api(path, {"ref": "develop", "inputs": chosen})
            self.fail("unexpected POST")

        module = SimpleNamespace(API=API, dispatch=reject, CheckError=RuntimeError)
        for path, chosen, budget, cancel in [
                (route, dict(inputs, chip="A5"), 10, None), (route, dict(inputs, daily_date=""), 10, None),
                (route, dict(inputs, target="other"), 10, None), (route+"?other", inputs, 10, None),
                (route, inputs, 0, None), (route, inputs, 10, stopped)]:
            reply = io.BytesIO(b"{}")
            reply.headers = {"Date": "Thu, 24 Dec 2026 19:00:01 GMT"}
            with self.subTest(chosen=chosen, path=path, budget=budget), patch.object(bridge, "build_opener") as op, \
                    patch.object(bridge, "load", return_value=module), patch.object(bridge.time, "monotonic", return_value=0):
                op.return_value.open.return_value = reply
                with self.assertRaises(ValueError):
                    bridge.request(self.folder, "test", DAY, self.receipt, chip="A2", deadline=budget, cancel=cancel)
                self.assertEqual(op.return_value.open.call_count, 1)
                self.assertEqual(op.return_value.open.call_args.args[0].get_method(), "GET")
                self.assertFalse(self.receipt.exists())

        self.receipt.write_text('{"status":"unconfirmed"}')
        with patch.object(bridge, "invoke") as invoke:
            self.assertEqual(bridge.request(self.folder, "test", DAY, self.receipt, chip="A2", deadline=10),
                             "unconfirmed")
            invoke.assert_not_called()

    def test_corrupt_cached_script_never_falls_back_or_executes(self):
        (self.folder / bridge.NAME).write_bytes(b"raise AssertionError('unverified')")
        with patch.object(bridge, "remote_source") as remote, self.assertRaisesRegex(ValueError, "摘要"):
            bridge.inventory(None, chip="A2", day=DAY, directory=self.folder)
        remote.assert_not_called()

    def test_configure_only_gets_and_runtime_posts_once_to_fixed_target(self):
        stub = (f"REPO={REPO!r}\nAPI={API!r}\n" + """
class CheckError(Exception): pass
def dispatch(api, *, run, chip, day):
    api("/branches/develop")
    assert now().year == 2026
    if run:
        assert day == "20261225"
    if not run:
        return {"status": "ready"}
    try:
        api("/actions/workflows/kvclient-wheel.yml/dispatches",
            {"ref":"develop","inputs":{"target":"nightly","chip":chip,"daily_date":day}})
    except OSError:
        raise CheckError("lost")
    return {"status":"dispatched","run_id":12}
""").encode()

        def response(date="Thu, 24 Dec 2026 19:00:01 GMT"):
            data = io.BytesIO(b"{}")
            data.headers = {"Date": date}
            return data

        with patch.object(bridge, "DIGEST", hashlib.sha256(stub).hexdigest()), \
                patch.object(bridge.download, "fetch", return_value=stub) as fetch, \
                patch.object(bridge, "build_opener") as build, redirect_stdout(io.StringIO()) as output:
            send = build.return_value.open
            send.side_effect = [response(), response(), response(), response(), TimeoutError(),
                                response(), IncompleteRead(b"partial"),
                                response("Fri, 25 Dec 2026 19:00:00 GMT")]
            def request(path, chip="A2"):
                return bridge.request(self.folder, "secret-for-tests", DAY, path, chip=chip, deadline=float("inf"))

            bridge.configure(self.folder, "secret-for-tests", chip="A2")
            self.assertEqual([c.args[0].get_method() for c in send.call_args_list], ["GET"])
            self.assertEqual(request(self.receipt), "dispatched")
            info = json.loads(self.receipt.read_bytes())
            self.assertEqual(info["run_id"], 12)
            self.assertEqual(info["requested_day"], DAY)
            self.assertEqual(info["chip"], "A2")
            lost = self.folder / "lost.json"
            self.assertEqual(request(lost, "A5"), "unconfirmed")
            self.assertEqual(request(lost, "A5"), "unconfirmed")
            self.assertEqual(request(self.folder / "incomplete.json"), "unconfirmed")
            with self.assertRaisesRegex(ValueError, "date"):
                request(self.folder / "midnight.json")
            self.assertFalse((self.folder / "midnight.json").exists())
            fetch.assert_called_once()
            self.assertIn(bridge.REVISION, fetch.call_args.args[0])
            self.assertEqual([c.args[0].get_method() for c in send.call_args_list],
                             ["GET", "GET", "POST", "GET", "POST", "GET", "POST", "GET"])
            post = send.call_args_list[2].args[0]
            self.assertEqual(post.full_url, API + "/actions/workflows/kvclient-wheel.yml/dispatches")
            self.assertNotIn("Authorization", post.headers)
            self.assertEqual(json.loads(post.data)["inputs"], dict(daily_date=DAY, chip="A2", target="nightly"))
            self.assertEqual(json.loads(send.call_args_list[4].args[0].data)["inputs"]["chip"], "A5")
            self.assertNotIn("secret-for-tests", output.getvalue() + self.receipt.read_text())
