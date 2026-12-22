"""Public version discovery stays anonymous under rate limiting."""
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/daily"))
import candidates
import public_downloads
import public_refs
import releases


def packet(data):
    return ("%04x" % (len(data) + 4)).encode() + data


def limit():
    return HTTPError("https://api.github.com/", 403, "", {"X-RateLimit-Remaining": "0"}, None)


HEAD = packet(b"c"*40 + b" HEAD\0multi_ack thin-pack\n")
BRANCH = packet(b"a"*40 + b" refs/heads/develop\n")
TAG = packet(b"b"*40 + b" refs/tags/kvclient-ascend-0.1.0rc15\n")
LIST = public_refs.SERVICE + HEAD + BRANCH + TAG + b"0000"


class PublicRefs(unittest.TestCase):
    def test_quota_can_use_same_anonymous_transport_and_same_repo(self):
        get = Mock(side_effect=[limit(), LIST, limit(), LIST])
        with patch.object(candidates, "git", side_effect=AssertionError("No Git client")):
            self.assertEqual(candidates.develop(get=get), "a"*40)
            self.assertEqual(releases.versions("wheel", get=get), ["0.1.0rc15"])
        for i, owner in ((1, "ModelEngine-Group"), (3, candidates.SOURCES["owner"])):
            self.assertEqual(get.call_args_list[i].args[0],
                             f"https://github.com/{owner}/unified-cache-management.git/info/refs?service=git-upload-pack")
        self.assertTrue(all(call.kwargs == dict(limit=public_refs.LIMIT) for call in get.call_args_list))

    def test_fail_closed_on_unrelated_http_error_and_incomplete_advertisement(self):
        for code in (403, 404, 503):
            get = Mock(side_effect=HTTPError("u", code, "", {}, None))
            with self.assertRaises(HTTPError):
                candidates.develop(get=get)
            self.assertEqual(get.call_count, 1)
        for raw in (LIST[:-1], LIST+b"0000", LIST[:-4]+BRANCH+b"0000", b"not git", LIST.replace(BRANCH, b""),
                    LIST.replace(HEAD, b"00X0"), LIST.replace(TAG, b"0002")):
            with self.assertRaises(ValueError):
                candidates.develop(get=Mock(side_effect=[limit(), raw]))

    def test_site_exception_only_allows_exact_public_ref_query(self):
        url = "https://github.com/owner/repo.git/info/refs?service=git-upload-pack"
        with patch("download.fetch", return_value=LIST):
            self.assertEqual(public_downloads.public_get(url), LIST)
            for bad in (url + "&extra=1", url.replace("github.com", "api.github.com"),
                        url.replace("owner", ".."), url.replace("refs", "ref"), url.replace("https:", "http:")):
                with self.assertRaises(ValueError):
                    public_downloads.public_get(bad)
