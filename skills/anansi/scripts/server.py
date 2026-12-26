#!/usr/bin/env python3
"""anansi engine + local web UI.

Standard library only: no pip install, no compiler. Drives yt-dlp to fetch
YouTube metadata, transcripts, video and audio, caches transcript documents
in ~/.cache/anansi, and serves index.html on http://localhost:8765.

The CLI (anansi.py) imports the pure logic and the fetch/download functions
from here; run the web UI with `anansi web` or directly: python3 server.py
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import browsers

DEFAULT_PORT = 8765
CACHE_TTL_DAYS = 7
MEDIA_TTL_HOURS = 24
WORKERS = 4
WEB_DIR = Path(__file__).resolve().parent

# H.264 first: AV1/VP9 mp4s won't play in QuickTime on older Macs or in
# many Windows players. H.264 tops out at 1080p, which is fine for most uses.
FORMAT_MERGED = ("bestvideo[ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]"
                 "/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best")
FORMAT_SINGLE = "best[ext=mp4]/best"
FORMAT_AUDIO = "bestaudio[ext=m4a]/bestaudio"  # no ffmpeg needed

# Only YouTube hosts count: /live/ or /embed/ on another site is not a video.
# The web page sends ids as a lone "v=<id>", so that form counts on its own.
# The parameters before v= are capped at 2000 characters: without a cap, text
# that repeats "youtube.com/watch?" takes quadratic time.
ID_RE = re.compile(
    r"(?:(?<!\S)v=(?=[\w-]{11}(?![\w-]))"
    r"|(?<![\w-])(?:youtu\.be/"
    r"|youtube(?:-nocookie)?\.com/(?:watch\?(?:[^\s#]{0,2000}&)?v=|embed/|shorts/|live/)))"
    r"([A-Za-z0-9_-]{11})")
VALID_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
# Original English tracks only: "en.*" also matches dozens of
# auto-translations (en-de, ...), each a request that can 429.
SUB_LANGS = ("en", "en-orig", "en-US", "en-GB")
PROGRESS_RE = re.compile(r"^PROG\s+([\d.]+)%")
DIV = "=" * 80


# ─── Pure logic ─────────────────────────────────────────────────────────────

def extract_video_ids(text: str) -> list[str]:
    """Every YouTube video id in arbitrary text, deduped, first-seen order."""
    seen: dict[str, None] = {}
    for m in ID_RE.finditer(text):
        seen.setdefault(m.group(1), None)
    return list(seen)


def parse_json3_cues(doc: dict) -> list[tuple[float, str]]:
    """yt-dlp json3 subtitles -> [(start_s, text)], dropping empty cues and
    consecutive duplicates (auto-caption rolling windows)."""
    cues: list[tuple[float, str]] = []
    for ev in doc.get("events") or []:
        segs, start = ev.get("segs"), ev.get("tStartMs")
        if not isinstance(segs, list) or not isinstance(start, (int, float)):
            continue
        raw = "".join(s.get("utf8", "") for s in segs if isinstance(s.get("utf8"), str))
        # \s is Unicode-aware: hand-made captions pad with non-breaking spaces.
        text = re.sub(r"\s+", " ", raw).strip()
        if not text or (cues and cues[-1][1] == text):
            continue
        cues.append((start / 1000.0, text))
    return cues


def format_timestamp(seconds: float) -> str:
    s = int(seconds)
    h, m, sec = s // 3600, (s % 3600) // 60, s % 60
    return f"[{h}:{m:02d}:{sec:02d}]" if h else f"[{m}:{sec:02d}]"


def format_duration(s: int) -> str:
    h, m, sec = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def render_transcript(cues, chapters, paragraph_interval_s: float = 45.0) -> str:
    """Cues joined into paragraphs; a new timestamped paragraph starts at each
    chapter boundary and every paragraph_interval_s seconds of speech."""
    out: list[str] = []
    next_ch, para_start, first = 0, 0.0, True
    for start, text in cues:
        brk = first or (start - para_start >= paragraph_interval_s)
        while next_ch < len(chapters) and start >= chapters[next_ch][0] - 0.001:
            if not first:
                brk = True
            next_ch += 1
        if brk:
            if not first:
                out.append("\n\n")
            out.append(format_timestamp(start) + " ")
            para_start, first = start, False
        else:
            out.append(" ")
        out.append(text)
    return "".join(out)


def _s(info: dict, k: str) -> str:
    v = info.get(k)
    return v if isinstance(v, str) else ""


def _i(info: dict, k: str, default: int) -> int:
    v = info.get(k)
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def info_chapters(info: dict) -> list[tuple[float, str]]:
    return [(float(c.get("start_time") or 0.0), _s(c, "title"))
            for c in info.get("chapters") or [] if isinstance(c, dict)]


def compose_document(info: dict, transcript_text: str) -> str:
    """The per-video text document: metadata header, then the transcript."""
    vid = _s(info, "id")
    lines = [DIV, f"TITLE:    {_s(info, 'title')}",
             f"CHANNEL:  {_s(info, 'channel') or _s(info, 'uploader')}"]
    d = _s(info, "upload_date")
    if len(d) == 8:
        lines.append(f"DATE:     {d[:4]}-{d[4:6]}-{d[6:]}")
    dur = _i(info, "duration", 0)
    if dur > 0:
        lines.append(f"DURATION: {format_duration(dur)}")
    views, likes = _i(info, "view_count", -1), _i(info, "like_count", -1)
    if views >= 0:
        lines.append(f"VIEWS:    {views}" + (f"    LIKES: {likes}" if likes >= 0 else ""))
    lines.append(f"URL:      https://www.youtube.com/watch?v={vid}")
    tags = [t for t in info.get("tags") or [] if isinstance(t, str)]
    if tags:
        lines.append("TAGS:     " + ", ".join(tags))
    chapters = info_chapters(info)
    if chapters:
        lines.append("CHAPTERS: " + " | ".join(f"{format_timestamp(t)} {n}" for t, n in chapters))
    desc = _s(info, "description")
    if desc:
        lines += ["", "DESCRIPTION:", desc]
    lines += [DIV, ""]
    doc = "\n".join(lines) + "\n" + (transcript_text or "(no transcript available)") + "\n"
    return doc.encode("utf-8", "replace").decode("utf-8")  # a title can hold half an emoji


def parse_header(document: str) -> dict:
    """Pull the display fields back out of a composed document (cache hits)."""
    head = document.split(DIV + "\n\n", 1)[0]
    fields = {}
    for key in ("TITLE", "CHANNEL", "DATE", "DURATION"):
        # [ \t]* not \s+: an empty field must not swallow the next line.
        m = re.search(rf"^{key}:[ \t]*(.*)$", head, re.M)
        fields[key.lower()] = m.group(1) if m else ""
    fields["has_transcript"] = not document.rstrip("\n").endswith("(no transcript available)")
    return fields


# yt-dlp's words when it is the computer that refuses, on its own error lines only: a warning can say them too.
FILE_REFUSED = re.compile(r"^ERROR:.*(unable to (open for writing|write data|rename file)"
                          r"|\[Errno (13|30)\]|\[WinError (5|32)\])", re.I | re.M)


def classify_stderr(e: str) -> str:
    if "No space left on device" in e:
        return "the disk is full. Free some space and try again"
    if FILE_REFUSED.search(e):
        return ("the file can't be written. Another program may have it open, or this account may not write in "
                "that folder. Try again, or choose another folder")
    if "HTTP Error 429" in e or "Too Many Requests" in e:
        return "rate-limited by YouTube (429) — switch network or wait"
    if "HTTP Error 403" in e:
        return "YouTube refused the stream (403) — usually temporary; try again in a minute"
    if "Sign in to confirm your age" in e:
        return "video unavailable (age-restricted)"
    if "Sign in to confirm" in e:
        return "YouTube wants a sign-in check (bot detection) — try another network"
    for s in ("Private video", "Video unavailable", "This video is unavailable",
              "members-only", "removed by the uploader", "is not a valid URL",
              "Unsupported URL", "not available in your country"):
        if s in e:
            return "video unavailable"
    last = [ln for ln in e.strip().splitlines() if ln.strip()]
    return ("network error: " + last[-1][:200]) if last else "network error"


# ─── Paths, cache, yt-dlp bootstrap ─────────────────────────────────────────

def cache_dir() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "anansi"


def cache_read_doc(vid: str) -> str | None:
    p = cache_dir() / f"{vid}.txt"
    try:
        if time.time() - p.stat().st_mtime > CACHE_TTL_DAYS * 86400:
            p.unlink(missing_ok=True)
            return None
        doc = p.read_text(encoding="utf-8")
    except OSError:
        return None
    return doc if "TITLE:    " in doc else None  # v1-format entries are refetched


def cache_write_doc(vid: str, doc: str) -> None:
    try:
        cache_dir().mkdir(parents=True, exist_ok=True)
        tmp = cache_dir() / f".{vid}.txt.tmp"
        tmp.write_text(doc, encoding="utf-8")
        tmp.replace(cache_dir() / f"{vid}.txt")
    except OSError:
        pass


def install_hint(tool: str) -> str:
    """How to install a helper program on this system."""
    if sys.platform == "darwin":
        return f"brew install {tool}"
    if sys.platform.startswith("win"):
        ids = {"yt-dlp": "yt-dlp.yt-dlp", "ffmpeg": "Gyan.FFmpeg", "deno": "DenoLand.Deno"}
        return f"winget install {ids[tool]}"
    return f"install {tool} with your package manager"


def saved_path() -> list[str]:
    """Windows: the PATH a program started now would get."""
    import winreg
    folders = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                # Not os.path.expandvars: it stops expanding after an apostrophe.
                folders += winreg.ExpandEnvironmentStrings(winreg.QueryValueEx(k, "Path")[0]).split(os.pathsep)
        except (OSError, TypeError):  # no such value, or not text
            pass
    return [f for f in folders if f]


def find_program(name: str) -> str | None:
    """shutil.which, but on Windows also finds what was installed since this
    program (or its terminal) started: those keep the PATH they began with."""
    found = shutil.which(name)
    if found or not sys.platform.startswith("win"):
        return found
    have = os.environ.get("PATH", "").split(os.pathsep)
    new = [f for f in saved_path() if f not in have]
    if new:
        os.environ["PATH"] = os.pathsep.join([f for f in have if f] + new)  # yt-dlp looks for ffmpeg there too
    return shutil.which(name)


def plain_error(e: Exception) -> str:
    """Any error as a sentence, without Python's or the system's codes."""
    if isinstance(e, OSError):
        if e.errno == errno.ENOSPC:
            return "the disk is full. Free some space and try again"
        return "the computer refused something anansi needs: " + (e.strerror or str(e)) + (
            f" ({e.filename})" if e.filename else "")
    if isinstance(e, (RuntimeError, LookupError)):  # written for people
        return str(e)
    return f"anansi itself failed ({type(e).__name__}: {e}). Try again, and report it if it stays"


class YtdlpGone(RuntimeError):
    """yt-dlp was there when anansi started and is not any more."""


def cannot_start(ytdlp: str) -> str:
    if Path(ytdlp).parent == cache_dir() / "bin":
        return f"yt-dlp won't start. Delete {ytdlp} and try again; anansi downloads a new copy"
    return f"yt-dlp won't start ({ytdlp}). Remove it, install it again and try again: {install_hint('yt-dlp')}"


def ytdlp_error(ytdlp: str, e: OSError) -> RuntimeError:
    return (YtdlpGone if isinstance(e, FileNotFoundError) else RuntimeError)(cannot_start(ytdlp))


def make_folder(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        file = next((p for p in (path, *path.parents) if os.path.isfile(p)), None)
        ours = cache_dir() in (path, *path.parents)  # a folder the user never chose
        if e.errno == errno.ENOSPC:
            why = "the disk is full. Free some space and try again."
        elif file:
            why = f"{file} is a file, not a folder. " + ("Rename or delete it." if ours else "Choose another folder.")
        else:
            why = "the folder can't be made there. " + ("Check that you may write there." if ours else "Choose another folder.")
        raise RuntimeError(f"can't save into {path}: {why}") from None


def ytdlp_asset() -> str:
    if sys.platform == "darwin":
        return "yt-dlp_macos"
    if sys.platform.startswith("win"):
        return "yt-dlp.exe"
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "yt-dlp_linux"
    if machine in ("aarch64", "arm64"):
        return "yt-dlp_linux_aarch64"
    return "yt-dlp"  # no build for this processor: the one that runs on the installed Python


def ensure_ytdlp(log=print) -> str:
    """Prefer yt-dlp on PATH (e.g. brew), else the ~/.cache/anansi/bin copy,
    downloading the standalone build with curl on first run."""
    on_path = find_program("yt-dlp")
    if on_path:
        return on_path
    local = cache_dir() / "bin" / ("yt-dlp.exe" if sys.platform.startswith("win") else "yt-dlp")
    if local.is_file():
        return str(local)
    make_folder(local.parent)
    url = f"https://github.com/yt-dlp/yt-dlp/releases/latest/download/{ytdlp_asset()}"
    log(f"yt-dlp not found — downloading {url}")
    tmp = local.with_suffix(".part")
    # curl rather than urllib: python.org builds on macOS often lack CA certs.
    try:
        r = subprocess.run(["curl", "-fsSL", "--retry", "2", "-o", str(tmp), url])
    except OSError:
        raise RuntimeError("anansi downloads yt-dlp with curl, and curl is not on this computer. "
                           f"Get yt-dlp yourself instead: {install_hint('yt-dlp')}") from None
    if r.returncode != 0 or not tmp.is_file() or tmp.stat().st_size < 1_000_000:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("could not download yt-dlp (no network?). "
                           f"Install it yourself: {install_hint('yt-dlp')}")
    try:
        tmp.chmod(0o755)
        tmp.replace(local)
    except OSError:
        raise RuntimeError(f"can't put the new yt-dlp in {local.parent}: another program may hold it, such as "
                           "a virus scanner. Try again in a minute.") from None
    (local.parent / ".last-update-check").touch()
    return str(local)


def maybe_self_update(ytdlp: str) -> None:
    """Daily `yt-dlp -U` for our own copy (a brew install updates via brew)."""
    if Path(ytdlp).parent != cache_dir() / "bin":
        return
    stamp = cache_dir() / "bin" / ".last-update-check"
    try:
        if time.time() - stamp.stat().st_mtime < 86400:
            return
    except OSError:
        pass
    try:
        subprocess.run([ytdlp, "-U"], capture_output=True, timeout=300)
    except (OSError, subprocess.SubprocessError):
        pass  # the copy we have still works; tomorrow tries again
    stamp.touch()


def clean_old_media(media_root: Path) -> None:
    cutoff = time.time() - MEDIA_TTL_HOURS * 3600
    for p in media_root.rglob("*"):
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink()
        except OSError:
            pass


# ─── Fetch & download ───────────────────────────────────────────────────────

# On Windows yt-dlp writes to a pipe in the older Windows encoding and drops the
# letters that do not fit, so a path it prints may not be the file it saved.
UTF8 = ("--encoding", "utf-8")


def fetch_document(ytdlp: str, vid: str) -> str:
    """Fetch one video's metadata + English subtitles and compose its document.
    Raises RuntimeError with a human-readable reason on failure."""
    work_root = cache_dir() / "work"
    make_folder(work_root)
    workdir = Path(tempfile.mkdtemp(prefix=f"{vid}-", dir=work_root))
    try:
        cmd = [ytdlp, f"https://www.youtube.com/watch?v={vid}", *UTF8,
               "--no-playlist", "--no-progress", "--no-warnings", "--skip-download",
               "--write-info-json", "--write-subs", "--write-auto-subs",
               "--sub-langs", ",".join(SUB_LANGS), "--sub-format", "json3",
               # A failed subtitle fetch must not cost us the metadata.
               "--ignore-errors",
               "--paths", str(workdir), "--output", "%(id)s.%(ext)s"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=180)
        except subprocess.TimeoutExpired:
            raise RuntimeError("timed out") from None
        except OSError as e:
            raise ytdlp_error(ytdlp, e) from None
        info_path = workdir / f"{vid}.info.json"
        if not info_path.is_file():
            raise RuntimeError(classify_stderr(r.stderr))
        info = json.loads(info_path.read_text(encoding="utf-8"))
        # Human captions (info["subtitles"]) beat YouTube's speech recognition
        # (info["automatic_captions"]): a manual en-GB track must win over
        # the ASR "en" track that is written next to it.
        manual = info.get("subtitles") if isinstance(info.get("subtitles"), dict) else {}

        def rank(p: Path):
            lang = p.name[len(vid) + 1:-len(".json3")]
            order = SUB_LANGS.index(lang) if lang in SUB_LANGS else len(SUB_LANGS)
            return (lang not in manual, order, p.name)
        subs = sorted(workdir.glob(f"{vid}.*.json3"), key=rank)
        text = ""
        if subs:
            try:
                cues = parse_json3_cues(json.loads(subs[0].read_text(encoding="utf-8")))
                text = render_transcript(cues, info_chapters(info))
            except (OSError, ValueError):
                text = ""
        return compose_document(info, text)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


DOWNLOAD_ATTEMPTS = 3


def download_media(ytdlp: str, vid: str, kind: str, outdir: Path, on_progress=None) -> Path:
    """Download one video's "video" (mp4) or "audio" (m4a) into outdir and
    return the file path. on_progress(percent, stage) is called as it goes.
    Raises RuntimeError with a human-readable reason on failure."""
    report = on_progress or (lambda pct, stage: None)
    make_folder(outdir)
    ffmpeg = find_program("ffmpeg") is not None
    for _ in range(DOWNLOAD_ATTEMPTS):
        path, err = _download_once(ytdlp, vid, kind, outdir, ffmpeg, report)
        if path:
            return path
        # YouTube sometimes revokes a stream URL mid-download (403). A fresh
        # run gets new URLs and resumes the .part file, so retry; other
        # failures (private, removed, 429) won't change on a retry.
        if "HTTP Error 403" not in err:
            break
    msg = classify_stderr(err)
    if kind == "video" and not ffmpeg and "Requested format is not available" in err:
        # YouTube mostly serves separate video/audio streams now; joining
        # them needs ffmpeg.
        msg = f"video needs ffmpeg — {install_hint('ffmpeg')}. No restart needed"
    raise RuntimeError(msg)


def _download_once(ytdlp: str, vid: str, kind: str, outdir: Path, ffmpeg: bool, report):
    """One yt-dlp run: (path, "") on success, (None, stderr) on failure."""
    if kind == "audio":
        fmt = FORMAT_AUDIO
    else:
        fmt = FORMAT_MERGED if ffmpeg else FORMAT_SINGLE
    cmd = [ytdlp, f"https://www.youtube.com/watch?v={vid}", *UTF8,
           "--no-playlist", "--no-warnings", "--newline", "--progress",
           "--progress-template", "download:PROG %(progress._percent_str)s",
           "--windows-filenames", "--format", fmt,
           "--paths", str(outdir), "--output", "%(title)s [%(id)s].%(ext)s",
           "--print", "after_move:FILE %(filepath)s", "--no-simulate"]
    if kind == "video" and ffmpeg:
        cmd += ["--merge-output-format", "mp4"]
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        raise ytdlp_error(ytdlp, e) from None
    err_chunks: list[str] = []
    t = threading.Thread(target=lambda: err_chunks.append(p.stderr.read()), daemon=True)
    t.start()
    path, stream, last = "", 1, 0.0
    for line in p.stdout:
        line = line.strip()
        m = PROGRESS_RE.match(line)
        if m:
            pct = float(m.group(1))
            if pct + 30 < last:  # second stream (audio) of a merged download
                stream += 1
            last = pct
            report(pct, ("audio" if stream > 1 else kind) if kind == "video" else "audio")
            if pct >= 100 and kind == "video" and ffmpeg and stream > 1:
                report(pct, "merging")
        elif line.startswith("FILE "):
            path = line[5:]
    p.wait()
    t.join(timeout=5)
    if p.returncode == 0 and path and Path(path).is_file():
        return Path(path), ""
    return None, "".join(err_chunks)


# ─── Jobs ───────────────────────────────────────────────────────────────────

class App:
    def __init__(self, ytdlp: str):
        self.ytdlp = ytdlp
        self.ytdlp_lock = threading.Lock()
        self.lock = threading.Lock()
        self.videos: dict[str, dict] = {}
        self.downloads: dict[str, dict] = {}  # key "<id>:<kind>"
        self.meta_pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="meta")
        self.dl_pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="dl")
        self.media_root = cache_dir() / "media"
        make_folder(self.media_root)
        clean_old_media(self.media_root)

    @property
    def has_ffmpeg(self) -> bool:
        # Checked live so `brew install ffmpeg` takes effect without a restart.
        return find_program("ffmpeg") is not None

    def with_ytdlp(self, work):
        """work(path to yt-dlp). If yt-dlp has gone since the start, find or
        download it again and go on, so nobody has to restart the server."""
        used = self.ytdlp
        try:
            return work(used)
        except YtdlpGone:
            with self.ytdlp_lock:
                if self.ytdlp == used:
                    self.ytdlp = ensure_ytdlp()
            return work(self.ytdlp)

    # transcripts ------------------------------------------------------------

    def queue_videos(self, ids: list[str], refresh: bool = False) -> None:
        with self.lock:
            for vid in ids:
                cur = self.videos.get(vid)
                if cur and not refresh and cur["status"] in ("queued", "fetching", "done"):
                    continue
                self.videos[vid] = {"id": vid, "status": "queued"}
                self.meta_pool.submit(self._fetch, vid, refresh)

    def _set(self, vid: str, **kw) -> None:
        with self.lock:
            self.videos[vid].update(kw)

    def _fetch(self, vid: str, refresh: bool) -> None:
        try:
            doc = None if refresh else cache_read_doc(vid)
            if doc is None:
                self._set(vid, status="fetching")
                doc = self.with_ytdlp(lambda yt: fetch_document(yt, vid))
                cache_write_doc(vid, doc)
            self._set(vid, status="done", document=doc, **parse_header(doc))
        except Exception as e:  # noqa: BLE001 — a job always ends, and the page shows how
            self._set(vid, status="error", error=plain_error(e))

    # downloads --------------------------------------------------------------

    def queue_download(self, vid: str, kind: str) -> dict:
        key = f"{vid}:{kind}"
        with self.lock:
            cur = self.downloads.get(key)
            if cur and (cur["status"] in ("queued", "downloading")
                        or (cur["status"] == "done" and Path(cur["path"]).is_file())):
                return dict(cur)
            self.downloads[key] = {"id": vid, "kind": kind, "status": "queued",
                                   "progress": 0.0, "stage": ""}
            self.dl_pool.submit(self._download, vid, kind)
            return dict(self.downloads[key])

    def _dl_set(self, key: str, **kw) -> None:
        with self.lock:
            self.downloads[key].update(kw)

    def _download(self, vid: str, kind: str) -> None:
        key = f"{vid}:{kind}"
        self._dl_set(key, status="downloading", stage="starting")
        try:
            path = self.with_ytdlp(lambda yt: download_media(
                yt, vid, kind, self.media_root / kind,
                on_progress=lambda pct, stage: self._dl_set(key, progress=pct, stage=stage)))
            self._dl_set(key, status="done", progress=100.0, stage="done", path=str(path),
                         filename=path.name, size=path.stat().st_size)
        except Exception as e:  # noqa: BLE001 — a job always ends, and the page shows how
            self._dl_set(key, status="error", error=plain_error(e))

    # views ------------------------------------------------------------------

    def snapshot(self, ids: list[str]) -> dict:
        with self.lock:
            vids = [dict(self.videos.get(v, {"id": v, "status": "unknown"})) for v in ids]
            dls = {k: {kk: vv for kk, vv in d.items() if kk != "path"}
                   for k, d in self.downloads.items() if d["id"] in ids}
        return {"videos": vids, "downloads": dls}


# ─── HTTP ───────────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    app: App
    port: int
    server_version = "anansi-web"

    def log_message(self, fmt, *args):  # quiet: the terminal stays readable
        pass

    def _host_ok(self) -> bool:
        # Bound to 127.0.0.1, but also reject foreign Host/Origin headers so a
        # random website can't drive this server via DNS rebinding or CSRF.
        allowed = {f"localhost:{self.port}", f"127.0.0.1:{self.port}"}
        if self.headers.get("Host", "") not in allowed:
            return False
        origin = self.headers.get("Origin")
        return origin is None or urlparse(origin).netloc in allowed

    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            return {}
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return {}

    def do_GET(self):
        if not self._host_ok():
            return self.send_error(403)
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            body = (WEB_DIR / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/status":
            ids = [i for i in q.get("ids", [""])[0].split(",") if VALID_ID.match(i)]
            snap = self.app.snapshot(ids)
            snap["ffmpeg"] = self.app.has_ffmpeg
            snap["ffmpeg_hint"] = install_hint("ffmpeg")
            self._json(snap)
        elif u.path == "/api/file":
            self._send_file(q.get("id", [""])[0], q.get("kind", [""])[0])
        else:
            self.send_error(404)

    def do_POST(self):
        if not self._host_ok():
            return self.send_error(403)
        u = urlparse(self.path)
        b = self._body()
        if u.path == "/api/videos":
            ids = extract_video_ids(str(b.get("text", "")))
            self.app.queue_videos(ids, refresh=bool(b.get("refresh")))
            self._json({"ids": ids})
        elif u.path == "/api/tabs":
            browser = str(b.get("browser") or "auto")
            if browser not in ("auto", *browsers.BROWSERS):
                return self._json({"error": "unknown browser"}, 400)
            try:
                name, read, left_out = browsers.open_tabs(browser)
            except (LookupError, OSError) as e:
                return self._json({"error": str(e)}, 404)
            self._json({"browser": name,
                        "ids": extract_video_ids(" ".join(u for tabs in read for u in tabs.urls)),
                        "as_of": min(tabs.as_of for tabs in read),
                        "locked": any(tabs.locked for tabs in read),
                        "left_out": [profile for profile, _ in left_out]})
        elif u.path == "/api/download":
            vid, kind = str(b.get("id", "")), str(b.get("kind", ""))
            if not VALID_ID.match(vid) or kind not in ("video", "audio"):
                return self._json({"error": "bad request"}, 400)
            self._json(self.app.queue_download(vid, kind))
        else:
            self.send_error(404)

    def _send_file(self, vid: str, kind: str) -> None:
        with self.app.lock:
            d = dict(self.app.downloads.get(f"{vid}:{kind}", {}))
        path = Path(d.get("path", ""))
        if d.get("status") != "done" or not path.is_file():
            return self.send_error(404)
        name = path.name
        ascii_name = name.encode("ascii", "replace").decode().replace('"', "'")
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(path.stat().st_size))
        self.send_header("Content-Disposition",
                         f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}")
        self.end_headers()
        try:
            with path.open("rb") as f:
                shutil.copyfileobj(f, self.wfile, 1 << 20)
        except (BrokenPipeError, ConnectionResetError):
            pass


def port(text: str) -> int:
    if not text.isdecimal() or not 0 < int(text) < 65536:
        raise argparse.ArgumentTypeError(f"{text!r} is not a port number (1 to 65535)")
    return int(text)


def default_port() -> int:
    text = os.environ.get("ANANSI_PORT", "").strip()
    try:
        return port(text) if text else DEFAULT_PORT
    except argparse.ArgumentTypeError as e:
        print(f"ANANSI_PORT: {e}. Using {DEFAULT_PORT}.", file=sys.stderr)
        return DEFAULT_PORT


def answers(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
        return True
    except OSError:
        return False


class WebServer(ThreadingHTTPServer):
    # Windows lets a second server share the port and gives the requests to
    # either one, so there the port must not be reusable.
    allow_reuse_address = os.name != "nt"


PORT_REFUSED = 3


def port_refused(port: int) -> bool:
    """The computer does not give us this port, and nothing is running on it either."""
    try:
        WebServer(("127.0.0.1", port), Handler).server_close()
        return False
    except OSError:
        return not answers(port)


def refused_message(port: int) -> str:
    return (f"port {port} can't be used: nothing answers there, and the computer refuses it to this account. "
            f"Choose another one, such as --port {DEFAULT_PORT + 1}")


def serve(port: int, open_browser: bool = True) -> int:
    url = f"http://localhost:{port}"
    try:
        server = WebServer(("127.0.0.1", port), Handler)
    except OSError:
        if not answers(port):
            print(f"error: {refused_message(port)}", file=sys.stderr)
            return PORT_REFUSED
        # Most likely already running (e.g. the LaunchAgent) — just open it.
        print(f"port {port} busy — anansi web is probably already running at {url}")
        if open_browser:
            webbrowser.open(url)
        return 0

    try:
        ytdlp = ensure_ytdlp()
        Handler.app = App(ytdlp)
    except (OSError, RuntimeError) as e:
        print(f"error: {plain_error(e)}", file=sys.stderr)
        return 1
    threading.Thread(target=maybe_self_update, args=(ytdlp,), daemon=True).start()
    Handler.port = port
    server.daemon_threads = True
    print(f"anansi web → {url}   (yt-dlp: {ytdlp}; ffmpeg: "
          f"{'yes' if Handler.app.has_ffmpeg else 'MISSING — video downloads need it: ' + install_hint('ffmpeg')})")
    print("Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.4, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


def use_utf8() -> None:
    """Titles with emoji, "→" and "—" crash a Windows console or a redirected
    output that uses an older encoding."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def main() -> int:
    use_utf8()
    ap = argparse.ArgumentParser(description="anansi local web UI")
    ap.add_argument("--port", type=port, default=default_port())
    ap.add_argument("--no-open", action="store_true", help="don't open the browser")
    args = ap.parse_args()
    code = serve(args.port, not args.no_open)
    # The macOS login agent runs this file and starts it again after any other code than 0.
    # A refused port stays refused, so that would never end.
    return 0 if code == PORT_REFUSED else code


if __name__ == "__main__":
    sys.exit(main())
