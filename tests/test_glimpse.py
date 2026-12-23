import json, os, queue, re, subprocess, sys, tempfile, time, unittest, urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agents, flow, install, server, structure, words

ROOT = Path(__file__).resolve().parent.parent


class Structure(unittest.TestCase):
    def refs(self, files):
        return {k: structure.references(k, v) for k, v in files.items()}

    def test_small_project_uses_files(self):
        m = structure.build(self.refs({"main.js": 'import {a} from "./lib.js"', "lib.js": "", "index.html": '<script src="main.js">'}))
        self.assertEqual({n["label"] for n in m["nodes"]}, {"main.js", "lib.js", "index.html"})
        self.assertEqual(m["edges"], [("f:index.html", "f:main.js"), ("f:lib.js", "f:main.js")])

    def test_never_more_than_limit(self):
        for n in (1, 5, 9, 10, 40, 300):
            for files in ([f"f{i}.py" for i in range(n)], [f"d{i}/a.py" for i in range(n)], [f"a/b{i % 13}/c{i}.py" for i in range(n)]):
                areas = structure.group(files)
                self.assertLessEqual(len(areas), structure.MAX_AREAS)
                self.assertEqual(sorted(f for v in areas.values() for f in v), sorted(files))

    def test_languages(self):
        m = structure.build(self.refs({"web/app/page.tsx": 'import x from "@/lib/db"', "web/lib/db.ts": "", "core/a.py": "from .b import go", "core/b.py": "import web.x",
                                       "S/App.swift": "let d = Loader()", "T/Load.swift": "final class Loader {}"}))
        owner = {f: n["id"] for n in m["nodes"] for f in n["files"]}
        self.assertIn(tuple(sorted((owner["S/App.swift"], owner["T/Load.swift"]))), m["edges"])

    def test_moves_and_labels(self):
        refs = self.refs({"a.py": "", "b.py": ""})
        m = structure.build(refs, {"f:a.py": "시작"}, {"b.py": "f:a.py"})
        self.assertEqual(m["nodes"], [{"id": "f:a.py", "label": "시작", "files": ["a.py", "b.py"]}])

    def test_automatic_names(self):
        # label은 한국어 이름, auto는 화면이 언어에 맞게 쓰는 값
        self.assertEqual(structure.label("d:src/lib"), {"label": "공용 기능", "auto": {"key": "area.shared", "name": "lib", "rest": False}})
        self.assertEqual(structure.label("r:src/lib")["label"], "공용 기능 기타")
        self.assertEqual(structure.label("r:"), {"label": "기본 파일", "auto": {"key": "area.base", "name": "", "rest": False}})
        self.assertEqual(structure.label("d:src/orders"), {"label": "orders", "auto": {"key": None, "name": "orders", "rest": False}})


class Words(unittest.TestCase):
    """번역 파일이 서로 맞고, 코드가 쓰는 문장이 모두 있는지."""
    def setUp(self):
        self.all = {p.stem: json.loads(p.read_text("utf-8")) for p in (ROOT / "ui/lang").glob("*.json")}

    def test_same_sentences_and_values(self):
        self.assertEqual(set(self.all), set(words.CODES))
        shape = lambda text: [set(re.findall(r"\{(\w+)\}", t)) for t in (text.values() if isinstance(text, dict) else [text])]
        plural = {"en": {"one", "other"}, "ru": {"one", "few", "many", "other"}}
        for code, table in self.all.items():
            self.assertEqual(set(table), set(words.KOREAN), code)
            for key, text in table.items():
                for values in shape(text):
                    self.assertEqual(values, shape(words.KOREAN[key])[0], (code, key))
                if isinstance(text, dict):
                    self.assertEqual(set(text), plural.get(code, plural["en"]), (code, key))
                self.assertTrue(all(text.values() if isinstance(text, dict) else [text]), (code, key))
                if code != "ko":
                    self.assertNotRegex(json.dumps(text, ensure_ascii=False), "[가-힣]", (code, key))
        for key, text in self.all["en"].items():      # 개수가 들어가는 문장은 단수와 복수를 나눈다
            if isinstance(text, dict):
                for code in ("es", "pt", "de", "fr", "it", "ru"):
                    self.assertIsInstance(self.all[code][key], dict, (code, key))

    def test_used_sentences(self):
        code = "".join((ROOT / n).read_text("utf-8") for n in ("server.py", "flow.py", "structure.py", "install.py",
                                                               "ui/app.js", "ui/flow.js", "ui/words.js", "ui/index.html", "mac/App.swift"))
        groups = {k.split(".")[0] for k in words.KOREAN}
        used = {k for k in re.findall(r"""['"]([a-z]+(?:\.[a-z]+)+)['"]""", code) if k.split(".")[0] in groups and not k.endswith((".py", ".js", ".log", ".json"))}
        used |= {"silent." + a for a in ("claude", "codex", "gemini")}
        used |= {k + ".tip" for k in ("token.used", "token.new", "token.out", "token.cached")}
        self.assertEqual(used - set(words.KOREAN), set())
        self.assertEqual(set(words.KOREAN) - used, set())

    def test_no_korean_in_screen_code(self):
        for name in ("ui/app.js", "ui/flow.js", "ui/words.js", "ui/index.html", "mac/App.swift"):
            text = re.sub(r"/\*.*?\*/|(?<!:)//[^\n]*", "", (ROOT / name).read_text("utf-8"), flags=re.S)
            self.assertNotRegex(text.replace("ko: '한국어'", ""), "[가-힣]", name)


