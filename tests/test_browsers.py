"""Unit tests for reading open browser tabs (skills/anansi/scripts/browsers.py).

Run:  python3 -m unittest discover -s tests
"""

import io
import json
import os
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "anansi" / "scripts"))
import netguard  # noqa: E402

netguard.install()  # any real network or subprocess call fails the test

import anansi  # noqa: E402
import browsers as b  # noqa: E402
import server as core  # noqa: E402

YT = "https://www.youtube.com/watch?v="


def cmd(cid: int, payload: bytes) -> bytes:
    return struct.pack("<HB", len(payload) + 1, cid) + payload


def pickle_str(s: str) -> bytes:
    raw = s.encode()
    return struct.pack("<i", len(raw)) + raw + b"\0" * (-len(raw) % 4)


def nav(tid: int, index: int, url: str) -> bytes:
    body = struct.pack("<ii", tid, index) + pickle_str(url) + pickle_str("")  # + title
    return cmd(b.CMD_UPDATE_NAVIGATION, struct.pack("<I", len(body)) + body)


def session(*cmds: bytes) -> bytes:
    return b"SNSS" + struct.pack("<i", 3) + b"".join(cmds)


def two_ints(cid, x, y):
    return cmd(cid, struct.pack("<ii", x, y))


def closed(cid, i):
    return cmd(cid, struct.pack("<iiq", i, 0, 0))


DATA = session(
    two_ints(b.CMD_SET_TAB_WINDOW, 1, 10),           # tab 10: went back to an earlier video
    nav(10, 0, YT + "aaaaaaaaaaa"), nav(10, 1, YT + "bbbbbbbbbbb"),
    two_ints(b.CMD_SELECTED_NAVIGATION, 10, 0),
    two_ints(b.CMD_SET_TAB_WINDOW, 1, 11),           # tab 11: closed
    nav(11, 0, YT + "ccccccccccc"),
    closed(b.CMD_TAB_CLOSED, 11),
    two_ints(b.CMD_SET_TAB_WINDOW, 2, 12),           # window 2: closed
    nav(12, 0, YT + "ddddddddddd"),
    closed(b.CMD_WINDOW_CLOSED, 2),
    two_ints(b.CMD_SET_TAB_WINDOW, 1, 13),           # tab 13: navigated on, forward pruned
    nav(13, 0, "https://example.com/"), nav(13, 1, YT + "eeeeeeeeeee"),
    two_ints(b.CMD_PRUNED_FROM_BACK, 13, 1),
    two_ints(b.CMD_SELECTED_NAVIGATION, 13, 0),
    nav(13, 1, YT + "fffffffffff"),
    two_ints(b.CMD_SELECTED_NAVIGATION, 13, 1),
    two_ints(b.CMD_SET_TAB_WINDOW, 1, 14),           # tab 14: no selected index yet
    nav(14, 0, "https://youtu.be/ggggggggggg"),
    b"\x40\x00\x06trunc",                            # half-written tail
)


class ParseSnss(unittest.TestCase):
    def test_current_page_of_open_tabs_only(self):
        self.assertEqual(b.parse_snss(DATA),
                         [YT + "aaaaaaaaaaa", YT + "fffffffffff", "https://youtu.be/ggggggggggg"])

    def test_navigation_path_pruned_shifts_indexes(self):
        data = session(two_ints(b.CMD_SET_TAB_WINDOW, 1, 1),
                       nav(1, 0, "https://a/"), nav(1, 1, "https://b/"), nav(1, 2, "https://c/"),
                       cmd(b.CMD_NAVIGATION_PATH_PRUNED, struct.pack("<iii", 1, 0, 1)),
                       two_ints(b.CMD_SELECTED_NAVIGATION, 1, 1))
        self.assertEqual(b.parse_snss(data), ["https://c/"])

    def test_not_snss(self):
        with self.assertRaises(ValueError):
            b.parse_snss(b"nope")


class Discovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        roots = {"opera-gx": [self.root / "gx"], "chrome": [self.root / "chrome"]}
        p = mock.patch.object(b, "_profile_roots", return_value=roots)
        p.start()
        self.addCleanup(p.stop)

    def write(self, rel: str, data: bytes, mtime: float) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.utime(path, (mtime, mtime))
        return path

    def test_newest_session_across_profiles_and_browsers(self):
        self.write("gx/Sessions/Session_1", session(), 100)            # Windows-style Opera root
        newest_gx = self.write("gx/Default/Sessions/Session_2", DATA, 200)
        self.write("gx/Default/Sessions/Tabs_9", session(), 999)       # not a Session_ file
        self.write("chrome/Profile 1/Sessions/Session_3", session(), 150)
        self.assertEqual(b.latest_session("auto"), ("opera-gx", newest_gx))
        self.assertEqual(b.latest_session("chrome")[0], "chrome")
        self.assertIsNone(b.latest_session("brave"))
        name, urls = b.open_tab_urls()
        self.assertEqual(name, "opera-gx")
        self.assertEqual(core.extract_video_ids(" ".join(urls)), ["aaaaaaaaaaa", "fffffffffff", "ggggggggggg"])

    def test_unknown_format_falls_back_to_url_scan(self):
        self.write("chrome/Default/Sessions/Session_1", b"????" + (YT + "hhhhhhhhhhh").encode(), 1)
        self.assertEqual(b.open_tab_urls("chrome"), ("chrome", [YT + "hhhhhhhhhhh"]))

    def test_nothing_found(self):
        with self.assertRaisesRegex(LookupError, "no open-tab session"):
            b.open_tab_urls()

    def test_cli_fetch_from_browser(self):
        self.write("gx/Default/Sessions/Session_1", DATA, 1)
        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        out, errs = io.StringIO(), io.StringIO()
        with mock.patch.dict("os.environ", {"XDG_CACHE_HOME": cache.name}), \
                mock.patch.object(anansi, "ytdlp", return_value="yt-dlp"), \
                mock.patch.object(core, "fetch_document", side_effect=lambda yt, vid: core.compose_document(
                    {"id": vid, "title": vid}, "")), \
                redirect_stdout(out), redirect_stderr(errs):
            code = anansi.main(["fetch", "--from-browser", "--json"])
        self.assertEqual(code, 0)
        self.assertIn("3 YouTube tab(s) open in opera-gx", errs.getvalue())
        self.assertEqual([r["id"] for r in json.loads(out.getvalue())],
                         ["aaaaaaaaaaa", "fffffffffff", "ggggggggggg"])

    def test_cli_no_session_is_a_clean_error(self):
        errs = io.StringIO()
        with redirect_stderr(errs), redirect_stdout(io.StringIO()):
            code = anansi.main(["fetch", "--from-browser", "brave"])
        self.assertEqual(code, 1)
        self.assertIn("no open-tab session found for brave", errs.getvalue())


if __name__ == "__main__":
    unittest.main()
