<p align="center">
  <img src="assets/banner.svg" alt="anansi: a spider at the centre of its web" width="820">
</p>

<p align="center">
  <a href="https://github.com/mal0ware/anansi/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/mal0ware/anansi/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Claude Code plugin" src="https://img.shields.io/badge/Claude_Code-plugin-D97757?logo=claude&logoColor=fff">
  <img alt="Python 3.9+, standard library only" src="https://img.shields.io/badge/python-3.9%2B%20·%20stdlib%20only-3776AB?logo=python&logoColor=fff">
  <img alt="macOS, Linux, Windows" src="https://img.shields.io/badge/platform-macOS%20·%20Linux%20·%20Windows-555">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-green"></a>
</p>

**anansi lets Claude read YouTube.** Paste a link into Claude Code and it fetches the transcript with timestamps, so you can ask what was said, compare talks or pull a quote without watching them. It also searches YouTube and downloads video or audio. It works on its own from a terminal too.

It's plain Python on top of [yt-dlp](https://github.com/yt-dlp/yt-dlp). There are no API keys and nothing to `pip install`. Transcripts need English captions.

A short recorded session is in [demo/DEMO.md](demo/DEMO.md).

## Install

```text
/plugin marketplace add mal0ware/anansi
/plugin install anansi@anansi
```

Or from a terminal:

```bash
claude plugin marketplace add mal0ware/anansi
claude plugin install anansi@anansi
```

Restart Claude Code or run `/reload-plugins`, then ask:

- *"Summarize this: https://youtu.be/…"*
- *"What does she say about pricing across these three talks?"*
- *"Find the best videos on the Rust borrow checker."*
- *"Pull the transcripts for every YouTube tab I have open."*

anansi downloads yt-dlp on first use. For full quality mp4 downloads, install ffmpeg. On macOS, `brew install ffmpeg deno`. ffmpeg joins YouTube's separate video and audio streams, and deno lets yt-dlp see every format. Transcripts and audio work without either.

## What Claude gets

```
TITLE:    Me at the zoo
CHANNEL:  jawed
DATE:     2005-04-24
DURATION: 0:19
URL:      https://www.youtube.com/watch?v=jNQXAC9IVRw
CHAPTERS: [0:00] Intro | [0:05] The cool thing | [0:17] End
...

[0:01] All right, so here we are, in front of the elephants

[0:05] the cool thing about these guys is that they have really... really really long trunks ...
```

## Use it

The skill triggers whenever a YouTube link appears or you ask about a video. A few more requests:

- *"Pull the transcripts for every link in links.txt into ./notes."*
- *"Download the audio of this one."*

Or call it directly:

| Command | What it does |
|---|---|
| `/anansi <links>` | Fetch transcripts and summarize each video with timestamps |
| `/anansi search <query>` | Search YouTube |
| `/anansi download <links> [--audio]` | Save mp4 (or m4a) to ~/Downloads |
| `/anansi web` | Open the browser UI at http://localhost:8765 |

## Without Claude

The engine is an ordinary command-line tool:

```bash
git clone https://github.com/mal0ware/anansi.git && cd anansi
./anansi fetch "https://youtu.be/jNQXAC9IVRw" --clipboard   # transcripts → clipboard
./anansi fetch --file links.txt --out transcripts/           # one .txt per video
./anansi fetch --from-browser                                # every YouTube tab open in your browser (see below)
./anansi search "rust borrow checker" -n 5
./anansi download "https://youtu.be/jNQXAC9IVRw" --audio
./anansi web                 # browser UI; `./anansi web install` runs it at login (macOS)
./anansi doctor              # check python / yt-dlp / ffmpeg
```

On Windows, `./anansi` needs Git Bash. In PowerShell, run the script itself:

```powershell
python skills\anansi\scripts\anansi.py fetch "https://youtu.be/jNQXAC9IVRw" --clipboard
python skills\anansi\scripts\anansi.py doctor
```

`--from-browser` finds your open tabs by reading the browser's own session file (`Sessions/Session_*` in the profile folder) for Chromium browsers: Opera GX, Chrome, Brave, Edge, Opera and Vivaldi. It only picks out YouTube video links, and the browser stays untouched. If you use several profiles, it reads every one used within a day of the latest, and names any it leaves out.

On Windows, a running browser locks that file. anansi then reads the one the browser wrote before it and tells you what time that list is from, so tabs you opened since are missing. Close the browser first to get the current list.

Quote URLs in zsh: the `?` in `watch?v=` is a wildcard there.

## How it's built

```
skills/anansi/SKILL.md         tells Claude when and how to use anansi
skills/anansi/scripts/
  anansi.py                    the CLI: fetch / search / download / web / doctor
  server.py                    engine: yt-dlp driver, transcript formatting, cache, web server
  index.html                   the browser UI
commands/anansi.md             the /anansi slash command
.claude-plugin/                plugin + marketplace manifests
```

- All YouTube access goes through yt-dlp, kept in `~/.cache/anansi/bin` and self-updating daily (a yt-dlp on your `PATH` wins).
- Transcripts prefer original English captions, and fall back to auto-captions.
- The web UI binds to 127.0.0.1 only and rejects foreign `Host`/`Origin` headers, so other websites can't drive it.

## Development

```bash
python3 -m unittest discover -s tests
claude plugin validate .
claude --plugin-dir .        # try local changes without reinstalling
```

anansi grew out of the C++20 CLI that is now [Kiroku](https://github.com/mal0ware/Kiroku), then called ytmerge.

## License

MIT. The stories in the videos belong to the people who told them: respect creators, YouTube's terms and copyright.

The tool is named after the spider. The [story of the stories](docs/story.md) and how it maps to the code are in `docs/`.
