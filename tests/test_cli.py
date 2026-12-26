"""Unit tests for the anansi CLI (skills/anansi/scripts/anansi.py).

Run:  python3 -m unittest discover -s tests
"""

import io
import os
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


class Windows(unittest.TestCase):
    TEXT = "Café 日本 – “test” 🎉\nsecond line\n"

    def copied(self, platform: str, tool: str) -> bytes:
        """The bytes the clipboard tool gets, worked out the way subprocess does."""
        got = {}

        def run(cmd, input=None, encoding=None, errors=None, **kw):
            got.update(cmd=cmd, raw=input.encode(encoding or "utf-8", errors or "strict")
                       if isinstance(input, str) else input)
            return mock.Mock(returncode=0)
        with mock.patch.object(anansi.sys, "platform", platform), \
                mock.patch.object(anansi.subprocess, "run", run):
            self.assertTrue(anansi.copy_to_clipboard(self.TEXT))
        self.assertEqual(got["cmd"], [tool])
        return got["raw"]

    def test_clip_gets_the_encoding_it_understands(self):
        # Tried with the real clip.exe on Windows 11: UTF-8 comes out garbled, and a
        # byte-order mark ends up in the pasted text.
        self.assertEqual(self.copied("win32", "clip"), self.TEXT.encode("utf-16-le"))

    def test_other_systems_still_get_utf8(self):
        self.assertEqual(self.copied("darwin", "pbcopy"), self.TEXT.encode("utf-8"))

    def test_half_an_emoji_does_not_stop_the_copy(self):
        self.TEXT = "half \ud83c"
        self.assertEqual(self.copied("win32", "clip"), "half ?".encode("utf-16-le"))

    def test_readme_commands_are_real_and_there_is_one_for_powershell(self):
        import shlex
        root = Path(__file__).resolve().parent.parent
        lines = [ln.split(" #")[0].strip() for ln in (root / "README.md").read_text(encoding="utf-8").splitlines()]
        script = "skills\\anansi\\scripts\\anansi.py"
        bash = [shlex.split(ln)[1:] for ln in lines if ln.startswith("./anansi ")]
        shell = [shlex.split(ln.replace("\\", "/"))[2:] for ln in lines if ln.startswith(f"python {script} ")]
        self.assertTrue((root / script.replace("\\", "/")).is_file())
        self.assertGreater(len(bash), 5)
        self.assertGreater(len(shell), 1)
        for args in bash + shell:
            anansi.build_parser().parse_args(args)  # exits if the command is not real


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
                f.write_text("v=abcdefghijk\n", encoding=enc)  # a bare id is lost if the mark stays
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

    def test_links_file_in_a_locked_folder(self):  # even asking "is it a folder?" is refused there
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "Access is denied")), \
                mock.patch.object(Path, "stat", side_effect=PermissionError(13, "Access is denied")):
            code, text = self.run_cli("fetch", "--file", "locked/links.txt")
        self.assertEqual(code, 1)
        self.assertIn("isn't allowed to open it", text)

    def test_ytdlp_that_will_not_start(self):
        broken = OSError(8, "Exec format error")
        for argv in (("search", "cats"), ("fetch", "https://youtu.be/dQw4w9WgXcQ", "--refresh"),
                     ("download", "https://youtu.be/dQw4w9WgXcQ", "--audio")):
            with tempfile.TemporaryDirectory() as d, \
                    mock.patch.object(core, "cache_dir", return_value=Path(d)), \
                    mock.patch.object(core.subprocess, "run", side_effect=broken), \
                    mock.patch.object(core.subprocess, "Popen", side_effect=broken):
                extra = ("--out", d) if argv[0] == "download" else ()
                code, text = self.run_cli(*argv, *extra)
            self.assertEqual(code, 1, argv)
            self.assertIn("yt-dlp won't start", text, argv)
            self.assertNotIn("network error", text, argv)

    def test_own_ytdlp_copy_is_replaced_by_deleting_it(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "cache_dir", return_value=Path(d)):
            own = str(Path(d) / "bin" / "yt-dlp")
            self.assertIn(f"Delete {own} and try again", core.cannot_start(own))
        self.assertIn(core.install_hint("yt-dlp"), core.cannot_start("/usr/bin/yt-dlp"))

    def test_web_finds_ytdlp_again_when_it_has_gone(self):
        # So "delete it and try again" is true without stopping the server.
        used = []

        def fetch(path, vid):
            used.append(path)
            if path == "gone":
                raise core.YtdlpGone("gone")
            return DOC
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "cache_dir", return_value=Path(d)), \
                mock.patch.object(core, "ensure_ytdlp", return_value="found"):
            app = core.App("gone")
            self.assertEqual(app.with_ytdlp(lambda p: fetch(p, "x")), DOC)
            app.with_ytdlp(lambda p: fetch(p, "x"))
        self.assertEqual(used, ["gone", "found", "found"])

    def web_app(self):
        d = tempfile.mkdtemp()
        self.addCleanup(core.shutil.rmtree, d, ignore_errors=True)
        cache = mock.patch.object(core, "cache_dir", return_value=Path(d))
        cache.start()
        self.addCleanup(cache.stop)
        app = core.App("gone")
        app.videos["v"] = {"id": "v", "status": "queued"}
        app.downloads["v:audio"] = {"id": "v", "status": "queued"}
        return app

    def test_web_jobs_find_ytdlp_again(self):
        app, saved = self.web_app(), Path(tempfile.mkdtemp()) / "a.m4a"
        self.addCleanup(core.shutil.rmtree, saved.parent, ignore_errors=True)
        saved.write_text("x")

        def work(result):
            def run(yt, *a, **kw):
                if yt == "gone":
                    raise core.YtdlpGone("gone")
                return result
            return run
        with mock.patch.object(core, "ensure_ytdlp", return_value="found"), \
                mock.patch.object(core, "fetch_document", work(DOC)), mock.patch.object(core, "download_media", work(saved)):
            app._fetch("v", True)
            app.ytdlp = "gone"
            app._download("v", "audio")
        self.assertEqual((app.videos["v"]["status"], app.downloads["v:audio"]["status"]), ("done", "done"))

    def test_a_web_job_always_ends(self):
        for e in (PermissionError(13, "in use"), TypeError("odd"), UnicodeEncodeError("utf-8", "x", 0, 1, "odd")):
            app = self.web_app()
            with mock.patch.object(core, "fetch_document", side_effect=e), mock.patch.object(core, "download_media", side_effect=e):
                app._fetch("v", True)
                app._download("v", "audio")
            for job in (app.videos["v"], app.downloads["v:audio"]):
                self.assertEqual(job["status"], "error")
                self.assertNotIn("Errno", job["error"])

    def test_half_an_emoji_in_a_title(self):
        core.compose_document({"id": "v", "title": "a \ud83d b"}, "x").encode("utf-8")

    def test_full_disk_reported_by_ytdlp(self):
        self.assertIn("disk is full", core.classify_stderr("ERROR: unable to write data: [Errno 28] No space left on device"))

    def test_media_folder_that_is_a_file(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "cache_dir", return_value=Path(d)), \
                mock.patch.object(core, "ensure_ytdlp", return_value="yt"), redirect_stderr(io.StringIO()) as errs:
            (Path(d) / "media").write_text("x")
            free = core.WebServer(("127.0.0.1", 0), core.Handler)
            free.server_close()
            self.assertEqual(core.serve(free.server_address[1], open_browser=False), 1)
        self.assertIn("is a file, not a folder", errs.getvalue())

    @unittest.skipUnless(core.os.name == "nt", "the registry is a Windows thing")
    def test_odd_saved_paths(self):
        import winreg
        for value, want in ((["a", "b"], []), (r"C:\O'Brien\bin;%SystemRoot%\x", core.os.environ["SystemRoot"] + r"\x")):
            with mock.patch.object(winreg, "QueryValueEx", return_value=(value, 1)):
                got = core.saved_path()
            self.assertTrue(want in got if want else got == [])

    def test_missing_ytdlp_is_told_apart_from_a_broken_one(self):
        for error, gone in ((FileNotFoundError(2, "x"), True), (OSError(8, "x"), False)):
            with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "cache_dir", return_value=Path(d)), \
                    mock.patch.object(core.subprocess, "run", side_effect=error), self.assertRaises(RuntimeError) as c:
                core.fetch_document("yt", "dQw4w9WgXcQ")
            self.assertEqual(isinstance(c.exception, core.YtdlpGone), gone)

    def test_full_disk_is_named(self):
        full = OSError(28, "No space left on device")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "cache_read_doc", return_value=DOC), \
                mock.patch.object(Path, "write_text", side_effect=full):
            _, text = self.run_cli("fetch", "https://youtu.be/dQw4w9WgXcQ", "--out", d)
        self.assertIn("the disk is full", text)
        with mock.patch.object(Path, "mkdir", side_effect=full), self.assertRaisesRegex(RuntimeError, "the disk is full"):
            core.make_folder(Path("somewhere"))

    def test_name_the_system_refuses(self):  # Windows answers "invalid argument" for names such as a<b>.txt
        with mock.patch.object(Path, "read_bytes", side_effect=OSError(22, "Invalid argument")):
            _, text = self.run_cli("fetch", "--file", "a<b>.txt")
        self.assertIn("there is no file with that name", text)

    def test_program_installed_since_the_start_is_found(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(core.os.environ, {"PATH": ""}), \
                mock.patch.object(core.sys, "platform", "win32"), mock.patch.object(core, "saved_path", return_value=[d]), \
                mock.patch.object(core.shutil, "which", side_effect=lambda n: n if d in core.os.environ["PATH"] else None):
            self.assertEqual(core.find_program("ffmpeg"), "ffmpeg")

    def test_one_file_that_cannot_be_written(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "cache_read_doc", return_value=DOC), \
                mock.patch.object(Path, "write_text", side_effect=PermissionError(13, "Permission denied")):
            code, text = self.run_cli("fetch", "https://youtu.be/dQw4w9WgXcQ", "--out", d)
        self.assertEqual(code, 1)
        self.assertIn("can't write", text)
        self.assertIn("another program may have it open", text)

    def test_cache_folder_that_is_a_file(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core.shutil, "which", return_value=None):
            f = Path(d) / "anansi"
            f.write_text("x")
            with mock.patch.object(core, "cache_dir", return_value=f), self.assertRaisesRegex(RuntimeError, "is a file, not a folder. Rename or delete it"):
                core.ensure_ytdlp(log=lambda m: None)

    def test_port_setting(self):
        for text, want, said in (("9090 ", 9090, False), ("abc", core.DEFAULT_PORT, True),
                                 ("99999", core.DEFAULT_PORT, True), ("", core.DEFAULT_PORT, False)):
            errs = io.StringIO()
            with mock.patch.dict(core.os.environ, {"ANANSI_PORT": text}), redirect_stderr(errs):
                self.assertEqual(core.default_port(), want)
            self.assertEqual("ANANSI_PORT" in errs.getvalue(), said)
        with self.assertRaises(SystemExit), redirect_stderr(errs):
            anansi.main(["web", "--port", "99999"])
        self.assertIn("1 to 65535", errs.getvalue())

    def test_any_other_system_error_is_a_sentence(self):
        with mock.patch.object(anansi, "cmd_fetch", side_effect=OSError(5, "Input/output error")):
            code, text = self.run_cli("fetch", "x")
        self.assertEqual(code, 1)
        self.assertIn("Input/output error", text)
        self.assertNotIn("Errno", text)

    def test_second_web_server_does_not_share_the_port(self):
        first = core.WebServer(("127.0.0.1", 0), core.Handler)
        try:
            with self.assertRaises(OSError):
                core.WebServer(("127.0.0.1", first.server_address[1]), core.Handler).server_close()
        finally:
            first.server_close()

    def test_web_command_sees_a_taken_port(self):
        first = core.ThreadingHTTPServer(("127.0.0.1", 0), core.Handler)  # what an older anansi opens
        out = io.StringIO()
        try:
            with mock.patch.object(core, "ensure_ytdlp", side_effect=AssertionError("went on to start")), redirect_stdout(out):
                self.assertEqual(core.serve(first.server_address[1], open_browser=False), 0)
        finally:
            first.server_close()
        self.assertIn("busy", out.getvalue())

    def test_port_this_account_may_not_use(self):  # such as 80 on Linux: nothing runs there, so nothing is "busy"
        free = core.ThreadingHTTPServer(("127.0.0.1", 0), core.Handler)
        port = free.server_address[1]
        free.server_close()
        out, errs = io.StringIO(), io.StringIO()
        with mock.patch.object(core, "WebServer", side_effect=PermissionError(13, "Permission denied")), \
                mock.patch.object(core.webbrowser, "open", side_effect=AssertionError("opened a page")), \
                redirect_stdout(out), redirect_stderr(errs):
            self.assertEqual(core.serve(port), core.PORT_REFUSED)
            with mock.patch.object(core.sys, "argv", ["server.py", "--no-open", "--port", str(port)]):
                self.assertEqual(core.main(), 0)  # or the macOS login agent starts it again for ever
            with mock.patch.object(anansi.sys, "platform", "darwin"), \
                    mock.patch.object(anansi.os, "getuid", return_value=501, create=True), \
                    mock.patch.object(anansi.subprocess, "run", side_effect=AssertionError("installed")):
                self.assertEqual(anansi.main(["web", "install", "--port", str(port)]), core.PORT_REFUSED)
        self.assertNotIn("already running", out.getvalue() + errs.getvalue())
        self.assertIn(f"port {port}", errs.getvalue())
        self.assertIn("--port", errs.getvalue())

    def test_each_kind_of_linux_gets_a_ytdlp_it_can_run(self):
        for machine, want in (("x86_64", "yt-dlp_linux"), ("aarch64", "yt-dlp_linux_aarch64"),
                              ("arm64", "yt-dlp_linux_aarch64"), ("armv7l", "yt-dlp"), ("riscv64", "yt-dlp")):
            with mock.patch.object(core.sys, "platform", "linux"), \
                    mock.patch("platform.machine", return_value=machine):
                self.assertEqual(core.ytdlp_asset(), want, machine)

    def test_file_that_cannot_be_written_is_no_network_error(self):
        for said in ("unable to open for writing: [Errno 13] Permission denied: 'a.mp4.part'",
                     "unable to write data: [Errno 5] Input/output error",
                     "Unable to rename file: [WinError 32] The process cannot access the file",
                     "Unable to rename file: [Errno 5] Input/output error",
                     "Unable to download video: [Errno 13] Permission denied: 'a.mp4'"):
            why = core.classify_stderr(f"ERROR: {said}\n")
            self.assertNotIn("network", why)
            self.assertNotIn("Errno", why)
            self.assertIn("folder", why)
        self.assertIn("429", core.classify_stderr(
            "WARNING: cache: [Errno 13] Permission denied\nERROR: HTTP Error 429: Too Many Requests\n"))

    def test_output_closed_early_is_quiet(self):  # anansi fetch ... --stdout | head
        for lines in (1, 3000):  # noticed only at the last flush, and in the middle
            reader, writer = os.pipe()
            os.close(reader)
            errs = io.StringIO()
            with open(writer, "w", encoding="utf-8") as pipe, redirect_stdout(pipe), redirect_stderr(errs), \
                    mock.patch.object(anansi, "cmd_doctor", side_effect=lambda a: print("x" * 200 * lines) or 0):
                self.assertEqual(anansi.main(["doctor"]), 1)
            self.assertEqual(errs.getvalue(), "")

    def test_links_file_with_a_name_that_cannot_exist(self):
        import errno
        for number in (errno.ENAMETOOLONG, errno.ENOTDIR):
            with mock.patch.object(Path, "read_bytes", side_effect=OSError(number, "refused")):
                code, text = self.run_cli("fetch", "--file", "links.txt/more.txt")
            self.assertEqual(code, 1)
            self.assertIn("there is no file with that name", text)

    def test_page_from_a_newer_version_than_the_running_server(self):
        page = (Path(core.__file__).parent / "index.html").read_text(encoding="utf-8")
        self.assertIn('ffmpegHint = s.ffmpeg_hint || "', page.replace("\n", " "), "an old server sends no hint")

    def test_daily_update_that_hangs_is_quiet(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(core, "cache_dir", return_value=Path(d)), \
                mock.patch.object(core.subprocess, "run", side_effect=subprocess.TimeoutExpired("yt", 300)):
            (Path(d) / "bin").mkdir()
            core.maybe_self_update(str(Path(d) / "bin" / "yt-dlp"))  # must not raise


if __name__ == "__main__":
    unittest.main()
