"""The one-off operator login must never become a service or an asset credential."""
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
sys.path.insert(0, str(ROOT / "tasks/daily"))
import nightly_github as reader

REPO = "example/package-fork"
BASE = "https://api.github.com/repos/" + REPO


class OperatorLogin(unittest.TestCase):
    def test_only_selected_github_endpoints_are_allowed(self):
        replies = [io.BytesIO(b'{"login":"Operator"}')] + [io.BytesIO(b'{}') for _ in range(3)]
        with patch.object(reader, "_credential", return_value="test-secret"), \
                patch.object(reader, "build_opener") as builder:
            builder.return_value.open.side_effect = replies
            get = reader.metadata_reader("operator", REPO)
            for path in ("/releases?per_page=100&page=2", "/git/ref/tags/kvclient-nightly/develop-20261223-2",
                         "/actions/runs/123"):
                self.assertEqual(get(BASE + path, limit=30), b"{}")
            for url in ("https://github.com/" + REPO + "/releases/download/v1/file",
                        "https://api.github.com.evil.invalid/repos/" + REPO + "/actions/runs/1",
                        "https://api.github.com/repos/other/name/actions/runs/1",
                        BASE + "/actions/runs/1/rerun", BASE + "/releases/123/assets",
                        BASE + "/git/ref/tags/../../other", BASE + "/actions/runs/1?redirect=bad"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    get(url, limit=10)
            self.assertIsNone(builder.call_args.args[0].redirect_request(None, None, 302, "", {}, ""))
            requests = [c.args[0] for c in builder.return_value.open.call_args_list]
            self.assertEqual(requests[0].full_url, "https://api.github.com/user")
            self.assertEqual(len(requests), 4)
            for req in requests:
                self.assertEqual(req.get_method(), "GET")
                self.assertNotIn("Authorization", req.headers)
                self.assertEqual(req.unredirected_hdrs["Authorization"], "Bearer test-secret")

    def test_wrong_or_expired_login_stops_before_listing(self):
        with patch.object(reader, "_credential", return_value="test-secret"), \
                patch.object(reader, "build_opener") as builder:
            send = builder.return_value.open
            send.side_effect = [io.BytesIO(b'{"login":"different"}'),
                                HTTPError("https://api.github.com/user", 401, "test-secret", {}, None)]
            for expected in ("不一致", "失效"):
                with self.assertRaisesRegex(ValueError, expected) as failed:
                    reader.metadata_reader("operator", REPO)
                self.assertNotIn("test-secret", str(failed.exception))
            self.assertEqual(send.call_count, 2)

    def test_git_is_noninteractive_and_uses_no_service_tokens(self):
        with patch.dict(os.environ, {"GIT_TRACE": "1", "UCM_DSH_API_KEY": "key", "GH_TOKEN": "token"},
                        clear=True), patch.object(subprocess, "run") as run:
            for login, repo in [("bad\nhost=other", REPO), ("ok", "x/y\nusername=bad")]:
                with self.assertRaises(ValueError):
                    reader._credential(login, repo)
            run.assert_not_called()
            run.return_value.stdout = b"username=operator\npassword=test-secret\n"
            self.assertEqual(reader._credential("operator", REPO), "test-secret")
            opts = run.call_args.kwargs
            self.assertIn(b"host=github.com\npath=example/package-fork.git\nusername=operator\n", opts["input"])
            self.assertEqual(opts["env"], {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"})
            self.assertNotIn("test-secret", str(run.call_args))
            run.return_value.stdout = b""
            with self.assertRaises(ValueError):
                reader._credential("operator", REPO)
            run.side_effect = subprocess.TimeoutExpired("git", 20)
            with self.assertRaises(ValueError):
                reader._credential("operator", REPO)
