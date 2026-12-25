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

    def test_only_enabled_full_a5_timer_gets_the_dispatch_capability(self):
        for name, env, opts, check, timed, allowed in [
                ("a5", self.env, Selection(), False, True, True),
                ("a5", self.env, Selection(), False, False, False),
                ("a5", self.env, Selection(), True, True, False),
                ("a5", self.env, Selection(shared=True), False, True, False),
                ("a5", self.env, Selection(cases=("TC-02",)), False, True, False),
                ("a5", dict(self.env, UCM_DAILY_DRILL="1"), Selection(), False, True, False),
                ("a5", {wheel.CHANNEL: "nightly"}, Selection(), False, True, False),
                ("a2", self.env, Selection(), False, True, False)]:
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
                self.assertEqual(self.select(), {"verified": True})
                post.assert_called_once_with(self.folder, "secret-for-tests", DAY, self.receipt)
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
            bridge.configure(self.folder, "secret-for-tests")
        self.assertFalse((self.folder / bridge.NAME).exists())

    def test_configure_only_gets_and_runtime_posts_once_to_fixed_target(self):
        stub = (f"REPO={REPO!r}\nAPI={API!r}\n" + """
class CheckError(Exception): pass
def dispatch(api, *, run):
    api("/branches/develop")
    if not run:
        return {"status": "ready"}
    try:
        api("/actions/workflows/kvclient-wheel.yml/dispatches",
            {"ref":"develop","inputs":{"target":"nightly","chip":"A5","daily_date":"20261225"}})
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
            bridge.configure(self.folder, "secret-for-tests")
            self.assertEqual([c.args[0].get_method() for c in send.call_args_list], ["GET"])
            self.assertEqual(bridge.request(self.folder, "secret-for-tests", DAY, self.receipt), "dispatched")
            info = json.loads(self.receipt.read_bytes())
            self.assertEqual(info["run_id"], 12)
            self.assertEqual(info["requested_day"], DAY)
            self.assertEqual(bridge.request(self.folder, "secret-for-tests", DAY, self.receipt), "unconfirmed")
            self.assertEqual(bridge.request(self.folder, "secret-for-tests", DAY, self.receipt), "unconfirmed")
            with self.assertRaisesRegex(ValueError, "date"):
                bridge.request(self.folder, "secret-for-tests", DAY, self.receipt)
            fetch.assert_called_once()
            self.assertIn(bridge.REVISION, fetch.call_args.args[0])
            self.assertEqual([c.args[0].get_method() for c in send.call_args_list],
                             ["GET", "GET", "POST", "GET", "POST", "GET", "POST", "GET"])
            post = send.call_args_list[2].args[0]
            self.assertEqual(post.full_url, API + "/actions/workflows/kvclient-wheel.yml/dispatches")
            self.assertNotIn("Authorization", post.headers)
            self.assertEqual(json.loads(post.data)["inputs"]["daily_date"], DAY)
            self.assertNotIn("secret-for-tests", output.getvalue() + self.receipt.read_text())
