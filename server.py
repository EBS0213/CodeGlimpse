#!/usr/bin/env python3
"""CodeGlimpse 로컬 서버. AI 도구의 훅과 폴더 변경을 받아 화면에 전달한다. 표준 라이브러리만 쓴다."""
import argparse
import difflib
import hmac
import html
import json
import os
import queue
import re
import secrets
import sys
import threading
import time
import zlib
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import agents
import flow
import structure
import words

HERE = Path(__file__).resolve().parent
HOME = Path(os.path.realpath(os.path.expanduser("~")))
PORT = 47615
CODE = set(".py .js .jsx .ts .tsx .mjs .cjs .vue .svelte .swift .html .css .scss .sh .command .sql .go .rs .java "
           ".kt .c .h .cpp .m .rb .php .yaml .yml .toml .md".split())
SKIP = {"node_modules", "__pycache__", "venv", "dist", "build", "out", "output", "outbox", "data", "logs", "log",
        "agent-runs", "DerivedData", "Pods", "vendor", "target", "coverage", "tmp"}
SNAPSHOT = re.compile(r"backup|(^|\D)20\d{6}(\D|$)", re.I)      # 날짜가 붙은 보관용 사본
SECRET = re.compile(r"(^|/)(\.env[^/]*|[^/]*\.(pem|key|p12|pfx)|[^/]*(credential|secret|token)[^/]*\.(json|txt|ya?ml|toml))$", re.I)
EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
MAX_FILE, MAX_FILES, MAX_ROWS, BULK = 200_000, 3000, 1500, 25
CONTEXT = 3


def read_text(path):
    try:
        if os.path.getsize(path) > MAX_FILE:
            return None
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def diff_rows(old, new):
    """[[종류, 줄 번호, 내용]]. 종류: '+' 추가, '-' 삭제, ' ' 그대로, '~' 생략."""
    a, b = old.splitlines(), new.splitlines()
    rows, added, removed = [], 0, 0
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=len(a) + len(b) > 4000)
    for n, hunk in enumerate(matcher.get_grouped_opcodes(CONTEXT)):
        if n:
            rows.append(["~", 0, ""])
        for tag, a1, a2, b1, b2 in hunk:
            if tag == "equal":
                rows += [[" ", b1 + i + 1, s] for i, s in enumerate(b[b1:b2])]
                continue
            rows += [["-", a1 + i + 1, s] for i, s in enumerate(a[a1:a2])]
            rows += [["+", b1 + i + 1, s] for i, s in enumerate(b[b1:b2])]
            removed += a2 - a1
            added += b2 - b1
    return trim(rows), added, removed


def trim(rows):
    short = [[k, n, s if len(s) <= 400 else s[:400] + " …"] for k, n, s in rows[:MAX_ROWS]]
    if len(rows) > MAX_ROWS:
        short.append(notice("rows.cut", n=len(rows) - MAX_ROWS))
    return short


def notice(key, **values):
    """코드 대신 보여 줄 안내 줄. 네 번째 값은 화면이 언어에 맞게 쓸 [이름, 값]이다."""
    return ["~", 0, words.korean(key, values), [key, values]]


def apply_tool(tool, args, old):
    """도구 입력으로 완성될 파일 내용을 계산한다. 계산할 수 없으면 None."""
    if tool == "Write":
        return args.get("content", "")
    if tool == "NotebookEdit":
        return None
    text = old
    for e in args.get("edits") or [args]:
        before, after = e.get("old_string", ""), e.get("new_string", "")
        if not before:
            text = after if not text else None
        elif before in text:
            text = text.replace(before, after) if e.get("replace_all") else text.replace(before, after, 1)
        else:
            return None
        if text is None:
            return None
    return text


