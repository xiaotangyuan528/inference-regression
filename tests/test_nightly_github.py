"""Workstation and site logins use separate credentials, never forwarded to artifact hosts."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/daily"))
sys.path.insert(0, str(ROOT / "tasks/daily"))
import nightly_github as reader

REPO = "example/package-fork"
BASE = "https://api.github.com/repos/" + REPO


class SiteLogin(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "read.token"
        self.path.write_text("site-only-secret\n")
        self.path.chmod(0o600)
        self.env = {reader.USER: "operator", reader.TOKEN_FILE: str(self.path)}

    def test_site_never_uses_git_or_sends_the_token_to_artifacts(self):
        with patch.object(reader, "_credential") as git, patch.object(reader, "build_opener") as builder, \
                redirect_stdout(io.StringIO()) as out:
            account = io.BytesIO(b'{"login":"Operator"}')
            account.headers = {"X-RateLimit-Limit": "5000", "X-RateLimit-Remaining": "4989"}
            send = builder.return_value.open
            send.side_effect = [account, io.BytesIO(b"[]")]
            get = reader.service_reader(self.env, REPO)
            self.assertEqual(get(BASE + "/releases?per_page=100&page=1", limit=100), b"[]")
            for bad in ("https://github.com/" + REPO + "/releases/download/x/y",
                        BASE + "/actions/runs/1/attempts/1", BASE + "/git/ref/tags/../x",
                        "https://api.github.com/repos/other/fork/actions/runs/1"):
                with self.assertRaises(ValueError):
                    get(bad, limit=100)
            self.assertEqual(send.call_count, 2)
            for call in send.call_args_list:
                req = call.args[0]
                self.assertEqual(req.get_method(), "GET")
                self.assertNotIn("Authorization", req.headers)
                self.assertEqual(req.unredirected_hdrs["Authorization"], "Bearer site-only-secret")
            git.assert_not_called()
            self.assertIn("NIGHTLY_API=authenticated LIMIT=5000 REMAINING=4989", out.getvalue())
            self.assertNotIn("site-only-secret", out.getvalue())

    def test_bad_token_or_login_never_falls_back(self):
        with patch.object(reader, "build_opener") as builder, patch.object(reader, "_credential") as git:
            send = builder.return_value.open
            send.side_effect = [io.BytesIO(b'{"login":"wrong"}'),
                                HTTPError("https://api.github.com/user", 401, "site-only-secret", {}, None),
                                HTTPError(BASE, 403, "site-only-secret", {}, None)]
            for reason in ("不一致", "失效", "只读权限"):
                with self.assertRaisesRegex(ValueError, reason) as error:
                    reader.service_reader(self.env, REPO)
                self.assertNotIn("site-only-secret", str(error.exception))
            git.assert_not_called()
            self.assertEqual(send.call_count, 3)

    def test_no_implicit_build_or_user_credentials(self):
        with patch.object(reader, "build_opener") as builder:
            self.assertIsNone(reader.service_reader({"GH_TOKEN": "unused", "GITHUB_TOKEN": "unused"}, REPO))
            for invalid in ({reader.USER: "operator"}, {reader.TOKEN_FILE: str(self.path)},
                            {**self.env, "UCM_BUILD_TOKEN_FILE": str(self.path)},
                            {**self.env, "UCM_RC_TOKEN_FILE": str(self.path)},
                            {**self.env, reader.TOKEN_FILE: "relative.token"},
                            {**self.env, reader.TOKEN_FILE: str(self.path) + ".missing"}):
                with self.assertRaises(ValueError):
                    reader.service_reader(invalid, REPO)
            for text in ("", "a\nb", "x" * 4097, "secret key"):
                self.path.write_text(text)
                with self.assertRaises(ValueError):
                    reader.service_reader(self.env, REPO)
            builder.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "Linux token files")
    def test_only_private_regular_token_files_are_read(self):
        with patch.object(reader, "build_opener") as builder:
            self.path.chmod(0o644)
            with self.assertRaises(ValueError):
                reader.service_reader(self.env, REPO)
            self.path.chmod(0o600)
            link = self.path.with_name("link")
            link.symlink_to(self.path)
            with self.assertRaises(ValueError):
                reader.service_reader({**self.env, reader.TOKEN_FILE: str(link)}, REPO)
            os.link(self.path, self.path.with_name("hardlink"))
            with self.assertRaises(ValueError):
                reader.service_reader(self.env, REPO)
            builder.assert_not_called()


class OperatorLogin(unittest.TestCase):
    def test_only_selected_github_endpoints_are_allowed(self):
        listing = ("/actions/workflows/kvclient-wheel.yml/runs?branch=develop&created="
                   "2026-12-28T16%3A00%3A00Z..2026-12-29T15%3A59%3A59Z&per_page=100&page=1")
        replies = [io.BytesIO(b'{"login":"Operator"}')] + [io.BytesIO(b'{}') for _ in range(6)]
        with patch.object(reader, "_credential", return_value="test-secret"), \
                patch.object(reader, "build_opener") as builder:
            builder.return_value.open.side_effect = replies
            get = reader.metadata_reader("operator", REPO)
            for path in ("/releases?per_page=100&page=2", "/git/ref/tags/kvclient-nightly/develop-20261223-2",
                         "/actions/runs/123", listing, "/actions/runs/123/artifacts?per_page=100&page=2",
                         "/actions/runs/123/attempts/2/jobs?per_page=100&page=1"):
                self.assertEqual(get(BASE + path, limit=30), b"{}")
            for url in ("https://github.com/" + REPO + "/releases/download/v1/file",
                        "https://api.github.com.evil.invalid/repos/" + REPO + "/actions/runs/1",
                        "https://api.github.com/repos/other/name/actions/runs/1",
                        BASE + listing + "&redirect=bad", BASE + listing.replace("develop", "main"),
                        BASE + "/actions/runs/123/artifacts/1/zip", BASE + "/actions/workflows/foo.yml/runs",
                        BASE + "/actions/runs/123/attempts/2/jobs?per_page=100&page=0",
                        BASE + "/actions/runs/1/rerun", BASE + "/releases/123/assets",
                        BASE + "/git/ref/tags/../../other", BASE + "/actions/runs/1?redirect=bad"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    get(url, limit=10)
            self.assertIsNone(builder.call_args.args[0].redirect_request(None, None, 302, "", {}, ""))
            requests = [c.args[0] for c in builder.return_value.open.call_args_list]
            self.assertEqual(requests[0].full_url, "https://api.github.com/user")
            self.assertEqual(len(requests), 7)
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
