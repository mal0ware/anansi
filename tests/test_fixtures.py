"""Offline tests: the real engine and CLI against hand-written yt-dlp fixtures.

Nothing here touches the network. yt-dlp is replaced at the subprocess
boundary by tests/fakeyt.py, which answers from tests/fixtures, and
tests/netguard.py makes any real socket or subprocess call fail the test.

Run:  python -m unittest discover -s tests
"""

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "anansi" / "scripts"))
import netguard  # noqa: E402

netguard.install()

import anansi  # noqa: E402
import fakeyt  # noqa: E402
import server as core  # noqa: E402

DIV = "=" * 80

SEARCHES = {
    "rust borrow checker": "rust_borrow_checker.json",
    "qzxqv no such video phrase": "zero_results.json",
    "anything at all": "rate_limited.stderr",
}


class OfflineCase(unittest.TestCase):
    """Temp cache dir, and yt-dlp swapped for the fixture-driven fake."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fake = fakeyt.FakeYtDlp(
            searches=SEARCHES,
            extra_subs={("LongTalk001", "auto", lang): fakeyt.long_json3() for lang in ("en", "en-orig")},
            downloads=self.downloads())
        patches = [
            mock.patch.dict("os.environ", {"XDG_CACHE_HOME": str(self.root / "cache")}),
            mock.patch.object(core.subprocess, "run", self.fake.run),
            mock.patch.object(core.subprocess, "Popen", self.fake.popen),
            mock.patch.object(anansi, "ytdlp", return_value="yt-dlp"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def downloads(self) -> dict:
        return {}

    def doc(self, vid: str) -> str:
        return core.fetch_document("yt-dlp", vid)

    def transcript(self, vid: str) -> str:
        return self.doc(vid).split(DIV + "\n\n", 1)[1]

    def cli(self, *argv):
        out, errs = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(errs), \
                mock.patch.object(sys.stdin, "isatty", return_value=True):
            code = anansi.main(list(argv))
        return code, out.getvalue(), errs.getvalue()


# ─── The guard itself ───────────────────────────────────────────────────────

class NetworkIsOff(unittest.TestCase):
    def test_socket_to_youtube_fails(self):
        s = socket.socket()
        try:
            with self.assertRaises(netguard.NetworkBlocked):
                s.connect(("142.250.0.1", 443))
        finally:
            s.close()

    def test_dns_and_urllib_fail(self):
        with self.assertRaises(netguard.NetworkBlocked):
            socket.getaddrinfo("www.youtube.com", 443)
        with self.assertRaises(Exception) as cm:
            urllib.request.urlopen("https://www.youtube.com/watch?v=AutoCapsEn1", timeout=1)
        self.assertIsInstance(getattr(cm.exception, "reason", cm.exception), netguard.NetworkBlocked)

    def test_any_subprocess_fails(self):
        with self.assertRaises(netguard.NetworkBlocked):
            subprocess.run(["yt-dlp", "--version"])
        with self.assertRaises(netguard.NetworkBlocked):
            os.system("yt-dlp --version")
        with self.assertRaises(netguard.NetworkBlocked):
            os.popen("curl https://www.youtube.com")

    def test_ytdlp_bootstrap_cannot_download(self):
        # With no yt-dlp on PATH the engine tries to curl one from GitHub.
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict("os.environ", {"XDG_CACHE_HOME": d}), \
                mock.patch.object(core.shutil, "which", return_value=None):
            with self.assertRaises(netguard.NetworkBlocked):
                core.ensure_ytdlp(log=lambda *_: None)

    def test_unknown_video_is_not_faked_silently(self):
        fake = fakeyt.FakeYtDlp()
        with self.assertRaises(fakeyt.UnknownFixture):
            fake.run(["yt-dlp", "https://www.youtube.com/watch?v=NotAFixture", "--paths", "."])


# ─── Captions: json3 through fetch_document ─────────────────────────────────

class Captions(OfflineCase):
    def test_auto_captions_full_document(self):
        expected = "\n".join([
            DIV,
            "TITLE:    Rust lifetimes explained",
            "CHANNEL:  Fixture Rustacean",
            "DATE:     2026-08-05",
            "DURATION: 1:32",
            "VIEWS:    4821    LIKES: 310",
            "URL:      https://www.youtube.com/watch?v=AutoCapsEn1",
            "TAGS:     rust, borrow checker, lifetimes",
            "CHAPTERS: [0:00] Intro | [0:30] Lifetimes",
            "",
            "DESCRIPTION:",
            "A short tour of the borrow checker.",
            "",
            "0:00 Intro",
            "0:30 Lifetimes",
            DIV,
            "",
            "[0:00] hey everyone welcome back today we're looking at the borrow checker [Music] "
            "it's the part of the compiler that checks every reference you hand out",
            "",
            "[0:31] so let's talk about lifetimes a lifetime is how long a reference stays valid "
            "and a reference can't outlive its data",
            "",
            "[1:17] that's it for today thanks for watching",
            "",
        ])
        self.assertEqual(self.doc("AutoCapsEn1"), expected)

    def test_command_line_asks_for_english_json3_only(self):
        self.doc("AutoCapsEn1")
        cmd = self.fake.calls[-1]
        self.assertEqual(cmd[1], "https://www.youtube.com/watch?v=AutoCapsEn1")
        self.assertEqual(cmd[cmd.index("--sub-langs") + 1], "en,en-orig,en-US,en-GB")
        self.assertEqual(cmd[cmd.index("--sub-format") + 1], "json3")
        for flag in ("--skip-download", "--write-info-json", "--write-subs", "--write-auto-subs", "--ignore-errors"):
            self.assertIn(flag, cmd)

    def test_work_dir_is_cleaned_up(self):
        self.doc("AutoCapsEn1")
        self.assertEqual(list((core.cache_dir() / "work").iterdir()), [])

    def test_manual_beats_auto_for_regional_english(self):
        # Manual en-GB captions and YouTube's ASR "en"/"en-orig" tracks are all
        # written; the punctuated human track is the one to use.
        self.assertEqual(self.transcript("ManualGB_01"),
                         "[0:01] Right, so here's the thing: warm the pot first. "
                         "Then the water, just off the boil. Milk goes in last. Always.\n")

    def test_multiple_languages_uses_english_manual_track(self):
        t = self.transcript("MultiLang01")
        self.assertEqual(t, "[0:00] Start with a square sheet. Fold it corner to corner, twice. "
                            "- Like this? - Exactly like that.\n")
        self.assertNotIn("hoja", t)
        self.assertNotIn("正方形", t)

    def test_non_english_video_falls_back_to_auto_translation(self):
        self.assertEqual(self.transcript("SpanishOnly"),
                         "[0:00] peel the potatoes and cut them thin with onion always\n")

    def test_missing_captions_keep_metadata(self):
        for vid, title in (("NoCaptions1", "Rain on a tin roof (10 minutes, no talking)"),
                           ("FrenchOnly1", "Le pain au levain"),
                           ("SubsRateLim", "A talk whose captions were throttled")):
            with self.subTest(vid=vid):
                d = self.doc(vid)
                self.assertTrue(d.endswith(DIV + "\n\n(no transcript available)\n"))
                h = core.parse_header(d)
                self.assertEqual(h["title"], title)
                self.assertFalse(h["has_transcript"])
        self.assertNotIn("Bonjour", self.doc("FrenchOnly1"))

    def test_caption_429_exits_1_but_keeps_metadata(self):
        d = self.doc("SubsRateLim")
        self.assertIn("TITLE:    A talk whose captions were throttled", d)
        cmd = list(self.fake.calls[-1])
        cmd[cmd.index("--paths") + 1] = str(self.root)
        r = self.fake.run(cmd)
        self.assertEqual(r.returncode, 1)
        self.assertIn("HTTP Error 429", r.stderr)

    def test_minimal_metadata_header_fields_stay_empty(self):
        d = self.doc("MinimalMeta")
        self.assertIn("CHANNEL:  \nURL:      https://www.youtube.com/watch?v=MinimalMeta\n", d)
        for absent in ("DATE:", "DURATION:", "VIEWS:", "TAGS:", "CHAPTERS:", "DESCRIPTION:"):
            self.assertNotIn(absent, d)
        h = core.parse_header(d)
        self.assertEqual((h["title"], h["channel"], h["date"], h["duration"]), ("Untitled stream", "", "", ""))

    def test_unicode_transcript(self):
        self.assertEqual(
            self.transcript("Unicode_001"),
            "[0:00] Café, naïve, façade — “quoted” and ‘single’. He says: 日本語も話します。 "
            "مرحبا بالعالم emoji 🎉🔥 and a family 👨‍👩‍👧 "
            "combining é vs precomposed é after a tab"
            "\n\n[1:00:00] ♪ Fín ♪\n")

    def test_unicode_header_and_cache_roundtrip(self):
        d = self.doc("Unicode_001")
        self.assertIn("TITLE:    日本語のタイトル 🎉 / Ünïcödé: test?\n", d)
        self.assertIn("CHANNEL:  チャンネル名 ✨\n", d)
        self.assertIn("TAGS:     日本語, café, 🎉\n", d)
        self.assertIn("CHAPTERS: [0:00] はじめに | [1:00:00] Fín ✓\n", d)
        self.assertIn("👨‍👩‍👧 family emoji (ZWJ)", d)
        core.cache_write_doc("Unicode_001", d)
        self.assertEqual(core.cache_read_doc("Unicode_001"), d)

    def test_very_long_transcript(self):
        t0 = time.perf_counter()
        d = self.doc("LongTalk001")
        self.assertLess(time.perf_counter() - t0, 10)
        self.assertIn("CHAPTERS: [0:00] Cold open | [20:00] Queues | [1:00:00] Caches | "
                      "[1:30:00] Consensus | [2:00:00] Storage engines | [2:30:00] Listener questions", d)
        paras = d.split(DIV + "\n\n", 1)[1].rstrip("\n").split("\n\n")
        stamps = []
        for p in paras:
            stamp, _, text = p.partition(" ")
            self.assertRegex(stamp, r"^\[(\d+:)?\d{1,2}:\d{2}\]$")
            self.assertTrue(text)
            stamps.append(stamp)
        # Every chapter starts its own paragraph, hours included.
        for ch in ("[0:00]", "[20:00]", "[1:00:00]", "[1:30:00]", "[2:00:00]", "[2:30:00]"):
            self.assertIn(ch, stamps)

        def secs(stamp):
            parts = [int(x) for x in stamp.strip("[]").split(":")]
            return sum(v * 60 ** i for i, v in enumerate(reversed(parts)))
        gaps = [b - a for a, b in zip(map(secs, stamps), map(secs, stamps[1:]))]
        self.assertTrue(all(0 < g <= 48 for g in gaps), max(gaps))
        self.assertGreater(len(paras), 230)
        # Nothing dropped: 4500 cues of known words.
        cues = (10800 * 1000 - 240 + 2399) // 2400
        words = sum(len(fakeyt._LINES[i % 6].split()) for i in range(cues))
        self.assertEqual(sum(len(p.split()) - 1 for p in paras), words)


# ─── Errors from yt-dlp ─────────────────────────────────────────────────────

class Errors(OfflineCase):
    def test_reasons(self):
        cases = {
            "PrivateVid1": "video unavailable",
            "RemovedVid1": "video unavailable",
            "AgeGated001": "video unavailable (age-restricted)",
            "BotCheck001": "YouTube wants a sign-in check (bot detection) — try another network",
        }
        for vid, reason in cases.items():
            with self.subTest(vid=vid):
                with self.assertRaises(RuntimeError) as cm:
                    self.doc(vid)
                self.assertEqual(str(cm.exception), reason)


# ─── CLI: fetch ─────────────────────────────────────────────────────────────

class CliFetch(OfflineCase):
    def test_mixed_batch_summary(self):
        code, out, errs = self.cli(
            "fetch",
            "https://www.youtube.com/watch?v=AutoCapsEn1 youtu.be/NoCaptions1 "
            "https://youtu.be/PrivateVid1 https://www.youtube.com/watch?v=RemovedVid1&t=3 "
            "youtube.com/shorts/AgeGated001 https://www.youtube.com/live/BotCheck001")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "✓ Rust lifetimes explained — Fixture Rustacean [1:32]")
        self.assertEqual(lines[1], "  " + str(core.cache_dir() / "AutoCapsEn1.txt"))
        self.assertEqual(lines[2], "✓ Rain on a tin roof (10 minutes, no talking) — Fixture Ambience [10:00]"
                                   "  (no transcript — metadata only)")
        self.assertEqual(lines[4:], [
            "✗ https://www.youtube.com/watch?v=PrivateVid1: video unavailable",
            "✗ https://www.youtube.com/watch?v=RemovedVid1: video unavailable",
            "✗ https://www.youtube.com/watch?v=AgeGated001: video unavailable (age-restricted)",
            "✗ https://www.youtube.com/watch?v=BotCheck001: "
            "YouTube wants a sign-in check (bot detection) — try another network",
        ])
        self.assertIn("anansi: 2/6 fetched", errs)

    def test_all_failed(self):
        code, out, errs = self.cli("fetch", "youtu.be/PrivateVid1")
        self.assertEqual(code, 1)
        self.assertIn("anansi: 0/1 fetched", errs)

    def test_cache_serves_second_fetch(self):
        self.cli("fetch", "youtu.be/AutoCapsEn1")
        code, _, _ = self.cli("fetch", "--json", "youtu.be/AutoCapsEn1")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.fake.calls), 1)

    def test_json_summary(self):
        code, out, _ = self.cli("fetch", "--json", "youtu.be/MinimalMeta youtu.be/PrivateVid1")
        self.assertEqual(code, 0)
        rows = json.loads(out)
        self.assertEqual(rows[0]["channel"], "")
        self.assertEqual((rows[0]["title"], rows[0]["status"], rows[0]["cached"]), ("Untitled stream", "ok", False))
        self.assertEqual(rows[1], {"id": "PrivateVid1", "status": "error", "error": "video unavailable"})

    def test_minimal_metadata_summary_line(self):
        _, out, _ = self.cli("fetch", "youtu.be/MinimalMeta")
        self.assertEqual(out.splitlines()[0], "✓ Untitled stream —  []  (no transcript — metadata only)")

    def test_out_folder_with_unicode_title(self):
        outdir = self.root / "notes"
        code, out, _ = self.cli("fetch", "youtu.be/Unicode_001", "--out", str(outdir))
        self.assertEqual(code, 0)
        written = outdir / "日本語のタイトル 🎉 _ Ünïcödé_ test_ [Unicode_001].txt"
        self.assertTrue(written.is_file(), list(outdir.iterdir()))
        self.assertIn("日本語も話します。", written.read_text(encoding="utf-8"))
        self.assertIn(str(written), out)

    def test_stdout_merges_documents_in_link_order(self):
        code, out, errs = self.cli("fetch", "--stdout", "youtu.be/MultiLang01 youtu.be/AutoCapsEn1 youtu.be/RemovedVid1")
        self.assertEqual(code, 0)
        self.assertEqual(out, self.doc("MultiLang01") + "\n" + self.doc("AutoCapsEn1"))
        self.assertIn("✗ RemovedVid1: video unavailable", errs)

    def test_clipboard_gets_merged_documents(self):
        with mock.patch.object(anansi, "copy_to_clipboard", return_value=True) as clip:
            self.cli("fetch", "--clipboard", "youtu.be/SpanishOnly youtu.be/NoCaptions1")
        self.assertEqual(clip.call_args[0][0], self.doc("SpanishOnly") + "\n" + self.doc("NoCaptions1"))

    def test_links_from_file(self):
        links = self.root / "links.txt"
        links.write_text("notes from chat:\n- https://youtu.be/AutoCapsEn1 (rust)\n"
                         "- https://www.youtube.com/watch?v=AutoCapsEn1 again\n", encoding="utf-8")
        code, out, _ = self.cli("fetch", "--file", str(links))
        self.assertEqual(code, 0)
        self.assertEqual(out.count("✓"), 1)


# ─── CLI: search ────────────────────────────────────────────────────────────

class CliSearch(OfflineCase):
    def test_results(self):
        code, out, _ = self.cli("search", "rust borrow checker")
        self.assertEqual(code, 0)
        self.assertEqual(out, "\n".join([
            "1. Rust lifetimes explained — Fixture Rustacean · 1:32 · 4,821 views",
            "   https://www.youtube.com/watch?v=AutoCapsEn1",
            "2. LIVE: fighting the borrow checker for 8 hours — Fixture Streams",
            "   https://www.youtube.com/watch?v=LiveRust001",
            "3. the borrow checker in 40 seconds #shorts — Fixture Shorts · 0:42 · 1,000,000 views",
            "   https://www.youtube.com/watch?v=ShortRust01",
            "4. Rust 借用チェッカー入門 🦀 — ラスト勉強会 · 1:02:05 · 1,234,567 views",
            "   https://www.youtube.com/watch?v=Unicode_001",
            "5. Three-hour systems design marathon — Fixture Podcast · 3:00:00 · 98,765 views",
            "   https://www.youtube.com/watch?v=LongTalk001",
            ""]))
        cmd = self.fake.calls[-1]
        self.assertEqual(cmd[1:], ["ytsearch5:rust borrow checker", "-J", "--flat-playlist", "--no-warnings"])
        self.assertEqual(self.fake.run_kwargs[-1].get("encoding"), "utf-8")

    def test_json_and_count(self):
        code, out, _ = self.cli("search", "rust borrow checker", "-n", "2", "--json")
        self.assertEqual(code, 0)
        rows = json.loads(out)
        self.assertEqual([r["id"] for r in rows], ["AutoCapsEn1", "LiveRust001"])
        self.assertEqual(rows[1], {"id": "LiveRust001", "url": "https://www.youtube.com/watch?v=LiveRust001",
                                   "title": "LIVE: fighting the borrow checker for 8 hours",
                                   "channel": "Fixture Streams", "duration": "", "views": None})

    def test_zero_results(self):
        code, out, errs = self.cli("search", "qzxqv no such video phrase")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("no results for 'qzxqv no such video phrase'", errs)

    def test_rate_limited(self):
        code, out, errs = self.cli("search", "anything at all")
        self.assertEqual(code, 1)
        self.assertIn("rate-limited by YouTube (429)", errs)


# ─── Downloads ──────────────────────────────────────────────────────────────

def _which(have_ffmpeg: bool):
    return lambda name: "/usr/bin/ffmpeg" if (name == "ffmpeg" and have_ffmpeg) else None


class Downloads(OfflineCase):
    def downloads(self):
        return {
            ("AutoCapsEn1", "video"): ["AutoCapsEn1.video.stdout"],
            ("AutoCapsEn1", "audio"): ["AutoCapsEn1.audio.stdout"],
            ("Unicode_001", "audio"): ["Unicode_001.audio.stdout"],
            ("ManualGB_01", "video"): ["forbidden_403.stderr", "AutoCapsEn1.video.stdout"],
            ("MultiLang01", "video"): ["forbidden_403.stderr"] * 3,
            ("SpanishOnly", "video"): ["format_unavailable.stderr"],
            ("PrivateVid1", "audio"): ["private_video.stderr"],
        }

    def test_merged_video_progress_stages(self):
        seen = []
        with mock.patch.object(core.shutil, "which", _which(True)):
            path = core.download_media("yt-dlp", "AutoCapsEn1", "video", self.root,
                                       on_progress=lambda pct, stage: seen.append((pct, stage)))
        self.assertEqual(path, self.root / "Rust lifetimes explained [AutoCapsEn1].mp4")
        self.assertTrue(path.is_file())
        self.assertEqual(seen, [(0.0, "video"), (10.4, "video"), (37.9, "video"), (71.2, "video"),
                                (100.0, "video"), (0.0, "audio"), (55.0, "audio"), (100.0, "audio"),
                                (100.0, "merging")])
        cmd = self.fake.calls[-1]
        self.assertEqual(cmd[cmd.index("--format") + 1], core.FORMAT_MERGED)
        self.assertEqual(cmd[cmd.index("--merge-output-format") + 1], "mp4")

    def test_cli_audio_with_unicode_title(self):
        with mock.patch.object(core.shutil, "which", _which(False)):
            code, out, errs = self.cli("download", "youtu.be/Unicode_001", "youtu.be/AutoCapsEn1",
                                       "--audio", "--out", str(self.root))
        self.assertEqual(code, 0)
        files = out.splitlines()
        self.assertEqual([Path(f).name for f in files],
                         ["日本語のタイトル 🎉 ⧸ Ünïcödé： test？ [Unicode_001].m4a",
                          "Rust lifetimes explained [AutoCapsEn1].m4a"])
        self.assertTrue(all(Path(f).is_file() for f in files))
        self.assertIn("Unicode_001 audio 100%", errs)
        self.assertNotIn("ffmpeg not found", errs)  # audio never needs it

    def test_403_retried_then_succeeds(self):
        with mock.patch.object(core.shutil, "which", _which(True)):
            path = core.download_media("yt-dlp", "ManualGB_01", "video", self.root)
        self.assertTrue(path.is_file())
        self.assertEqual(len(self.fake.calls), 2)

    def test_403_gives_up_after_three(self):
        with mock.patch.object(core.shutil, "which", _which(True)), \
                self.assertRaisesRegex(RuntimeError, r"refused the stream \(403\)"):
            core.download_media("yt-dlp", "MultiLang01", "video", self.root)
        self.assertEqual(len(self.fake.calls), 3)

    def test_video_without_ffmpeg(self):
        with mock.patch.object(core.shutil, "which", _which(False)):
            code, out, errs = self.cli("download", "youtu.be/SpanishOnly", "--out", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("video needs ffmpeg", out)
        self.assertIn("ffmpeg not found", errs)
        cmd = self.fake.calls[-1]
        self.assertEqual(cmd[cmd.index("--format") + 1], core.FORMAT_SINGLE)

    def test_private_video(self):
        with mock.patch.object(core.shutil, "which", _which(False)):
            code, out, _ = self.cli("download", "youtu.be/PrivateVid1", "--audio", "--out", str(self.root))
        self.assertEqual(code, 1)
        self.assertEqual(out, "✗ https://www.youtube.com/watch?v=PrivateVid1: video unavailable\n")


class OldEncoding(unittest.TestCase):
    """yt-dlp on Windows writes to a pipe in the older Windows encoding."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        fake = fakeyt.OldEncodingYtDlp()
        for p in (mock.patch.dict("os.environ", {"XDG_CACHE_HOME": folder.name}),
                  mock.patch.object(core.subprocess, "Popen", fake.popen),
                  mock.patch.object(core.subprocess, "run", fake.run)):
            p.start()
            self.addCleanup(p.stop)

    def test_a_download_with_an_accented_title_is_found(self):
        path = core.download_media("yt-dlp", "abcdefghijk", "audio", self.root)
        self.assertEqual(path.name, fakeyt.OldEncodingYtDlp.NAME)

    def test_an_odd_byte_in_the_error_does_not_hide_the_reason(self):
        with self.assertRaisesRegex(RuntimeError, "bot"):
            core.fetch_document("yt-dlp", "abcdefghijk")


# ─── Web UI engine (App) ────────────────────────────────────────────────────

class WebApp(OfflineCase):
    def test_queue_fetches_and_reports(self):
        app = core.App("yt-dlp")
        self.addCleanup(app.dl_pool.shutdown)
        app.queue_videos(core.extract_video_ids("youtu.be/AutoCapsEn1 youtu.be/PrivateVid1 youtu.be/MinimalMeta"))
        app.meta_pool.shutdown(wait=True)
        snap = app.snapshot(["AutoCapsEn1", "PrivateVid1", "MinimalMeta"])
        a, p, m = snap["videos"]
        self.assertEqual((a["status"], a["title"], a["channel"], a["duration"], a["has_transcript"]),
                         ("done", "Rust lifetimes explained", "Fixture Rustacean", "1:32", True))
        self.assertEqual((p["status"], p["error"]), ("error", "video unavailable"))
        self.assertEqual((m["status"], m["channel"], m["has_transcript"]), ("done", "", False))
        self.assertTrue((core.cache_dir() / "AutoCapsEn1.txt").is_file())


if __name__ == "__main__":
    unittest.main()