class Logic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.base, self.proj = base / "Projects", base / "Projects/demo"
        self.proj.mkdir(parents=True)
        (self.proj / "a.py").write_text("one\ntwo\nthree\n")
        self.g = server.Glimpse(base, [self.base])
        self.g.poll(True)

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, kind, tool=None, args=None, tid="t1"):
        self.g.hook({"hook_event_name": kind, "session_id": "s", "cwd": str(self.proj), "tool_name": tool, "tool_input": args, "tool_use_id": tid})

    def test_edit_once(self):
        args = {"file_path": str(self.proj / "a.py"), "old_string": "two", "new_string": "2\n2b"}
        self.send("PreToolUse", "Edit", args)
        item = self.g.items[-1]
        self.assertEqual((item["added"], item["removed"], item["status"], item["new"]), (2, 1, "pending", False))
        (self.proj / "a.py").write_text("one\n2\n2b\nthree\n")
        self.g.poll()
        self.send("PostToolUse", "Edit", args)
        self.g.poll(); self.g.poll()
        self.assertEqual([i["status"] for i in self.g.items], ["done"])

    def test_rejected_edit(self):
        self.send("PreToolUse", "Write", {"file_path": str(self.proj / "n.py"), "content": "x = 1\n"})
        self.assertTrue(self.g.items[-1]["new"])
        self.send("Stop")
        self.assertEqual(self.g.items[-1]["status"], "failed")
        self.assertNotIn("n.py", str(self.g.map_of(self.g.projects[str(self.proj)])))

    def test_folder_change_and_new_project(self):
        (self.proj / "a.py").write_text("one\ntwo\nfour\n")
        new = self.base / "fresh"; new.mkdir(); (new / "m.js").write_text("let a = 1\n")
        self.g.poll(); self.assertEqual(self.g.items, [])
        self.g.poll()
        self.assertEqual(sorted((i["name"], i["file"], i["source"]) for i in self.g.items), [("demo", "a.py", "folder"), ("fresh", "m.js", "folder")])

    def test_command_change_belongs_to_working_agent(self):
        self.send("UserPromptSubmit")
        (self.proj / "a.py").write_text("changed\n")
        self.g.poll(); self.g.poll()
        self.assertEqual(self.g.items[-1]["source"], "claude")

    def test_watched_folders(self):
        home = Path(os.path.realpath(self.tmp.name))
        (home / "Work").mkdir()
        file = home / "config.json"
        with mock.patch.object(server, "HOME", home), mock.patch.dict(os.environ, {"HOME": str(home)}):
            bases = lambda: {b.name for b in server.Glimpse(home, None).bases}
            self.assertEqual(bases(), {"Projects"})
            for folders in ("~/Work", 3, None, {}, [1, "", "Work", "~/none", "~", "/", str(home)]):      # 잘못된 값
                file.write_text(json.dumps({"folders": folders}))
                self.assertEqual(bases(), {"Projects"}, folders)
            for text in ("[]", "{", '{"folders": ["~/Work",]}'):
                file.write_text(text)
                self.assertEqual(bases(), {"Projects"}, text)
                self.assertEqual((home / "config-broken.json").read_text(), text)
            file.write_text(json.dumps({"folders": ["~/Work", str(home / "Work")]}))
            self.assertEqual(bases(), {"Projects", "Work"})

    def test_saving_keeps_watched_folders(self):
        self.g.config_file.write_text(json.dumps({"folders": ["~/Work"]}))      # 앱을 켜 둔 동안 고친 것
        self.g.configure({"project": str(self.proj), "area": "f:a.py", "label": "시작"})
        saved = json.loads(self.g.config_file.read_text())
        self.assertEqual((saved["folders"], saved[str(self.proj)]["labels"]), (["~/Work"], {"f:a.py": "시작"}))

    def test_silent_session_expires(self):
        self.send("UserPromptSubmit")
        self.assertEqual(len(self.g.told), 1)
        for s in self.g.sessions.values(): s["last"] -= 4000
        self.g.poll()
        self.assertEqual(self.g.told, [])

    def test_bulk_is_one_log(self):
        for i in range(40): (self.proj / f"x{i}.py").write_text("a")
        self.g.poll(); self.g.poll()
        self.assertEqual(self.g.items, [])
        self.assertIn("40개", self.g.logs[-1]["text"])

    def test_deleted_project_leaves_view(self):
        (self.proj / "a.py").write_text("one\n")
        self.g.poll(); self.g.poll()
        self.assertEqual([m["name"] for m in self.g.hello()["maps"]], ["demo"])
        (self.proj / "a.py").unlink()
        self.g.poll()
        self.assertEqual(self.g.hello()["maps"], [])

    def test_request_text(self):
        wake = '<wake reason="mention">\n<message from="human" trust="principal" id="x">탭을 &lt;b&gt; 추가해 줘</message><system-note>a</system-note></wake>'
        self.assertEqual(server.request_text(wake), "탭을 <b> 추가해 줘")
        self.assertEqual(server.request_text("<system-reminder>x</system-reminder>"), "")
        self.assertEqual(server.request_text('<relay from="x"><cited author="user">이어서 해 줘</cited><note>n</note></relay>'), "이어서 해 줘")
        self.assertEqual(server.request_text("<div> 이걸\n고쳐 줘"), "<div> 이걸 고쳐 줘")

    def test_secret_hidden(self):
        self.send("PreToolUse", "Write", {"file_path": str(self.proj / ".env.local"), "content": "KEY=abc123"})
        self.assertNotIn("abc123", json.dumps(self.g.items))