class Project:
    def __init__(self, root, flat):
        self.root, self.flat = root, flat
        self.temp = flat and str(root).startswith(("/tmp", "/private", "/var"))
        self.name = words.korean("project.temp", {}) if self.temp else (root.name or str(root))
        self.files = {}      # 상대 경로 -> (수정 시각, 크기)
        self.texts = {}      # 상대 경로 -> 압축한 내용
        self.refs = {}
        self.hot = 0.0       # 이 시각까지는 자주 살핀다
        self.waiting = {}    # 폴더 감시에서 처음 본 변경: 상대 경로 -> (수정 시각, 크기)

    def text(self, rel):
        blob = self.texts.get(rel)
        return "" if blob is None else zlib.decompress(blob).decode()

    def remember(self, rel, text, stamp=None):
        if stamp is None:
            try:
                st = os.stat(self.root / rel)
                stamp = (st.st_mtime_ns, st.st_size)
            except OSError:
                stamp = (0, 0)
        self.files[rel] = stamp
        self.waiting.pop(rel, None)
        if text is not None:
            self.texts[rel] = zlib.compress(text.encode(), 1)
            self.refs[rel] = structure.references(rel, text)
        else:
            self.texts.pop(rel, None)
            self.refs[rel] = set()

    def forget(self, rel):
        for d in (self.files, self.texts, self.refs, self.waiting):
            d.pop(rel, None)

    def scan(self):
        found, folders = {}, deque([""])        # 얕은 폴더부터 살펴야 파일이 많아도 주요 폴더가 빠지지 않는다
        while folders and len(found) < MAX_FILES:
            rel = folders.popleft()
            try:
                entries = list(os.scandir(self.root / rel))
            except OSError:
                continue
            for e in entries:
                name = e.name
                path = rel + "/" + name if rel else name
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not (self.flat or name.startswith(".") or name in SKIP or SNAPSHOT.search(name)
                                or name.endswith((".app", ".xcassets"))):
                            folders.append(path)
                    elif e.is_file(follow_symlinks=False) and os.path.splitext(name)[1].lower() in CODE \
                            and not name.startswith(".") and not SECRET.search(path):
                        st = e.stat()
                        if st.st_size <= MAX_FILE:
                            found[path] = (st.st_mtime_ns, st.st_size)
                except OSError:
                    continue
        return found


