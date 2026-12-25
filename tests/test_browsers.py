"""Unit tests for reading open browser tabs (skills/anansi/scripts/browsers.py).

Run:  python3 -m unittest discover -s tests
"""

import io
import json
import os
import struct
import sys
import tempfile
import time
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
        name, read, skipped = b.open_tabs()
        self.assertEqual([(t.profile, t.as_of, t.locked) for t in read],
                         [("Default", 200, False), ("gx", 100, False)])
        self.assertEqual(skipped, [])
        urls = read[0].urls
        self.assertEqual(name, "opera-gx")
        self.assertEqual(core.extract_video_ids(" ".join(urls)), ["aaaaaaaaaaa", "fffffffffff", "ggggggggggg"])

    def test_unknown_format_falls_back_to_url_scan(self):
        self.write("chrome/Default/Sessions/Session_1", b"????" + (YT + "hhhhhhhhhhh").encode(), 1)
        self.assertEqual(b.open_tabs("chrome"),
                         ("chrome", [b.Tabs("Default", [YT + "hhhhhhhhhhh"], 1, False)], []))

    def test_nothing_found(self):
        with self.assertRaisesRegex(LookupError, "no open-tab session"):
            b.open_tabs()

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

    # On Windows a running Chromium keeps its live session file locked against
    # every reader. The file it wrote before that one stays readable.

    def running_chrome(self) -> tuple[Path, Path]:
        """(live file, previous file); the previous one holds DATA's three YouTube tabs."""
        self.write("chrome/Default/Sessions/Session_0", session(), 50)
        old = self.write("chrome/Default/Sessions/Session_1", DATA, 100)
        return self.write("chrome/Default/Sessions/Session_2", session(), 200), old

    def lock(self, *names: str) -> None:
        real = Path.read_bytes

        def read(path):
            if path.name in names:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)
        p = mock.patch.object(Path, "read_bytes", read)
        p.start()
        self.addCleanup(p.stop)

    def fetch_chrome(self) -> tuple[int, str]:
        errs = io.StringIO()
        with mock.patch.object(anansi, "ytdlp", side_effect=RuntimeError("stop before fetching")), \
                redirect_stderr(errs), redirect_stdout(io.StringIO()):
            return anansi.main(["fetch", "--from-browser", "chrome"]), errs.getvalue()

    def test_locked_live_file_falls_back_to_the_previous_one(self):
        self.running_chrome()
        self.lock("Session_2")
        name, [(_, urls, as_of, locked)], _ = b.open_tabs("chrome")
        self.assertEqual((name, as_of, locked), ("chrome", 100, True))
        self.assertEqual(core.extract_video_ids(" ".join(urls)), ["aaaaaaaaaaa", "fffffffffff", "ggggggggggg"])

    def test_cli_says_how_old_the_list_is(self):
        self.running_chrome()
        self.lock("Session_2")
        _, errs = self.fetch_chrome()
        self.assertIn("3 YouTube tab(s) open in chrome", errs)
        self.assertRegex(errs, r"as of \d{4}-\d\d-\d\d \d\d:\d\d")
        self.assertIn("locks its current one", errs)

    def test_cli_gives_the_date_of_a_readable_list_too(self):
        # A browser that has stopped writing these files leaves an old, readable one behind.
        old = time.mktime((2026, 12, 5, 9, 12, 0, 0, 0, -1))
        self.write("chrome/Default/Sessions/Session_1", DATA, old)
        _, errs = self.fetch_chrome()
        self.assertIn("as of 2026-12-05 09:12", errs)
        self.assertNotIn("locks", errs)

    def test_everything_locked_is_a_clean_error(self):
        self.running_chrome()
        self.lock("Session_0", "Session_1", "Session_2")
        code, errs = self.fetch_chrome()
        self.assertEqual(code, 1)
        self.assertIn("locked", errs)
        self.assertIn("close the browser", errs)

    # Two profiles of one browser, each with windows of its own.

    def two_profiles(self, second_saved: float) -> None:
        one = session(two_ints(b.CMD_SET_TAB_WINDOW, 1, 1), nav(1, 0, YT + "ppppppppppp"))
        two = session(two_ints(b.CMD_SET_TAB_WINDOW, 1, 1), nav(1, 0, YT + "qqqqqqqqqqq"))
        self.write("chrome/Default/Sessions/Session_1", one, 20_000_000)
        self.write("chrome/Profile 1/Sessions/Session_1", two, second_saved)

    def test_every_profile_in_use_is_read(self):
        self.two_profiles(second_saved=20_000_000 - 3600)
        _, read, skipped = b.open_tabs("chrome")
        self.assertEqual([(t.profile, t.urls) for t in read],
                         [("Default", [YT + "ppppppppppp"]), ("Profile 1", [YT + "qqqqqqqqqqq"])])
        self.assertEqual(skipped, [])
        _, errs = self.fetch_chrome()
        self.assertIn("1 YouTube tab(s) open in chrome, profile Default", errs)
        self.assertIn("1 YouTube tab(s) open in chrome, profile Profile 1", errs)

    def test_a_profile_not_used_for_long_is_named_and_left_out(self):
        self.two_profiles(second_saved=20_000_000 - 40 * 86400)
        _, read, skipped = b.open_tabs("chrome")
        self.assertEqual([t.profile for t in read], ["Default"])
        self.assertEqual(skipped, [("Profile 1", 20_000_000 - 40 * 86400)])
        _, errs = self.fetch_chrome()
        self.assertRegex(errs, r"profile Profile 1 was left out.*\d{4}-\d\d-\d\d")

    def test_one_locked_profile_does_not_hide_the_other(self):
        self.two_profiles(second_saved=20_000_000 - 3600)
        self.write("chrome/Profile 1/Sessions/Session_9", session(), 20_000_000 - 1800)
        os.remove(self.root / "chrome/Profile 1/Sessions/Session_1")
        self.lock("Session_9")
        _, read, skipped = b.open_tabs("chrome")
        self.assertEqual([t.profile for t in read], ["Default"])
        self.assertEqual(skipped, [("Profile 1", None)])
        _, errs = self.fetch_chrome()
        self.assertRegex(errs, "profile Profile 1 was left out.*locked")

    @unittest.skipUnless(sys.platform.startswith("win"), "Windows file locks")
    def test_a_real_windows_lock(self):
        import ctypes
        from ctypes import wintypes
        live, _ = self.running_chrome()
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.CreateFileW(str(live), 0x40000000, 0, None, 3, 0, None)  # write, share nothing, open existing
        self.assertNotEqual(handle, wintypes.HANDLE(-1).value)
        self.addCleanup(k32.CloseHandle, handle)
        self.assertEqual(b.open_tabs("chrome")[1][0][2:], (100, True))


if __name__ == "__main__":
    unittest.main()
