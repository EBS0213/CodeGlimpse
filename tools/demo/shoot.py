"""시연 영상을 만든다. 앱 묶음에는 들어가지 않는다.

실제 서버에 가상 프로젝트의 작업을 실시간으로 넣어 화면으로 가는 소식을 모으고(rehearse),
실제 화면에 그 소식을 다시 넣어 시계를 1/60초씩 넘기며 찍는다(record). 사용자의 앱과 기록은 읽지 않는다.

사용법: python3 shoot.py <저장할 파일.mp4>            영상
        python3 shoot.py --stills <폴더> <초> <초> ...  그 시각의 화면만 그림으로
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FPS, START, END = 60, 6.6, 48.8     # 각본에서 찍는 구간(초)
PARTS = 3                           # 동시에 찍는 수

PLAYER = '''import { shuffle } from '../library/shuffle.js';

export class Player {
  constructor(playlist) {
    this.playlist = playlist;
    this.order = playlist.items;
    this.index = 0;
  }

  get current() {
    return this.order[this.index] ?? null;
  }

  next() {
    this.index = (this.index + 1) % this.order.length;
    return this.current;
  }

  previous() {
    const count = this.order.length;
    this.index = (this.index - 1 + count) % count;
    return this.current;
  }

  mix() {
    this.order = shuffle(this.playlist.items);
    this.index = 0;
    return this.current;
  }
}
'''
SHUFFLE = '''/** Returns a new list in random order. */
export function shuffle(items) {
  const list = [...items];
  for (let i = list.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [list[i], list[j]] = [list[j], list[i]];
  }
  return list;
}

export function first(items, count) {
  return shuffle(items).slice(0, count);
}
'''
TEST = '''import test from 'node:test';
import assert from 'node:assert';
import { shuffle } from '../src/library/shuffle.js';

test('keeps every song', () => {
  const songs = [1, 2, 3, 4, 5];
  const mixed = shuffle(songs);
  assert.deepEqual([...mixed].sort(), songs);
});

test('leaves the original alone', () => {
  const songs = ['a', 'b', 'c'];
  shuffle(songs);
  assert.deepEqual(songs, ['a', 'b', 'c']);
});
'''
THEME = '''export const theme = {
  background: '#101114',
  text: '#f2f2f2',
  accent: '#ffb000',
};

export function apply(root) {
  for (const [name, value] of Object.entries(theme)) {
    root.style.setProperty(`--${name}`, value);
  }
}
'''
REPEAT = '''export const modes = ['off', 'one', 'all'];

export class Repeat {
  mode = 'off';

  toggle() {
    const next = modes.indexOf(this.mode) + 1;
    this.mode = modes[next % modes.length];
    return this.mode;
  }

  after(player) {
    if (this.mode === 'one') return player.current;
    return player.next();
  }
}
'''
CLICKS = [
    (21.2, "#fold", None), (23.2, "#fold", None),
    (25.4, "#brands button", "GPT"), (32.7, "#brands button", "Gemini"), (34.5, "#brands button", "Claude"),
    (36.0, "#language", None), (37.2, "#languages button", "日本語"),
    (38.7, "#language", None), (39.9, "#languages button", "한국어"),
    (41.4, "#language", None), (42.6, "#languages button", "English"),
    (44.0, "#mini", None),
]


class Desk:
    """가상 프로젝트와 실제 서버"""

    def __init__(self, folder):
        self.home = Path(os.path.realpath(folder))
        self.project = self.home / "Projects/music-player"
        for rel, text in {"src/main.js": "import { Player } from './player/player.js';\n", "src/player/controls.js": "export const keys = {};\n",
                          "src/library/songs.js": "export const songs = [];\n" * 40, "src/ui/view.js": "export const view = {};\n", "tests/songs.test.js": "\n"}.items():
            (self.project / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.project / rel).write_text(text)
        self.logs = {"claude": self.home / ".claude/projects/p/c.jsonl", "codex": self.home / ".codex/sessions/x.jsonl", "gemini": self.home / "none.jsonl"}
        for path in self.logs.values():
            path.parent.mkdir(parents=True, exist_ok=True)
        self.count = self.sum = 0
        self.server = subprocess.Popen(["/usr/bin/python3", "-B", str(ROOT / "server.py"), "--data", str(self.home / "data"), "--base", str(self.home / "Projects"),
                                        "--port", "0"], stdout=subprocess.PIPE, text=True, env=dict(os.environ, HOME=str(self.home)))
        self.url = self.server.stdout.readline().split()[1]
        self.root, self.token = self.url.split("/?t=")
        self.news = []
        self.zero = time.time()
        self.stream = urllib.request.urlopen(self.root + "/events?t=" + self.token)
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        kind = None
        try:
            for raw in self.stream:
                line = raw.decode().rstrip("\n")
                if line.startswith("event: "):
                    kind = line[7:]
                elif line.startswith("data: "):
                    self.news.append({"at": max(0, (time.time() - self.zero) * 1000), "kind": kind, "data": json.loads(line[6:])})
        except (OSError, ValueError, AttributeError):
            pass      # 연습이 끝나 서버를 껐다

    def hook(self, agent, kind, tool=None, args=None, call=None, **more):
        event = dict({"hook_event_name": kind, "session_id": agent, "cwd": str(self.project), "tool_name": tool, "tool_input": args,
                      "tool_use_id": call, "transcript_path": str(self.logs[agent])}, **more)
        urllib.request.urlopen(urllib.request.Request(self.root + "/hook", json.dumps(event).encode(), {"X-Glimpse-Token": self.token, "X-Glimpse-Agent": agent}))

    def note(self, agent, line):
        line["timestamp"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with open(self.logs[agent], "a") as f:
            f.write(json.dumps(line) + "\n")

    def tokens(self, agent, new, cached, out, calls=()):
        self.count += 1
        self.sum += new + cached + out
        if agent == "claude":
            self.note(agent, {"type": "assistant", "message": {"id": "m%d" % self.count, "content": [{"type": "tool_use", "id": c} for c in calls],
                              "usage": {"input_tokens": 2, "cache_creation_input_tokens": new - 2, "cache_read_input_tokens": cached, "output_tokens": out}}})
        else:
            self.note(agent, {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": self.sum},
                              "last_token_usage": {"input_tokens": new + cached, "cached_input_tokens": cached, "output_tokens": out}}}})

    def result(self, call):
        self.note("claude", {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": call}]}})

    def begin(self, rel, text, call, agent="claude"):
        self.hook(agent, "PreToolUse", "Write", {"file_path": str(self.project / rel), "content": text}, call)

    def end(self, rel, text, call, agent="claude"):
        path = self.project / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.hook(agent, "PostToolUse", "Write", {"file_path": str(path), "content": text}, call)
        if agent == "claude":
            self.result(call)

    def close(self):
        self.server.terminate()
        self.server.wait()


def rehearse(desk):
    d, songs, claude = desk, {"file_path": str(desk.project / "src/library/songs.js")}, "claude"
    patch = {"command": "*** Begin Patch\n*** Add File: tests/shuffle.test.js\n" + "".join("+%s\n" % l for l in TEST.splitlines()) + "*** End Patch"}

    def patched():
        (d.project / "tests/shuffle.test.js").write_text(TEST)
        d.hook("codex", "PostToolUse", "apply_patch", patch, "x2")
        d.note("codex", {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "x2"}})

    plan = [
        (0.3, lambda: (d.hook(claude, "UserPromptSubmit", prompt="Add shuffle playback"), d.tokens(claude, 8200, 0, 160, ["r1", "g1"]))),
        (0.6, lambda: d.hook(claude, "PreToolUse", "Read", songs, "r1")),
        (1.1, lambda: (d.hook(claude, "PostToolUse", "Read", songs, "r1", tool_response={"file": {"numLines": 40}}), d.result("r1"))),
        (1.2, lambda: d.hook(claude, "PreToolUse", "Grep", {"pattern": "Player"}, "g1")),
        (1.7, lambda: (d.hook(claude, "PostToolUse", "Grep", {"pattern": "Player"}, "g1", tool_response={"numFiles": 2}), d.result("g1"))),
        # 훅은 AI가 코드를 다 쓴 뒤에 오므로, 앞 작업이 끝난 때부터의 시간이 코드를 쓰는 데 걸린 시간이 된다
        (6.7, lambda: (d.begin("src/player/player.js", PLAYER, "w1"), d.tokens(claude, 1400, 8200, 620, ["w1"]))),
        (7.1, lambda: d.end("src/player/player.js", PLAYER, "w1")),
        (8.3, lambda: (d.hook(claude, "PreToolUse", "Read", {"file_path": str(d.project / "src/main.js")}, "r2"), d.tokens(claude, 900, 9600, 90, ["r2"]))),
        (9.1, lambda: (d.hook(claude, "PostToolUse", "Read", {"file_path": str(d.project / "src/main.js")}, "r2", tool_response={"file": {"numLines": 1}}), d.result("r2"))),
        (12.7, lambda: (d.begin("src/library/shuffle.js", SHUFFLE, "w2"), d.tokens(claude, 1100, 10500, 480, ["w2"]))),
        (13.1, lambda: d.end("src/library/shuffle.js", SHUFFLE, "w2")),
        (14.6, lambda: (d.hook(claude, "PreToolUse", "Bash", {"command": "node --test"}, "b1"), d.tokens(claude, 700, 11600, 70, ["b1"]))),
        (16.8, lambda: (d.hook(claude, "PostToolUse", "Bash", {"command": "node --test"}, "b1", tool_response={}), d.result("b1"))),
        (17.2, lambda: d.tokens(claude, 520, 12300, 210)),
        (22.0, lambda: (d.note("codex", {"type": "event_msg", "payload": {"type": "task_started"}}), d.hook("codex", "UserPromptSubmit", prompt="Add tests for shuffle"))),
        (22.3, lambda: d.hook("codex", "PreToolUse", "Bash", {"command": "ls tests"}, "x1")),
        (23.0, lambda: (d.hook("codex", "PostToolUse", "Bash", {"command": "ls tests"}, "x1"), d.tokens("codex", 6100, 2400, 240))),
        (24.0, lambda: d.hook("gemini", "BeforeAgent", prompt="Tidy up the colors")),
        (26.3, lambda: d.hook("codex", "PreToolUse", "apply_patch", patch, "x2")),
        (26.7, patched),
        (27.0, lambda: d.hook("gemini", "BeforeTool", "write_file", {"file_path": str(d.project / "src/ui/theme.js"), "content": THEME})),
        (27.4, lambda: ((d.project / "src/ui/theme.js").write_text(THEME), d.hook("gemini", "AfterTool", "write_file", {"file_path": str(d.project / "src/ui/theme.js"), "content": THEME}))),
        (28.0, lambda: d.tokens("codex", 1300, 8500, 520)),
        (40.8, lambda: (d.hook(claude, "PreToolUse", "Read", {"file_path": str(d.project / "src/player/controls.js")}, "r3"), d.tokens(claude, 480, 12900, 80, ["r3"]))),
        (41.6, lambda: (d.hook(claude, "PostToolUse", "Read", {"file_path": str(d.project / "src/player/controls.js")}, "r3", tool_response={"file": {"numLines": 1}}), d.result("r3"))),
        (44.9, lambda: (d.begin("src/player/repeat.js", REPEAT, "w3"), d.tokens(claude, 760, 13400, 390, ["w3"]))),
        (45.3, lambda: d.end("src/player/repeat.js", REPEAT, "w3")),
        (46.0, lambda: None),
    ]
    for at, act in plan:
        time.sleep(max(0, d.zero + at - time.time()))
        act()


def tool(folder):
    path = Path(folder) / "recorder"
    subprocess.run(["xcrun", "swiftc", "-O", str(HERE / "Recorder.swift"), "-o", str(path)], check=True)
    return path


def main():
    stills = sys.argv[1] == "--stills"
    out = Path(sys.argv[2 if stills else 1]).expanduser().resolve()
    with tempfile.TemporaryDirectory() as folder:
        made = []
        build = threading.Thread(target=lambda: made.append(tool(folder)))      # 연습하는 동안 도구를 만든다
        build.start()
        desk = Desk(Path(folder) / "home")
        try:
            rehearse(desk)
            build.join()
            play = Path(folder) / "play.json"
            play.write_text(json.dumps({"root": desk.root, "url": desk.url, "news": desk.news, "clicks": [{"at": a * 1000, "on": o, "text": t} for a, o, t in CLICKS]}))
            run = lambda first, last, stride: [str(made[0]), str(HERE / "stage.html"), str(play), str(first), str(last), str(stride)]
            raw = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", "1920x1080", "-r", str(FPS), "-i", "-"]
            if stills:
                out.mkdir(parents=True, exist_ok=True)

                def still(second):
                    frame = round(float(second) * FPS)
                    shot = subprocess.run(run(frame, frame + 1, 1), stdout=subprocess.PIPE, check=True).stdout
                    subprocess.run(raw + ["-frames:v", "1", str(out / ("%s.png" % second))], input=shot, check=True)
                jobs = [threading.Thread(target=still, args=(s,)) for s in sys.argv[3:]]
                [j.start() for j in jobs]
                [j.join() for j in jobs]
                return
            # 화면은 시각만으로 정해지므로 구간을 나눠 동시에 찍고, 다시 압축하지 않고 이어 붙인다
            first, last = round(START * FPS), round(END * FPS)
            cuts = [first + (last - first) * i // PARTS for i in range(PARTS + 1)]
            parts = [Path(folder) / ("part%d.mp4" % i) for i in range(PARTS)]
            jobs = []
            for a, b, part in zip(cuts, cuts[1:], parts):
                camera = subprocess.Popen(run(a, b, 1), stdout=subprocess.PIPE)
                jobs += [camera, subprocess.Popen(raw + ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "slow", "-crf", "16",
                                                         "-threads", "3", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                                                         "-an", str(part)], stdin=camera.stdout)]
                camera.stdout.close()
            if any([j.wait() for j in jobs]):
                sys.exit("촬영이 중간에 멈췄습니다.")
            order = Path(folder) / "parts.txt"
            order.write_text("".join("file '%s'\n" % p for p in parts))
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(order), "-c", "copy", "-movflags", "+faststart", str(out)], check=True)
        finally:
            desk.close()


if __name__ == "__main__":
    main()
