"""A stand-in for the yt-dlp binary, driven by the files in tests/fixtures.

anansi only talks to YouTube through yt-dlp subprocesses, so that is the
boundary the tests fake. FakeYtDlp.run replaces subprocess.run (fetch and
search); FakeYtDlp.popen replaces subprocess.Popen (download). Each one reads
the command line the engine built and answers the way yt-dlp would, from
hand-written fixtures:

  fixtures/watch/<id>/info.json          what --write-info-json writes
  fixtures/watch/<id>/manual.<lang>.json3  a track listed under "subtitles"
  fixtures/watch/<id>/auto.<lang>.json3    a track listed under "automatic_captions"
  fixtures/watch/<id>/stderr.txt         yt-dlp's error output (exit code 1)
  fixtures/search/<name>.json            what `-J --flat-playlist ytsearchN:` prints
  fixtures/download/*.stdout / *.stderr  what a download run prints

Subtitle files follow yt-dlp's rules: only the languages in --sub-langs are
written, a manual track wins over an automatic one for the same language,
and a track listed in info.json with no fixture file is skipped quietly
(that is what --ignore-errors --no-warnings does when a caption request fails).

Any video id or search query without a fixture raises, so a test can never
fall through to something real.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

FIXTURES = Path(__file__).resolve().parent / "fixtures"
WATCH = FIXTURES / "watch"


def _opt(cmd: list[str], name: str, default=None):
    return cmd[cmd.index(name) + 1] if name in cmd else default


class UnknownFixture(AssertionError):
    pass


class FakeYtDlp:
    def __init__(self, searches: dict | None = None, extra_subs: dict | None = None,
                 downloads: dict | None = None):
        # query -> fixture file name under fixtures/search
        self.searches = searches or {}
        # (video id, "manual"|"auto", lang) -> json3 dict built in the test
        self.extra_subs = extra_subs or {}
        # (video id, kind) -> list of fixture names under fixtures/download,
        # one per attempt, e.g. ["forbidden_403.stderr", "AutoCapsEn1.video.stdout"]
        self.downloads = {k: list(v) for k, v in (downloads or {}).items()}
        self.calls: list[list[str]] = []
        self.run_kwargs: list[dict] = []

    # ── subprocess.run: fetch (watch page) and search ───────────────────────

    def run(self, cmd, **kwargs):
        cmd = [str(c) for c in cmd]
        self.calls.append(cmd)
        self.run_kwargs.append(kwargs)
        target = cmd[1]
        if target.startswith("ytsearch"):
            return self._search(cmd, target)
        if "watch?v=" in target:
            return self._watch(cmd, target.split("watch?v=", 1)[1])
        raise UnknownFixture(f"fake yt-dlp does not know how to answer {cmd!r}")

    def _search(self, cmd, target):
        n, query = target[len("ytsearch"):].split(":", 1)
        name = self.searches.get(query)
        if name is None:
            raise UnknownFixture(f"no search fixture for {query!r}")
        path = FIXTURES / "search" / name
        if name.endswith(".stderr"):
            return subprocess.CompletedProcess(cmd, 1, "", path.read_text(encoding="utf-8"))
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["entries"] = doc["entries"][: int(n or 1)]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(doc, ensure_ascii=False), "")

    def _watch(self, cmd, vid):
        src = WATCH / vid
        if not src.is_dir():
            raise UnknownFixture(f"no watch fixture for video {vid!r}")
        out = Path(_opt(cmd, "--paths"))
        stderr_file = src / "stderr.txt"
        stderr = stderr_file.read_text(encoding="utf-8") if stderr_file.is_file() else ""
        info_file = src / "info.json"
        stdout = [f"[youtube] Extracting URL: {cmd[1]}"]
        if info_file.is_file():
            info = json.loads(info_file.read_text(encoding="utf-8"))
            if "--write-info-json" in cmd:
                shutil.copyfile(info_file, out / f"{vid}.info.json")
            fmt = _opt(cmd, "--sub-format", "best")
            langs = [lang for lang in _opt(cmd, "--sub-langs", "").split(",") if lang]
            manual = info.get("subtitles") or {}
            auto = info.get("automatic_captions") or {}
            for lang in langs:
                if "--write-subs" in cmd and lang in manual:
                    kind = "manual"
                elif "--write-auto-subs" in cmd and lang in auto:
                    kind = "auto"
                else:
                    continue
                extra = self.extra_subs.get((vid, kind, lang))
                fixture = src / f"{kind}.{lang}.{fmt}"
                if extra is not None:
                    data = json.dumps(extra, ensure_ascii=False)
                elif fixture.is_file():
                    data = fixture.read_text(encoding="utf-8")
                else:
                    continue  # caption request failed; --ignore-errors carries on
                (out / f"{vid}.{lang}.{fmt}").write_text(data, encoding="utf-8")
                stdout.append(f"[info] Writing video subtitles to: {out / f'{vid}.{lang}.{fmt}'}")
        return subprocess.CompletedProcess(cmd, 1 if stderr else 0, "\n".join(stdout) + "\n", stderr)

    # ── subprocess.Popen: download ──────────────────────────────────────────

    def popen(self, cmd, **kwargs):
        cmd = [str(c) for c in cmd]
        self.calls.append(cmd)
        vid = cmd[1].split("watch?v=", 1)[1]
        fmt = _opt(cmd, "--format", "")
        kind = "audio" if fmt.startswith("bestaudio") else "video"
        attempts = self.downloads.get((vid, kind))
        if not attempts:
            raise UnknownFixture(f"no download fixture left for {(vid, kind)!r}")
        return _FakeProcess(FIXTURES / "download" / attempts.pop(0), Path(_opt(cmd, "--paths")))


class _FakeProcess:
    """Enough of a Popen for _download_once: stdout lines, stderr.read(), wait()."""

    def __init__(self, fixture: Path, outdir: Path):
        text = fixture.read_text(encoding="utf-8")
        if fixture.suffix == ".stderr":
            self.stdout, self.returncode = iter(()), 1
            self.stderr = _Reader(text)
            return
        lines = []
        for line in text.replace("{outdir}", str(outdir)).splitlines(keepends=True):
            if line.startswith("FILE "):
                Path(line[5:].rstrip("\n")).write_bytes(b"\x00fake media\x00")
            lines.append(line)
        self.stdout, self.returncode = iter(lines), 0
        self.stderr = _Reader("")

    def wait(self, timeout=None):
        return self.returncode


class _Reader:
    def __init__(self, text: str):
        self._text = text

    def read(self) -> str:
        return self._text


# ── the long transcript ─────────────────────────────────────────────────────

_LINES = [
    "so the first thing to notice is that",
    "every queue is really a buffer with opinions",
    "and when the buffer fills you have three choices",
    "drop the work slow the producer or fall over",
    "most systems pick the third one by accident",
    "um so let's look at why that happens",
]


def long_json3(seconds: int = 3 * 3600, step_ms: int = 2400) -> dict:
    """An auto-caption track as long as a three-hour podcast: the hand-written
    lines above, one cue every step_ms, in the ASR json3 shape (window event,
    word segments with tOffsetMs, aAppend newline events)."""
    events = [{"tStartMs": 0, "dDurationMs": seconds * 1000, "id": 1, "wpWinPosId": 1, "wsWinStyleId": 1}]
    i = 0
    for t in range(240, seconds * 1000, step_ms):
        words = _LINES[i % len(_LINES)].split()
        segs = [{"utf8": words[0], "acAsrConf": 0}]
        segs += [{"utf8": " " + w, "tOffsetMs": 160 * k, "acAsrConf": 0} for k, w in enumerate(words[1:], 1)]
        events.append({"tStartMs": t, "dDurationMs": step_ms, "wWinId": 1, "segs": segs})
        events.append({"tStartMs": t + step_ms - 10, "dDurationMs": 10, "wWinId": 1,
                       "aAppend": 1, "segs": [{"utf8": "\n"}]})
        i += 1
    return {"wireMagic": "pb3", "pens": [{}], "wsWinStyles": [{}, {"mhModeHint": 2}],
            "wpWinPositions": [{}, {"apPoint": 6}], "events": events}


class OldEncodingYtDlp:
    """yt-dlp as it writes to a pipe on Windows: in the older Windows encoding, dropping
    what does not fit, unless --encoding is given. The bytes are decoded the way subprocess
    would decode them for the caller, so a wrong or missing encoding shows."""

    NAME = "Café 日本 – test [abcdefghijk].m4a"  # yt-dlp 2026.12.12 printed "Caf\xe9  \x96 test"

    @staticmethod
    def _bytes(cmd, text: str) -> bytes:
        return text.encode(_opt(cmd, "--encoding", "cp1252"), "ignore")

    @staticmethod
    def _decoded(raw: bytes, kwargs) -> str | None:
        try:
            return raw.decode(kwargs.get("encoding") or "cp1252", kwargs.get("errors") or "strict")
        except UnicodeDecodeError:
            return None  # on Windows subprocess loses the whole stream this way

    def run(self, cmd, **kwargs):
        # 0x81 has no meaning in the older encoding.
        raw = b"\x81\n" + self._bytes(cmd, "ERROR: [youtube] x: Sign in to confirm you’re not a bot\n")
        return subprocess.CompletedProcess(cmd, 1, "", self._decoded(raw, kwargs))

    def popen(self, cmd, **kwargs):
        path = Path(_opt(cmd, "--paths")) / self.NAME
        path.write_bytes(b"audio")
        out = self._decoded(self._bytes(cmd, f"PROG 100.0%\nFILE {path}\n"), kwargs)
        return SimpleNamespace(stdout=io.StringIO(out), stderr=io.StringIO(""), returncode=0, wait=lambda: 0)