class Glimpse:
    def __init__(self, data_dir, bases):
        self.dir = data_dir
        self.config_file, self.history_file = data_dir / "config.json", data_dir / "history.jsonl"
        self.config = self._load_config()
        self.bases = sorted({Path(os.path.realpath(b)) for b in bases or watched(self.config)}, key=lambda b: -len(str(b)))
        self.lock = threading.RLock()
        self.projects, self.items, self.logs = {}, [], []
        self.sessions = {}   # 세션 id -> {"last": 시각, "project": 경로, "busy": bool, "agent": 이름}
        self.told = []       # 마지막으로 화면에 알린 진행 중 목록
        self.expected = {}   # 결과를 기다리는 조각 id -> 완성될 내용(지울 파일은 None)
        self.listeners = []  # 열려 있는 화면마다 하나씩 있는 소식 대기열
        self.flows = flow.Flows(self, request_text)
        self.serial = int(time.time() * 1000)
        self._load_history()

    # ---- 저장 ----
    def _load_config(self):
        """설정: {프로젝트 경로: 영역 이름과 옮긴 파일, "folders": [더 감시할 상위 폴더]}. 잘못 고친 파일은 사본을 남기고 기본값을 쓴다."""
        try:
            text = self.config_file.read_text("utf-8")
        except (OSError, UnicodeDecodeError):
            return {}
        try:
            config = json.loads(text)
            if isinstance(config, dict):
                return {k: v for k, v in config.items() if k == "folders" or isinstance(v, dict)}
        except ValueError:
            pass
        self._write(self.config_file.with_name("config-broken.json"), text)
        return {}

    def _load_history(self):
        try:
            lines = self.history_file.read_text("utf-8").splitlines()
        except OSError:
            return
        keep = lines[-200:]
        for line in keep:
            try:
                self.items.append(json.loads(line))
            except ValueError:
                continue
        if len(lines) > 1000:
            self._write(self.history_file, "\n".join(keep) + "\n")

    @staticmethod
    def _write(path, text):
        temp = path.with_suffix(".tmp")
        with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(temp, path)

    def _save_item(self, item):
        with open(os.open(self.history_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")

    # ---- 화면 전달 ----
    def publish(self, kind, data):
        for q in list(self.listeners):
            q.put((kind, data))

    def hello(self):
        """새로 열린 화면에 보내는 전체 상태."""
        return {"items": self.items[-200:], "logs": self.logs[-200:], "maps": [self.map_of(p) for p in self._visible()],
                "busy": self._busy(), "flows": self.flows.views(), "serial": self.serial}

    def _visible(self):
        used = {i["project"] for i in self.items[-200:]} | {s["project"] for s in self.sessions.values()}
        return [p for p in self.projects.values() if str(p.root) in used and p.refs]

    def _busy(self):
        # 끝났다는 알림 없이 꺼진 작업이 계속 진행 중으로 남지 않게 한 시간 동안 소식이 없으면 뺀다.
        on = {(s["agent"], s["project"]) for s in self.sessions.values() if s["busy"] and s["last"] > time.time() - 3600}
        return [{"agent": a, "project": p} for a, p in sorted(on)]

    def _tell_busy(self):
        busy = self._busy()
        if busy != self.told:
            self.told = busy
            self.publish("busy", busy)
            return True
        return False

    def map_of(self, project):
        mine = self.config.get(str(project.root), {})
        out = structure.build(project.refs, mine.get("labels"), mine.get("moves"))
        return dict(out, project=str(project.root), name=project.name, temp=project.temp)

    def log(self, root, source, key, **values):
        entry = words.put({"ts": time.time(), "project": str(root), "source": source}, "text", key, **values)
        self.logs = self.logs[-399:] + [entry]
        self.publish("log", entry)

    # ---- 프로젝트 찾기 ----
    def locate(self, path, cwd=None):
        """파일이 속한 프로젝트 폴더와, 하위 폴더를 살피지 않을지 여부."""
        path = Path(os.path.realpath(path))
        for parent in path.parents:
            if parent == HOME or parent in self.bases or parent == parent.parent:
                break
            if (parent / ".git").exists():
                return parent, False
        for base in self.bases:
            if base in path.parents:
                parts = path.relative_to(base).parts
                return (base / parts[0], False) if len(parts) > 1 else (base, True)
        if cwd:
            cwd = Path(os.path.realpath(cwd))
            if cwd in path.parents and cwd != HOME and HOME in cwd.parents:
                return cwd, False
        return path.parent, True

    def project(self, root, flat, baseline=True):
        key = str(root)
        if key not in self.projects:
            p = self.projects[key] = Project(root, flat)
            if baseline:
                for rel, stamp in p.scan().items():
                    p.remember(rel, read_text(root / rel), stamp)
        return self.projects[key]

    # ---- 코드 조각 ----
    def add_item(self, project, rel, old, new, status, ms=None, session=None, tool_id=None, source="claude", rows=None,
                 expected=None):
        if SECRET.search(rel):
            rows, added, removed = [notice("rows.secret")], 0, 0
        elif rows is None:
            rows, added, removed = diff_rows(old, new)
        else:
            added, removed = sum(r[0] == "+" for r in rows), 0
        if not rows:
            return None
        self.serial += 1
        item = {"id": self.serial, "ts": time.time(), "project": str(project.root), "name": project.name, "file": rel,
                "new": rel not in project.files, "rows": rows, "added": added, "removed": removed, "ms": ms,
                "status": status, "source": source, "session": session, "tool": tool_id}
        self.items = self.items[-399:] + [item]
        if rel not in project.refs:      # 구조망에 자리를 먼저 만든다
            project.refs[rel] = structure.references(rel, new or "")
        self.publish("map", self.map_of(project))
        self.publish("item", item)
        if status == "done":
            self._save_item(item)
        else:
            self.expected[item["id"]] = expected
        return item

    def finish(self, item, ok):
        if item["status"] != "pending":
            return
        item["status"] = "done" if ok else "failed"
        self.expected.pop(item["id"], None)
        project, rel = self.projects.get(item["project"]), item["file"]
        if project:
            path = project.root / rel
            if ok and path.exists():
                project.remember(rel, None if SECRET.search(rel) else read_text(path))
            elif not path.exists() and not self._used(item):
                project.forget(rel)
            self.publish("map", self.map_of(project))
        self.publish("status", {"id": item["id"], "status": item["status"]})
        if ok:
            self._save_item(item)

    def settle(self, session):
        """승인이 거절되는 등 결과가 오지 않은 조각을 실제 파일과 비교해 정리한다."""
        for item in self.items:
            if item["session"] == session and item["status"] == "pending":
                project = self.projects.get(item["project"])
                self.finish(item, bool(project) and self._on_disk(project, item))

    def _used(self, item):
        """같은 새 파일을 기다리는 다른 조각이 있는지."""
        return any(i is not item and i["status"] == "pending" and i["file"] == item["file"] and i["project"] == item["project"]
                   for i in self.items)

    def _on_disk(self, project, item):
        path, expected = project.root / item["file"], self.expected.get(item["id"])
        if expected is None:
            return not path.exists()
        text = read_text(path)
        if text is None:
            return False
        if text == expected:
            return True
        lines = set(text.splitlines())
        fresh = [r[2] for r in item["rows"] if r[0] == "+" and r[2].strip() and not r[2].endswith(" …")]
        return bool(fresh) and all(s in lines for s in fresh)

    # ---- 훅 ----
    def hook(self, event, agent="claude"):
        agent = agent if agent in agents.NAMES else "claude"
        with self.lock:
            self._hook(agents.normalize(agent, event), agent)

    def _hook(self, event, agent):
        kind, sid, now = event.get("hook_event_name"), str(event.get("session_id", "")), time.time()
        cwd = event.get("cwd") or str(HOME)
        session = self.sessions.setdefault(sid, {"last": now, "project": "", "busy": False, "agent": agent})
        root = str(self.locate(os.path.join(cwd, "_"), cwd)[0])
        session["project"] = session["project"] or root
        tool, args, request, files = event.get("tool_name", ""), event.get("tool_input") or {}, "", None
        if kind == "UserPromptSubmit":
            self.settle(sid)
            session.update(busy=True, project=root)
            request = request_text(str(event.get("prompt", "")))
            if request:
                self.log(root, agent, "log.request", text=request[:80])
        elif kind == "PreToolUse":
            session["busy"] = True
            if tool == "apply_patch":
                self._patch(event, args, sid, cwd, int((now - session["last"]) * 1000), session)
            elif tool in EDIT_TOOLS:
                self._edit(event, tool, args, sid, cwd, int((now - session["last"]) * 1000), session)
            else:
                key, values = describe(tool, args)
                self.log(session["project"], agent, key, **values)
            if tool == "apply_patch" or tool in EDIT_TOOLS:
                files = [(i["file"], i["new"]) for i in self.items[-60:] if i["tool"] == event.get("tool_use_id") and i["session"] == sid]
        elif kind in ("PostToolUse", "PostToolUseFailure"):
            for item in self.items:
                if item["status"] == "pending" and item["tool"] and item["tool"] == event.get("tool_use_id"):
                    ok = kind == "PostToolUse"
                    if tool == "apply_patch":      # Codex는 패치가 실패해도 PostToolUse를 보낼 수 있다
                        ok = self._on_disk(self.projects[item["project"]], item)
                    self.finish(item, ok)
        elif kind in ("Stop", "SessionEnd"):
            self.settle(sid)
            if session["busy"]:
                self.log(session["project"], agent, "log.done")
            session["busy"] = False
            if kind == "SessionEnd":
                self.sessions.pop(sid, None)
        session["last"] = now
        self.flows.hook(kind, event, agent, session["project"], request, files)
        if self._tell_busy():
            project = self.projects.get(session["project"])
            if project:      # 코드가 나오기 전에도 구조망을 보여 준다
                self.publish("map", self.map_of(project))

    def _edit(self, event, tool, args, sid, cwd, ms, session):
        target = args.get("file_path") or args.get("notebook_path")
        if target:
            path, old = self._target(cwd, target)
            new = None if old is None else apply_tool(tool, args, old)
            rows = None
            if new is None:
                source = args.get("new_source") or "\n".join(e.get("new_string", "") for e in args.get("edits") or [args])
                rows = trim([["+", 0, s] for s in source.splitlines()])
            self._propose(event, path, old, new, rows, sid, cwd, ms, session)

    def _patch(self, event, args, sid, cwd, ms, session):
        for action, name, moved, hunks in agents.parse_patch(str(args.get("command", ""))):
            path, old = self._target(cwd, name)
            new = None if old is None else agents.patched(action, hunks, old)
            rows = None
            if new is None:
                rows = trim([[s, 0, t] for h in hunks for s, t in h])
            if moved:
                path = self._target(cwd, moved)[0]
            self._propose(event, path, old, new, rows, sid, cwd, ms, session, gone=action == "delete")
            ms = 0

    @staticmethod
    def _target(cwd, name):
        path = Path(os.path.realpath(os.path.join(cwd, name)))
        return path, read_text(path) if path.exists() else ""

    def _propose(self, event, path, old, new, rows, sid, cwd, ms, session, gone=False):
        root, flat = self.locate(path, cwd)
        project = self.project(root, flat)
        session["project"] = str(root)
        rel = path.relative_to(root).as_posix()
        self.log(root, session["agent"], "log.delete" if gone else "log.edit" if path.exists() else "log.write", file=rel)
        self.add_item(project, rel, old or "", new, "pending", ms, sid, event.get("tool_use_id"), session["agent"], rows,
                      None if gone else new or "")

    # ---- 폴더 감시 ----
    def watched(self):
        roots = []
        for base in self.bases:
            try:
                children = [Path(e.path) for e in os.scandir(base) if e.is_dir(follow_symlinks=False)]
            except OSError:
                continue
            roots += [c for c in children if c not in self.bases and not c.name.startswith((".", "_"))
                      and "backup" not in c.name.lower() and not c.name.endswith((".git", ".app"))]
        return roots

    def poll(self, first=False, everything=True):
        """everything이 거짓이면 AI가 일하고 있거나 최근에 바뀐 프로젝트만 살핀다."""
        if everything:
            for root in self.watched():
                with self.lock:
                    self.project(root, False, baseline=first)
        with self.lock:
            self._tell_busy()
            busy, projects = {b["project"] for b in self._busy()}, list(self.projects.values())
        for project in projects:
            if project.flat or not (everything or project.hot > time.time() or str(project.root) in busy):
                continue
            found = project.scan()
            with self.lock:
                self._compare(project, found)
        with self.lock:
            limit = time.time() - 900
            for item in self.items:
                if item["status"] == "pending" and item["ts"] < limit:
                    self.finish(item, self._on_disk(self.projects[item["project"]], item))
            if first:
                for project in self._visible():
                    self.publish("map", self.map_of(project))

    def _compare(self, project, found):
        gone = [r for r in project.files if r not in found and not (project.root / r).exists()]
        for rel in gone:
            project.forget(rel)
        ready = []
        for rel, stamp in found.items():
            if project.files.get(rel) == stamp:
                continue
            if project.waiting.get(rel) == stamp:     # 두 번 연속 같은 상태면 저장이 끝난 것이다
                ready.append((rel, stamp))
            else:
                project.waiting[rel] = stamp
        if ready or project.waiting:
            project.hot = time.time() + 600
        busy = {i["file"] for i in self.items if i["status"] == "pending" and i["project"] == str(project.root)}
        ready = [r for r in ready if r[0] not in busy]
        if len(ready) > BULK:
            self.log(project.root, "folder", "log.bulk", n=len(ready))
        # 명령으로 고친 파일은 훅에 내용이 없다. 이 프로젝트에서 일하는 AI가 하나뿐이면 그 AI의 작업으로 본다.
        working = {b["agent"] for b in self._busy() if b["project"] == str(project.root)}
        source = working.pop() if len(working) == 1 else "folder"
        changed = bool(gone)
        for rel, stamp in ready:
            new = read_text(project.root / rel)
            old = project.text(rel)
            if new is not None and new != old and len(ready) <= BULK:
                self.log(project.root, source, "log.changed" if rel in project.files else "log.saved", file=rel)
                self.add_item(project, rel, old, new, "done", source=source)
            project.remember(rel, new, stamp)
            changed = True
        if changed:
            self.publish("map", self.map_of(project))

    # ---- 화면 요청 ----
    def configure(self, body):
        with self.lock:
            project = self.projects[body["project"]]
            mine = self.config.setdefault(body["project"], {})
            if "label" in body:
                name = str(body["label"]).strip()[:30]
                labels = mine.setdefault("labels", {})
                labels.pop(body["area"], None)
                if name:
                    labels[body["area"]] = name
            else:
                mine.setdefault("moves", {})[body["file"]] = body["area"]
            saved = self._load_config()      # 앱을 켜 둔 동안 사용자가 고친 폴더 목록을 지우지 않는다
            if "folders" in saved:
                self.config["folders"] = saved["folders"]
            self._write(self.config_file, json.dumps(self.config, ensure_ascii=False, indent=1))
            self.publish("map", self.map_of(project))

    def content(self, root, rel):
        project = self.projects.get(root)
        if not project or rel not in project.files or SECRET.search(rel):
            return None
        text = read_text(project.root / rel)
        return None if text is None else trim([[" ", i + 1, s] for i, s in enumerate(text.splitlines())])


def request_text(prompt):
    """기록에 남길 요청 문구. 자동으로 붙은 태그는 빼고 사용자가 쓴 말만 남긴다."""
    if re.match(r"\s*<(wake|relay|coordinator-relay|cross-session-message|task-notification|system-)", prompt):
        said = re.findall(r'<message\b[^>]*trust="principal"[^>]*>(.*?)</message>|<cited author="user">(.*?)</cited>', prompt, re.S)
        prompt = html.unescape(" ".join(a or b for a, b in said))
    return " ".join(prompt.split())


def describe(tool, args):
    """기록에 남길 문장의 이름과 값."""
    if tool == "Read":
        return "log.read", {"file": os.path.basename(str(args.get("file_path") or args.get("path") or ""))}
    if tool == "Bash":
        return "log.run", {"text": str(args.get("description") or args.get("command", ""))[:80]}
    if tool in ("Grep", "Glob"):
        return "log.find", {"text": str(args.get("pattern", ""))[:60]}
    if tool in ("WebSearch", "WebFetch"):
        return "log.web", {"text": str(args.get("query") or args.get("url", ""))[:80]}
    return "log.helper", {"text": str(args.get("description") or tool)[:80]}


class Responder(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    glimpse = None

    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def file(self, args):
        rows = self.glimpse.content(args.get("project"), args.get("file"))
        return self.reply(404) if rows is None else self.reply(200, json.dumps(rows, ensure_ascii=False).encode())

    def stream(self):
        q = queue.Queue()
        with self.glimpse.lock:
            first = self.glimpse.hello()
            self.glimpse.listeners.append(q)
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.send_event("hello", first)
            while True:
                try:
                    event = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": \n\n")
                    self.wfile.flush()
                    continue
                self.send_event(*event)
        except OSError:
            pass
        finally:
            self.glimpse.listeners.remove(q)

    def send_event(self, kind, data):
        self.wfile.write(("event: %s\ndata: %s\n\n" % (kind, json.dumps(data, ensure_ascii=False))).encode())
        self.wfile.flush()


def handler(glimpse, token, port):
    hosts = {"127.0.0.1:%d" % port, "localhost:%d" % port}
    static = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
              "/flow.js": ("flow.js", "text/javascript"), "/words.js": ("words.js", "text/javascript"),
              "/style.css": ("style.css", "text/css")}
    static.update(("/lang/%s.json" % c, ("lang/%s.json" % c, "application/json")) for c in words.CODES)

    class Handler(Responder):
        def allowed(self, given):
            return self.headers.get("Host") in hosts and hmac.compare_digest((given or "").encode(), token.encode())

        def do_GET(self):
            url = urlparse(self.path)
            args = {k: v[0] for k, v in parse_qs(url.query).items()}
            if self.headers.get("Host") not in hosts:
                return self.reply(403)
            if url.path in static:
                name, kind = static[url.path]
                return self.reply(200, (HERE / "ui" / name).read_bytes(), kind)
            if not self.allowed(args.get("t")):
                return self.reply(403)
            if url.path == "/events":
                return self.stream()
            if url.path == "/file":
                return self.file(args)
            self.reply(404)

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            if not self.allowed(self.headers.get("X-Glimpse-Token")) or size > 20_000_000:
                self.close_connection = True
                return self.reply(403)
            raw = self.rfile.read(size)
            try:
                body = json.loads(raw)
                if self.path == "/hook":
                    glimpse.hook(body, self.headers.get("X-Glimpse-Agent", "claude"))
                elif self.path == "/config":
                    glimpse.configure(body)
                else:
                    return self.reply(404)
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                print("요청을 처리하지 못함:", type(e).__name__, e, file=sys.stderr, flush=True)
                return self.reply(400)
            self.reply(204)

    Handler.glimpse = glimpse
    return Handler


def watch(glimpse, parent):
    first, sweep = True, 0.0        # sweep: 모든 프로젝트를 다시 살필 시각
    while True:
        started = time.time()
        everything = started >= sweep
        try:
            glimpse.poll(first, everything)
        except Exception as e:  # 감시가 한 번 실패해도 계속 돌린다
            print("폴더 감시 오류:", type(e).__name__, e, file=sys.stderr, flush=True)
        first = False
        spent = time.time() - started
        if everything:              # 전체 확인에는 시간의 3% 정도만 쓴다
            sweep = time.time() + max(4.0, spent * 30)
        until = time.time() + (2.0 if everything else max(2.0, spent * 15))
        while time.time() < until:
            if parent and os.getppid() != parent:
                os._exit(0)
            time.sleep(0.5)


def watched(config):
    """감시할 상위 폴더: ~/Projects와 설정의 folders. 없는 폴더와 홈 전체를 훑게 되는 폴더는 뺀다."""
    more = config.get("folders")
    more = [f for f in more if isinstance(f, str) and f.startswith(("/", "~"))] if isinstance(more, list) else []
    found = [Path(os.path.realpath(os.path.expanduser(f))) for f in [str(HOME / "Projects"), *more]]
    return [p for p in found if p.is_dir() and p != HOME and p not in HOME.parents]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(HOME / "Library/Application Support/CodeGlimpse"))
    ap.add_argument("--base", action="append", help="parent folder to watch; can be given more than once")
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--child", action="store_true", help="exit when the app exits")
    opt = ap.parse_args()
    data = Path(opt.data)
    data.mkdir(parents=True, exist_ok=True, mode=0o700)
    glimpse = Glimpse(data, opt.base)
    token = secrets.token_urlsafe(24)
    ThreadingHTTPServer.daemon_threads = True
    try:
        server = ThreadingHTTPServer(("127.0.0.1", opt.port), BaseHTTPRequestHandler)
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = server.server_address[1]
    server.RequestHandlerClass = handler(glimpse, token, port)
    glimpse._write(data / "header", "X-Glimpse-Token: %s\n" % token)
    glimpse._write(data / "port", str(port))
    threading.Thread(target=glimpse.flows.run, daemon=True).start()
    threading.Thread(target=watch,args=(glimpse, os.getppid() if opt.child else 0), daemon=True).start()
    print("READY http://127.0.0.1:%d/?t=%s" % (port, token), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
