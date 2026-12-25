"""Unit tests for the anansi CLI (skills/anansi/scripts/anansi.py).

Run:  python3 -m unittest discover -s tests
"""

import io
import subprocess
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
import server as core  # noqa: E402

DOC = core.compose_document(
    {"id": "dQw4w9WgXcQ", "title": "Never Gonna", "channel": "Rick", "duration": 213},
    "[0:00] hello there")


class Helpers(unittest.TestCase):
    def test_safe_filename(self):
        self.assertEqual(anansi.safe_filename('a/b:c*d?"e<f>g|h'), "a_b_c_d__e_f_g_h")
        self.assertEqual(anansi.safe_filename("  ..  "), "untitled")
        self.assertEqual(len(anansi.safe_filename("x" * 400)), 150)

    def test_gather_text_args_and_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("https://youtu.be/abcdefghijk")
        text = anansi.gather_text(["https://www.youtube.com/watch?v=dQw4w9WgXcQ"], f.name)
        self.assertEqual(core.extract_video_ids(text), ["dQw4w9WgXcQ", "abcdefghijk"])

    def test_parse_search_json(self):
        rows = anansi.parse_search_json({"entries": [
            {"id": "dQw4w9WgXcQ", "title": "T", "channel": "C", "duration": 213.0, "view_count": 10},
            {"id": "bad", "title": "skipped"},
            {"id": "abcdefghijk", "title": "U", "uploader": "Up"}]})
        self.assertEqual([r["id"] for r in rows], ["dQw4w9WgXcQ", "abcdefghijk"])
        self.assertEqual(rows[0]["duration"], "3:33")
        self.assertEqual(rows[0]["views"], 10)
        self.assertEqual(rows[1]["channel"], "Up")
        self.assertIsNone(rows[1]["views"])
        self.assertEqual(anansi.parse_search_json({}), [])


