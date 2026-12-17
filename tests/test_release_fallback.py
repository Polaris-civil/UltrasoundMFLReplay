"""Offline tests for the public GitHub release lookup and its fallback."""
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from version_update import UPDATE_ASSET_NAME, UpdateError, check_latest_release


REPO = "example/app"
BASE = f"https://github.com/{REPO}/releases"
TAG = "v2026.12.16.2"
LATEST = f"{BASE}/tag/{TAG}"
ASSETS = f"{BASE}/expanded_assets/{TAG}"
PATH = f"/{REPO}/releases/download/{TAG}/{UPDATE_ASSET_NAME}"
HASH = "a" * 64
ROW = f'<li><a href="{PATH}">ZIP</a>\n<span>sha256:{HASH}</span></li>'


def page(url, data=""):
    response = io.BytesIO(data.encode())
    response.geturl = lambda: url
    return response


def limited(code=403):
    return HTTPError("https://api.github.com", code, "rate limited", {}, io.BytesIO())


class ReleaseLookupTests(unittest.TestCase):
    def test_normal_api_and_not_found(self):
        with patch("urllib.request.urlopen", return_value=page("", json.dumps({"tag_name": TAG}))) as fetch:
            self.assertFalse(check_latest_release(REPO, TAG)["update_available"])
            self.assertEqual(fetch.call_count, 1)
        with patch("urllib.request.urlopen", side_effect=limited(404)) as fetch:
            with self.assertRaisesRegex(UpdateError, "仓库不存在"):
                check_latest_release(REPO, TAG)
            self.assertEqual(fetch.call_count, 1)

    def test_limited_older_and_current(self):
        other = f'<li><a href="/other.zip">other</a>sha256:{"b"*64}</li>'
        for status in (403, 429):
            with patch("urllib.request.urlopen", side_effect=[
                    limited(status), page(LATEST), page(ASSETS, other + ROW)]) as fetch:
                info = check_latest_release(REPO, "2026.12.16.1")
                self.assertTrue(info["update_available"])
                self.assertEqual(info["asset_sha256"], HASH)
                self.assertEqual(info["asset_url"], "https://github.com" + PATH)
                self.assertEqual(fetch.call_args_list[1].args[0].full_url, BASE + "/latest")
                self.assertEqual(fetch.call_args_list[2].args[0].full_url, ASSETS)
            with patch("urllib.request.urlopen", side_effect=[limited(status), page(LATEST)]) as fetch:
                self.assertFalse(check_latest_release(REPO, TAG)["update_available"])
                self.assertEqual(fetch.call_count, 2)

    def test_no_unverified_package(self):
        for replies in (
            [page("https://example.org/tag/v3.0")],
            [page(LATEST), page(ASSETS, ROW.replace(HASH, "") + f"<li>sha256:{HASH}</li>")],
            [page(LATEST), page(ASSETS, ROW.replace(PATH, "/other.zip"))],
            [page(LATEST), page("https://example.org", ROW)],
            [TimeoutError("timeout")],
        ):
            with patch("urllib.request.urlopen", side_effect=[limited()] + replies):
                with self.assertRaisesRegex(UpdateError, BASE + "/latest"):
                    check_latest_release(REPO, "2026.12.16.1")


if __name__ == "__main__":
    unittest.main()