class FlowTokens(unittest.TestCase):
    """기록 파일에서 토큰과 작업의 짝을 읽는다."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(os.path.realpath(self.tmp.name))
        self.proj, self.logs = base / "P/demo", base / "logs"
        self.proj.mkdir(parents=True); self.logs.mkdir()
        (self.proj / "a.py").write_text("one\n")
        self.g = server.Glimpse(base, [base / "P"])
        self.g.flows.roots = [self.logs]
        self.file = self.logs / "s.jsonl"
        self.file.touch()

    def tearDown(self):
        self.tmp.cleanup()

    def send(self, kind, tool=None, args=None, tid=None, agent="claude", **more):
        self.g.hook(dict({"hook_event_name": kind, "session_id": "s", "cwd": str(self.proj), "tool_name": tool, "tool_input": args,
                          "tool_use_id": tid, "transcript_path": str(self.file)}, **more), agent)

    @staticmethod
    def line(kind, after=1.0, **more):
        at = datetime.fromtimestamp(time.time() + after, timezone.utc).isoformat().replace("+00:00", "Z")
        return json.dumps(dict({"type": kind, "timestamp": at}, **more)) + "\n"

    def answer(self, key, new, cached, out, tools=(), after=1.0, write=0):
        return self.line("assistant", after, message={"id": key, "usage": {"input_tokens": new, "cache_creation_input_tokens": write, "cache_read_input_tokens": cached, "output_tokens": out},
                                                      "content": [{"type": "tool_use", "id": t} for t in tools]})

    def result(self, *calls, bad=False):
        return self.line("user", message={"content": [{"type": "tool_result", "tool_use_id": c, "is_error": bad} for c in calls]})

    def write(self, *lines, path=None):
        with open(path or self.file, "a", encoding="utf-8") as f:
            f.write("".join(lines))

    def view(self):
        self.g.flows.step()
        return self.g.flows.views()[-1]

    def test_repeated_answer_counts_once(self):
        self.send("UserPromptSubmit", prompt="만들어 줘")
        self.write(self.answer("m1", 10, 100, 5, write=20), self.answer("m1", 10, 100, 5, write=20), self.answer("m1", 10, 100, 9, write=20), self.answer("m2", 1, 130, 2))
        v = self.view()
        self.assertEqual((v["total"], v["count"], v["bars"]), ([31, 11, 230], 2, [[30, 9, 0], [1, 2, 0]]))
        self.assertEqual(self.view()["total"], [31, 11, 230])

    def test_reads_only_new_part_and_waits_for_whole_line(self):
        self.send("UserPromptSubmit", prompt="가")
        last = self.answer("m2", 7, 0, 7)
        self.write(self.answer("m1", 1, 0, 1), last[:40])
        self.assertEqual(self.view()["total"], [1, 1, 0])
        at = self.g.flows.flows["s"].tail.offset
        self.assertEqual(at, self.file.stat().st_size - 40)
        self.write(last[40:])
        self.assertEqual(self.view()["total"], [8, 8, 0])
        self.assertGreater(self.g.flows.flows["s"].tail.offset, at)

    def test_new_request_starts_over_but_notice_does_not(self):
        self.write(self.answer("old", 500, 0, 500, after=-60))
        self.send("UserPromptSubmit", prompt="하나")
        self.send("PreToolUse", "Read", {"file_path": "a.py"}, "r1")
        self.write(self.answer("m1", 3, 0, 3))
        self.assertEqual(self.view()["total"], [3, 3, 0])
        self.send("UserPromptSubmit", prompt="<task-notification>끝남</task-notification>")
        v = self.view()
        self.assertEqual((v["total"], v["ask"], len(v["cells"])), ([3, 3, 0], "하나", 1))
        with mock.patch("time.time", return_value=time.time() + 30):
            self.send("UserPromptSubmit", prompt="둘")
            v = self.view()
            self.assertEqual((v["total"], v["ask"], v["cells"]), ([0, 0, 0], "둘", []))

    def test_started_in_the_middle(self):
        self.write(self.line("user", -90, message={"content": "먼저 한 일"}), self.answer("m0", 9, 0, 9, after=-80),
                   self.line("user", -50, message={"content": "지금 할 일"}), self.answer("m1", 4, 0, 4, after=-40), self.line("user", -30, isMeta=True, message={"content": "덧붙임"}))
        self.send("PreToolUse", "Bash", {"command": "ls"}, "b1")
        self.assertEqual(self.view()["total"], [4, 4, 0])

    def test_growth_only_when_paired(self):
        self.send("UserPromptSubmit", prompt="가")
        for t in ("t1", "t2", "t3", "t4"): self.send("PreToolUse", "Read", {"file_path": "a.py"}, t)
        self.write(self.answer("m1", 100, 0, 10, ["t1"]), self.result("t1"), self.answer("m2", 50, 100, 10, ["t2", "t3"]), self.result("t2", "t3"),
                   self.answer("m3", 50, 150, 10, ["t4"]), self.result("t4", bad=True), self.line("attachment"), self.answer("m4", 50, 200, 10))
        cells = self.view()["cells"]
        self.assertEqual([c["plus"] for c in cells], [50, 0, 0, 0])
        self.assertEqual([c["state"] for c in cells], ["ok", "ok", "ok", "bad"])

    def test_cells(self):
        self.send("UserPromptSubmit", prompt="가")
        self.send("PostToolUse", "Grep", {"pattern": "x"}, "g", tool_response={"numFiles": 3})      # 순서가 바뀐 훅
        self.send("PreToolUse", "Grep", {"pattern": "x"}, "g")
        self.send("PreToolUse", "Write", {"file_path": str(self.proj / "n.py"), "content": "x = 1\n"}, "w")
        self.send("PreToolUse", "Bash", {"command": "sleep 9", "description": "기다리기"}, "b")
        cells = self.view()["cells"]
        self.assertEqual([(c["name"], c["note"], c["state"], c["file"]) for c in cells],
                         [('"x" 찾기', "파일 3개", "ok", None), ("n.py 작성", "작성 중", "run", "n.py"), ("기다리기", "실행 중", "run", None)])
        self.send("Stop")
        v = self.g.flows.views()[-1]
        self.assertEqual(([c["state"] for c in v["cells"]], v["busy"]), (["ok", "end", "end"], False))

    def test_names(self):
        self.assertEqual(flow.title("Read", {"file_path": "/a" * 80 + "/app.js"}), ("cell.read", {"file": "app.js"}))      # 경로가 길어도 파일 이름은 그대로
        self.assertEqual(flow.title("Grep", {"pattern": "x  y"}), ("cell.find", {"text": "x y"}))
        self.assertEqual(flow.title("Bash", {"command": "ls"}), (None, "ls"))
        self.assertEqual(flow.title("Bash", {}), (None, "Bash"))
        self.assertEqual(flow.outcome("Read", {"file": {"numLines": 3}}), ("note.lines", {"n": 3}))

    def test_helper(self):
        self.send("UserPromptSubmit", prompt="가")
        folder = self.logs / "s/subagents"; folder.mkdir(parents=True)
        self.write(self.answer("h1", 5, 50, 6), path=folder / "agent-abc.jsonl")
        (folder / "agent-abc.meta.json").write_text('{"description": "자료 조사"}')
        self.write(self.answer("m1", 1, 0, 1))
        self.send("PreToolUse", "Agent", {"description": "자료 조사"}, "a1")
        self.send("SubagentStart", agent_id="abc")
        self.send("PreToolUse", "Read", {"file_path": "a.py"}, "r", agent_id="abc")
        v = self.view()
        self.assertEqual((v["total"], v["main"], v["helpers"]), ([6, 7, 50], [1, 1, 0], [{"id": "abc", "name": "자료 조사", "busy": True, "total": [5, 6, 50]}]))
        self.assertEqual([(c["kind"], c["hub"]) for c in v["cells"]], [("Read", "abc")])
        self.send("SubagentStop", agent_id="abc", agent_transcript_path=str(folder / "agent-abc.jsonl"))
        self.assertFalse(self.view()["helpers"][0]["busy"])
        self.send("SubagentStart", agent_id="../../x")
        self.assertEqual(len(self.view()["helpers"]), 1)

    def test_codex(self):
        def count(total, new, cached, out):
            return self.line("event_msg", payload={"type": "token_count", "info": {"total_token_usage": {"total_tokens": total}, "last_token_usage": {"input_tokens": new, "cached_input_tokens": cached, "output_tokens": out}}})
        self.send("UserPromptSubmit", prompt="가", agent="codex")
        self.send("PreToolUse", "Bash", {"command": "ls"}, "c1", agent="codex")
        self.write(self.line("event_msg", payload={"type": "token_count", "info": None}), count(110, 100, 80, 10), count(110, 100, 80, 10),
                   self.line("response_item", payload={"type": "custom_tool_call_output", "call_id": "other"}), count(230, 115, 100, 5))
        v = self.view()
        self.assertEqual((v["total"], v["count"], v["cells"][0]["state"]), ([35, 15, 180], 2, "end"))

    def test_unknown_is_not_zero(self):
        self.send("UserPromptSubmit", prompt="가", agent="gemini")
        self.assertIsNone(self.view()["total"])
        self.assertIsNone(flow.allowed("/etc/x.jsonl"))
        self.assertIsNone(flow.allowed(str(self.logs / "../outside.jsonl"), [self.logs]))
        (self.logs / "link.jsonl").symlink_to(self.proj / "a.py")
        self.assertIsNone(flow.allowed(str(self.logs / "link.jsonl"), [self.logs]))
        self.assertEqual(flow.allowed(str(self.file), [self.logs]), self.file)

    def test_no_words_kept(self):
        self.send("UserPromptSubmit", prompt="가")
        self.write(self.answer("m1", 1, 0, 1), self.line("user", message={"content": "비밀 이야기"}), self.line("assistant", message={"id": "m2", "usage": {"input_tokens": 1}, "content": [{"type": "text", "text": "비밀 이야기"}]}))
        self.assertEqual(self.view()["count"], 2)
        f = self.g.flows.flows["s"]
        self.assertNotIn("비밀", repr([vars(t) for t in f.tails()]) + json.dumps(f.view(), ensure_ascii=False))


class Settings(unittest.TestCase):
    def test_other_hooks_survive(self):
        mine = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}}
        on = install.with_hooks(mine)
        self.assertEqual(on, install.with_hooks(on))
        self.assertIn(mine["hooks"]["Stop"][0], on["hooks"]["Stop"])
        self.assertEqual(install.with_hooks(on, False), mine)
        for agent in install.AGENTS:
            self.assertEqual(install.with_hooks(install.with_hooks({}, True, agent), False, agent), {})


class OtherAgents(Logic):
    def test_codex_patch(self):
        patch = "*** Begin Patch\n*** Update File: a.py\n@@\n one\n-two\n+2\n three\n*** Add File: sub/b.py\n+x = 1\n*** Delete File: old.py\n*** End Patch"
        (self.proj / "old.py").write_text("bye\n")
        event = {"session_id": "c", "cwd": str(self.proj), "tool_name": "apply_patch", "tool_use_id": "p", "tool_input": {"command": patch}}
        self.g.hook(dict(event, hook_event_name="PreToolUse"), "codex")
        got = [(i["file"], i["added"], i["removed"], i["source"], i["status"]) for i in self.g.items]
        self.assertEqual(got, [("a.py", 1, 1, "codex", "pending"), ("sub/b.py", 1, 0, "codex", "pending"), ("old.py", 0, 1, "codex", "pending")])
        self.assertEqual(self.g._busy(), [{"agent": "codex", "project": str(self.proj)}])
        (self.proj / "a.py").write_text("one\n2\nthree\n"); (self.proj / "old.py").unlink()     # b.py는 실패했다고 가정
        self.g.hook(dict(event, hook_event_name="PostToolUse"), "codex")
        self.assertEqual([i["status"] for i in self.g.items], ["done", "failed", "done"])
        self.g.poll(); self.g.poll()
        self.assertEqual(len(self.g.items), 3)

    def test_gemini(self):
        base = {"session_id": "g", "cwd": str(self.proj), "tool_name": "replace", "tool_input": {"file_path": "a.py", "old_string": "two", "new_string": "2"}}
        self.g.hook(dict(base, hook_event_name="BeforeTool"), "gemini")
        self.assertEqual((self.g.items[-1]["source"], self.g.items[-1]["added"]), ("gemini", 1))
        self.g.hook(dict(base, hook_event_name="AfterTool", tool_response={"error": "x"}), "gemini")
        self.assertEqual(self.g.items[-1]["status"], "failed")

    def test_unmatched_patch_falls_back(self):
        self.assertIsNone(agents.patched("update", [[("-", "nope")]], "one\n"))


class Http(unittest.TestCase):
    def test_hook_script_and_auth(self):
        with tempfile.TemporaryDirectory() as d:
            data, proj = Path(d) / "data dir", Path(os.path.realpath(d)) / "P/demo"
            proj.mkdir(parents=True)
            env = dict(os.environ, CODEGLIMPSE_DATA=str(data))
            hook = lambda e: subprocess.run(["/bin/sh", str(ROOT / "hook.sh")], input=json.dumps(e).encode(), env=env, capture_output=True, timeout=5)
            self.assertEqual(hook({}).returncode, 0)          # 뷰어가 꺼져 있을 때
            p = subprocess.Popen([sys.executable, str(ROOT / "server.py"), "--data", str(data), "--base", str(proj.parent), "--port", "0"], stdout=subprocess.PIPE, text=True)
            try:
                url = p.stdout.readline().split()[1]
                root = url.split("/?")[0]
                self.assertEqual(urllib.request.urlopen(root + "/").status, 200)
                ports = subprocess.run(["lsof", "-nP", "-a", "-p", str(p.pid), "-i"], capture_output=True, text=True).stdout.splitlines()[1:]
                self.assertEqual([l.split()[8] for l in ports if "(LISTEN)" in l], [root.split("//")[1]])      # 이 맥 안에서만 듣는다
                self.assertEqual([l for l in ports if "UDP" in l], [])
                for path, head in (("/events?t=x", {}), ("/file", {}), ("/", {"Host": "evil.example"})):
                    with self.assertRaises(urllib.error.HTTPError) as c:
                        urllib.request.urlopen(urllib.request.Request(root + path, headers=head))
                    self.assertEqual(c.exception.code, 403)
                r = hook({"hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(proj), "tool_name": "Write", "tool_use_id": "1", "tool_input": {"file_path": str(proj / "a.js"), "content": "let 가 = 1\n"}})
                self.assertEqual((r.returncode, r.stdout), (0, b""))
                with urllib.request.urlopen(url.replace("/?", "/events?")) as s:
                    s.readline()
                    hello = json.loads(s.readline().decode()[6:])
                self.assertEqual(hello["items"][0]["rows"], [["+", 1, "let 가 = 1"]])
                self.assertEqual(oct((data / "header").stat().st_mode & 0o777), "0o600")
            finally:
                p.kill(); p.wait(); p.stdout.close()
            self.assertEqual(hook({}).returncode, 0)          # 비정상 종료로 포트 파일이 남았을 때


class Screen(unittest.TestCase):
    ORDER = ["fold", "power", "logs", "language", "mini"]
    CHECK = """
      while (!greeted || innerWidth !== width) await new Promise(r => setTimeout(r, 20));
      const bad = [], bar = document.querySelector('.bar');
      say(); say();      // 안내가 없을 때 또 지워도 재생이 멈추지 않는다
      $('mini').hidden = false;      // 맥 앱에서만 보이는 단추
      for (const code of Object.keys(LANGS)) {
        await learn(code);
        for (const [fold, log, on] of [[0,0,1],[1,0,1],[0,1,0],[1,1,0]]) {
          setSolo(!!fold); document.querySelector('main').classList.toggle('logs', !!log); $('history').hidden = !log; setActive(!!on);
          for (const b of bar.querySelectorAll('button:not([role])')) {
            const r = b.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
            if (r.left < 0 || r.right > innerWidth || !b.contains(hit) || b.scrollWidth > b.clientWidth || !b.textContent && !b.title) bad.push([code, fold, log, on, b.id].join());
          }
          if (document.querySelector('header').offsetHeight > 56) bad.push(code + ' 두 줄');
        }
      }
      return bad.join(' ') || 'ok ' + [...bar.querySelectorAll('button:not([role])')].map(b => b.id).join();
    """

    # 저장된 선택마다 화면을 새로 열어 실제로 쓰는 언어를 본다
    START = """
      const out = [], address = performance.getEntriesByType('navigation')[0].name;
      for (const saved of [null, 'ko', 'zh', 'xx']) {
        if (saved) localStorage.setItem('lang', saved); else localStorage.removeItem('lang');
        const f = document.createElement('iframe');
        f.src = address;
        document.body.append(f);
        while (!f.contentDocument?.querySelector('#power')?.textContent) await new Promise(r => setTimeout(r, 20));
        out.push(`${saved}:${f.contentDocument.documentElement.lang}:${f.contentDocument.querySelector('#power').textContent}`);
        f.remove();
      }
      return out.join(' | ');
    """

    def look(self, check, widths):
        """실제 서버의 화면을 화면 밖 창에 띄워 너비마다 검사한 결과를 줄로 돌려준다."""
        with tempfile.TemporaryDirectory() as d:
            base, tool = Path(os.path.realpath(d)) / "P", Path(d) / "screen"
            base.mkdir()
            subprocess.run(["xcrun", "swiftc", str(ROOT / "tests/Screen.swift"), "-o", str(tool)], check=True, capture_output=True)
            p = subprocess.Popen([sys.executable, "-B", str(ROOT / "server.py"), "--data", str(Path(d) / "data"), "--base", str(base), "--port", "0"], stdout=subprocess.PIPE, text=True)
            try:
                return subprocess.run([str(tool), p.stdout.readline().split()[1], check, ",".join(widths)], capture_output=True, text=True, timeout=60).stdout.splitlines()
            finally:
                p.kill(); p.wait(); p.stdout.close()

    def test_header_buttons_are_always_visible(self):
        """큰 창에서는 창 너비, 언어, 흐름 접기, 기록, 활성화와 상관없이 위쪽 단추가 모두 한 줄에 보이고 눌린다."""
        widths = ["780", "853", "1000", "1001", "1240", "1920"]
        self.assertEqual(self.look(self.CHECK, widths), [f"{w} ok {','.join(self.ORDER)}" for w in widths])

    def test_starts_in_english_unless_chosen(self):
        """맥의 언어가 한국어여도 처음에는 영어이고, 직접 고른 언어는 그대로 쓴다."""
        word = lambda code: json.loads((ROOT / "ui/lang" / (code + ".json")).read_text("utf-8"))["power.on"]
        want = [("null", "en", "en"), ("ko", "ko", "ko"), ("zh", "zh-Hans", "zh"), ("xx", "en", "en")]
        self.assertEqual(self.look(self.START, ["1240"]), ["1240 " + " | ".join(f"{s}:{h}:{word(c)}" for s, h, c in want)])
        self.assertNotIn("preferredLanguages", (ROOT / "mac/App.swift").read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