class Fetch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict("os.environ", {"XDG_CACHE_HOME": self.tmp.name})
        self.env.start()
        mock.patch.object(anansi, "ytdlp", return_value="yt-dlp").start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(self.env.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_cli(self, *argv):
        out, errs = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(errs):
            code = anansi.main(list(argv))
        return code, out.getvalue(), errs.getvalue()

    def test_no_links(self):
        with mock.patch.object(sys.stdin, "isatty", return_value=True):
            code, _, errs = self.run_cli("fetch", "nothing here")
        self.assertEqual(code, 2)
        self.assertIn("no YouTube links", errs)

    def test_fetch_summary_caches_and_out(self):
        with mock.patch.object(core, "fetch_document", return_value=DOC) as fd:
            code, out, _ = self.run_cli("fetch", "https://youtu.be/dQw4w9WgXcQ")
            self.assertEqual(code, 0)
            self.assertIn("✓ Never Gonna — Rick [3:33]", out)
            self.assertTrue((core.cache_dir() / "dQw4w9WgXcQ.txt").is_file())
            # second run is served from the cache
            outdir = Path(self.tmp.name) / "out"
            code, out, _ = self.run_cli("fetch", "dQw4w9WgXcQ junk https://youtu.be/dQw4w9WgXcQ",
                                        "--out", str(outdir))
            self.assertEqual(fd.call_count, 1)
        written = outdir / "Never Gonna [dQw4w9WgXcQ].txt"
        self.assertEqual(written.read_text(encoding="utf-8"), DOC)
        self.assertIn(str(written), out)

    def test_fetch_stdout_and_errors(self):
        def fake(yt, vid):
            if vid == "abcdefghijk":
                raise RuntimeError("video unavailable")
            return DOC
        with mock.patch.object(core, "fetch_document", side_effect=fake):
            code, out, errs = self.run_cli("fetch", "--stdout",
                                           "youtu.be/dQw4w9WgXcQ youtu.be/abcdefghijk")
        self.assertEqual(code, 0)
        self.assertEqual(out, DOC)
        self.assertIn("✗ abcdefghijk: video unavailable", errs)

    def test_all_failed_exit_1(self):
        with mock.patch.object(core, "fetch_document", side_effect=RuntimeError("timed out")):
            code, out, _ = self.run_cli("fetch", "youtu.be/abcdefghijk")
        self.assertEqual(code, 1)
        self.assertIn("timed out", out)


class Download(unittest.TestCase):
    def test_prefers_h264_for_playback_everywhere(self):
        self.assertTrue(core.FORMAT_MERGED.startswith("bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]"))
        self.assertIn("bestvideo[ext=mp4]+bestaudio[ext=m4a]", core.FORMAT_MERGED)  # fallback kept

    def test_403_is_named_and_retried(self):
        self.assertIn("403", core.classify_stderr("ERROR: unable to download video data: HTTP Error 403: Forbidden"))
        calls = []

        def once(*a, **kw):
            calls.append(1)
            if len(calls) == 1:
                return None, "ERROR: unable to download video data: HTTP Error 403: Forbidden"
            return Path("/tmp/x.mp4"), ""
        with mock.patch.object(core, "_download_once", side_effect=once):
            self.assertEqual(core.download_media("yt", "dQw4w9WgXcQ", "video", Path("/tmp")), Path("/tmp/x.mp4"))
        self.assertEqual(len(calls), 2)

    def test_other_errors_not_retried(self):
        with mock.patch.object(core, "_download_once", return_value=(None, "ERROR: Private video")) as once:
            with self.assertRaisesRegex(RuntimeError, "video unavailable"):
                core.download_media("yt", "dQw4w9WgXcQ", "video", Path("/tmp"))
        self.assertEqual(once.call_count, 1)


class ClearErrors(unittest.TestCase):
    """An error says what happened and what to try, and is never a Python traceback."""

    def run_cli(self, *argv):
        out, errs = io.StringIO(), io.StringIO()
        with mock.patch.object(anansi, "ytdlp", return_value="yt"), redirect_stdout(out), redirect_stderr(errs):
            code = anansi.main(list(argv))
        return code, out.getvalue() + errs.getvalue()

    def test_links_file_that_is_not_there(self):
        with tempfile.TemporaryDirectory() as d:
            code, text = self.run_cli("fetch", "--file", str(Path(d) / "nothere.txt"))
        self.assertEqual(code, 1)
        self.assertIn("nothere.txt", text)
        self.assertIn("there is no file with that name", text)

    def test_links_file_that_is_a_folder(self):
        with tempfile.TemporaryDirectory() as d:
            code, text = self.run_cli("fetch", "--file", d)
        self.assertEqual(code, 1)
        self.assertIn("that is a folder", text)

    def test_links_file_saved_as_utf16(self):  # Windows PowerShell's ">" writes these
        for enc in ("utf-16", "utf-8-sig"):
            with tempfile.TemporaryDirectory() as d:
                f = Path(d) / "links.txt"
                f.write_text("https://youtu.be/abcdefghijk\n", encoding=enc)
                self.assertEqual(core.extract_video_ids(anansi.gather_text([], str(f))), ["abcdefghijk"], enc)

    def test_out_that_is_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "afile"
            f.write_text("x")
            with mock.patch.object(core, "cache_read_doc", return_value=DOC):
                code, text = self.run_cli("fetch", "dQw4w9WgXcQ https://youtu.be/dQw4w9WgXcQ", "--out", str(f))
            self.assertEqual(code, 1)
            self.assertIn("can't save into", text)
            code, text = self.run_cli("download", "https://youtu.be/dQw4w9WgXcQ", "--audio", "--out", str(f))
            self.assertEqual(code, 1)
            self.assertIn("can't save into", text)

    def test_search_that_never_answers(self):
        with mock.patch.object(anansi.subprocess, "run", side_effect=subprocess.TimeoutExpired("yt", 120)):
            code, text = self.run_cli("search", "cats")
        self.assertEqual(code, 1)
        self.assertIn("did not answer", text)
        self.assertIn("try again", text)

    def test_missing_curl_is_named(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(core.shutil, "which", return_value=None), \
                mock.patch.object(core, "cache_dir", return_value=Path(d)), \
                mock.patch.object(core.subprocess, "run", side_effect=FileNotFoundError("curl")):
            with self.assertRaisesRegex(RuntimeError, "curl"):
                core.ensure_ytdlp(log=lambda m: None)

    def test_install_advice_fits_the_system(self):
        for system, want in (("darwin", "brew install ffmpeg"), ("win32", "winget install Gyan.FFmpeg"),
                             ("linux", "package manager")):
            with mock.patch.object(core.sys, "platform", system):
                self.assertIn(want, core.install_hint("ffmpeg"), system)

    def test_daily_update_that_hangs_is_quiet(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(core, "cache_dir", return_value=Path(d)), \
                mock.patch.object(core.subprocess, "run", side_effect=subprocess.TimeoutExpired("yt", 300)):
            (Path(d) / "bin").mkdir()
            core.maybe_self_update(str(Path(d) / "bin" / "yt-dlp"))  # must not raise


if __name__ == "__main__":
    unittest.main()
