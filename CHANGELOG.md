# anansi 1.1.0 (draft)

Draft release notes for the next release after 1.0.1. Nothing is tagged or released yet.

### What anansi does

anansi is a Claude Code plugin. When a YouTube link shows up in a conversation, Claude uses it to fetch the video's transcript and read it, so it can summarize, quote or compare videos without anyone watching them. It also searches YouTube and downloads video or audio. It is standard-library Python and drives [yt-dlp](https://github.com/yt-dlp/yt-dlp), which it downloads into `~/.cache/anansi/bin` on first use if none is on PATH.

Commands (`/anansi` in Claude Code, or `./anansi` from a clone):

- `fetch <links or any text>` pulls every YouTube id out of the text, fetches four at a time, and writes one document per video: a header (title, channel, date, duration, views and likes, URL, tags, chapters, description) followed by the transcript in paragraphs with `[m:ss]` timestamps. A new paragraph starts at each chapter and after about 45 seconds. Documents are cached for 7 days. `--out DIR` saves `<title> [id].txt` files, `--clipboard` copies everything merged, `--stdout` and `--json` print instead.
- `search "<query>" [-n 5] [--json]` lists results with channel, duration and views.
- `download <links> [--audio] [--out DIR]` saves an mp4 (H.264 first, joined with ffmpeg when it is installed) or an m4a, and retries when YouTube revokes a stream mid-download (403).
- `web` serves a local browser UI on http://localhost:8765. `web install` runs it at login on macOS.
- `doctor` checks python, yt-dlp, ffmpeg, deno and the clipboard.

Transcripts use English caption tracks only (`en`, `en-orig`, `en-US`, `en-GB`). Human captions are preferred over YouTube's speech recognition. A video with no English track still gets its metadata document, ending in `(no transcript available)`. Errors are reported in plain words: rate-limited (429), refused stream (403), bot check, or video unavailable (private, removed, members-only, region-locked, age-restricted).

### Fixed

- A video with hand-made `en-GB` or `en-US` captions got YouTube's unpunctuated speech-recognition `en` track instead. Manual tracks now win.
- Age-restricted videos were reported as a bot check ("try another network"). They are now reported as `video unavailable (age-restricted)`.
- A document with an empty field, such as a video with no channel, read back with the next header line as its value. The fetch summary showed the channel as `URL: https://...`, and so did `--json` and the web UI.
- Non-breaking spaces in hand-made captions came through as blank cues and stray padding. They are now treated as ordinary whitespace.
- A mistyped or unreadable `--file`, an `--out` folder or file that can't be written, a search that never answers, a yt-dlp that won't start, a missing curl and a port that is not a number from 1 to 65535 ended in a Python traceback. Each now says what happened and what to try.
- On Windows, a download whose title has accents, Japanese or an emoji was saved but reported as a network error. yt-dlp is now asked to write UTF-8 (`--encoding utf-8`, which it marks as experimental).
- On Windows, an odd byte in yt-dlp's error text hid the real reason.
- Open tabs always come with the time the browser saved that list. A list left behind by a browser that no longer writes it was shown as if it were current.
- Open tabs were read from one browser profile only. Every profile used within a day of the latest is now read, and the ones left out are named.
- On Windows, `--clipboard` garbled accents and other non-English letters.
- The README had no commands for PowerShell.
- In `anansi web`, an unexpected error, such as a title holding half an emoji, could leave a video or download running for good. Every job now ends, and says why.
- A full disk during a download was reported as a network error.
- `anansi web` finds or downloads yt-dlp again if it goes missing while it runs.
- On Windows, ffmpeg and yt-dlp installed after anansi or its terminal started are now found without a restart.
- On Windows, a second `anansi web` started beside the first on the same port, and either one could answer. It now sees that the port is taken.
- A links file saved by Windows PowerShell's `>` (UTF-16) was read as having no links.
- Install advice was always Homebrew's. On Windows it now names the `winget` command, and on Linux the package manager.
- `--from-browser` and the web page's tab button crashed or failed on Windows while the browser was open, because Chromium locks its live session file there. The previous session file is now read instead, with a note saying what time it is from. If there is none, the error says to close the browser or paste the links.
- On Linux with an ARM processor, anansi downloaded the yt-dlp for Intel and AMD, which can't start there.
- A download that couldn't write its file was reported as a network error.
- `anansi web` on a port the account may not use, such as 80, said it was already running. It now says to choose another port.
- `anansi ... | head` ended with an error message.
- A `--file` path that can't exist was reported as one you may not open.
- After an update, the web page could show "undefined" for the ffmpeg advice until the server was restarted.
- Text is only read as a video link when it points at a YouTube host. `https://example.com/live/dashboard-overview` used to count as a video, which mattered for `--from-browser`. A lone `v=<id>` still counts, because the web page sends ids that way.

### What is tested

Everything runs offline. `tests/fakeyt.py` stands in for the yt-dlp binary at the subprocess boundary and answers from hand-written fixtures in `tests/fixtures`, following yt-dlp's rules for which subtitle files it writes. `tests/netguard.py` makes any real socket connection, DNS lookup or subprocess fail the test, so nothing can reach YouTube by accident. CI runs the suite on Linux, macOS and Windows with Python 3.12, and on Linux with Python 3.9.

The fixtures cover:

- automatic captions in the speech-recognition json3 shape, with word timings and the empty line-break events, checked against a full expected document
- manual captions beating automatic ones, including `en-GB` manual next to automatic `en`
- a video with manual English, Spanish and Japanese tracks (only English is requested and used)
- a Spanish video, where the automatic English translation is used
- no captions at all, French captions only, and captions that exist but failed to download with a 429 (yt-dlp exits 1): each keeps its metadata
- a video with almost no metadata (no channel, date, duration or views)
- unicode in titles, channels, tags, chapters, descriptions and captions: Japanese, Arabic, emoji including joined sequences, combining accents, curly quotes, non-breaking spaces, and a title full of characters that are illegal in file names
- a three-hour transcript of 4,500 cues: chapter breaks past the hour mark, no paragraph longer than the interval, no words lost
- private, removed, age-restricted and bot-check errors
- search results with a live stream (no duration or views), a Short, a unicode title and a missing channel, plus a search with zero results and a rate-limited search
- downloads: merged video progress through video, audio and merging stages, audio with a unicode file name, a 403 retried then succeeding, a 403 giving up after three tries, video without ffmpeg, and a private video
- the CLI end to end (summary lines, `--json`, `--stdout`, `--out`, `--clipboard`, `--file`, the cache, exit codes) and the web UI's job queue

Not covered yet: the HTTP handlers of the web UI, the macOS login item, clipboard tools, and the yt-dlp bootstrap and self-update beyond checking that they cannot reach the network in tests.
