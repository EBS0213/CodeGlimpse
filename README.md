# CodeGlimpse

[![CodeGlimpse showing Claude writing a file, with the work flow on the left and the code on the right](docs/demo.png)](docs/demo.mp4)

*Click the picture to open the demo video.* · [한국어](README.ko.md)

CodeGlimpse is a Mac app that shows you the code Claude Code, Codex (GPT) and Gemini CLI write on your Mac, as they work. It never calls an AI itself, so it uses no tokens.

## Features

- **Code view.** Each new file or edit plays back on the right, then moves into its step in the work flow.
- **Work flow.** The left side shows the steps since your latest request: files read, searches, commands, edits and helper agents. You can fold it away.
- **Token counts.** New input, output and cached tokens, taken from the record files that Claude Code and Codex keep on your Mac. "Tokens used" is new input plus output. Gemini always shows "No data".
- **One tab per AI.** Claude, GPT and Gemini each have their own tab.
- **Mini window.** Shrinks to a small window that shows only the code and stays on top of other windows.
- **Log.** A list of recent activity.
- **Ten languages.** English, Simplified Chinese, Korean, Japanese, Spanish, Portuguese, German, French, Italian and Russian. The app starts in English; pick another with the **Language** button and it is remembered.

## Requirements

- macOS 13 or later
- Command Line Tools, which provide `/usr/bin/python3` and the Swift compiler: `xcode-select --install`
- At least one of Claude Code, Codex or Gemini CLI

No Python packages are needed.

## Install

```bash
python3 install.py
```

This builds the app, puts it in `~/Applications/CodeGlimpse.app` and registers hooks (see below). Run it again to update, or after installing another of the supported AI tools.

**Codex asks you to approve new hooks.** Until you do, nothing from Codex appears. Approve them in the Codex app under Settings > Hooks, or with `/hooks` in Codex CLI.

CodeGlimpse also watches for file changes in the projects under `~/Projects`. To watch other folders too, add them to `~/Library/Application Support/CodeGlimpse/config.json` and reopen the app. If the file already has other settings, keep them and add only `folders`:

```json
{ "folders": ["~/Work", "~/Code"] }
```

## Uninstall

```bash
python3 install.py --remove
```

This removes the app and its hooks. Your local records stay in `~/Library/Application Support/CodeGlimpse`; delete that folder if you no longer want them.

## What the installer changes

Hooks are how the AI tools tell CodeGlimpse what they are doing. The installer adds its own entries to the files below and leaves your other hooks alone. It saves a dated copy next to a file before changing it, and skips tools that are not installed.

| Tool | File | Events |
| - | - | - |
| Claude Code | `~/.claude/settings.json` | Before and after edits, reads, commands and searches; helper agents starting and stopping; requests, stops and session end |
| Codex | `~/.codex/hooks.json` | Before and after `apply_patch`; before commands; requests and stops |
| Gemini CLI | `~/.gemini/settings.json` | Before and after file writes; before reads, commands and searches; requests and replies |

If CodeGlimpse is not running, the hook exits right away. If it is running but does not answer, the hook gives up after two seconds.

## Privacy

- Your code and token records do not leave your Mac. The server answers only on `127.0.0.1`, and reading code or sending events needs a key that is made anew each time the app starts.
- Recently shown code is kept in `~/Library/Application Support/CodeGlimpse/history.jsonl`, readable only by your account.
- To count tokens, CodeGlimpse reads the session records of Claude Code and Codex. It does not store your conversations.
- The contents of files whose names suggest secrets, such as `.env` or `*.pem`, are not shown.

## Known limits

- Codex and Gemini support has automated tests, but has not been checked enough in real work.
- The translations have not been reviewed by native speakers.
- Code comments are in Korean.

## Development

```bash
python3 tests/test_glimpse.py
```

| Path | Role |
| - | - |
| `install.py` | Builds the app, adds and removes hooks |
| `hook.sh` | Passes hook events to the app |
| `server.py` | Local server: takes in hooks and folder changes, feeds the screen |
| `agents.py` | Converts Codex and Gemini events to the Claude Code format |
| `flow.py` | Work flow and token counts |
| `structure.py` | Groups a project's files into areas |
| `words.py`, `ui/lang` | Sentences in each language |
| `ui` | The screen |
| `mac/App.swift` | The Mac app that runs the server and shows the screen |
| `tests` | Tests, including checks on the real screen |
| `tools/demo` | Records the demo video from a made-up project (needs `ffmpeg`) |

## License

MIT. See [LICENSE](LICENSE).
