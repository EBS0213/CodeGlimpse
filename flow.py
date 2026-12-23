"""AI가 지금 하는 일의 흐름과, AI 도구가 남긴 기록 파일의 실제 토큰 수를 모은다.

기록 파일은 훅이 알려 준 것만, 새로 늘어난 부분만 이어 읽는다. 숫자와 작업 번호만 꺼내고 대화 내용은 남기지 않는다.
"""
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from words import put

HOME = Path(os.path.realpath(os.path.expanduser("~")))
ROOTS = [HOME / ".claude/projects", HOME / ".codex/sessions"]
CHUNK, BACK = 4 << 20, 1 << 20       # 한 번에 읽을 양, 요청 시각을 알 때 되돌아가 살필 양
MAX_FLOWS, MAX_CELLS, MAX_BARS = 20, 24, 48
QUIET, LINGER, PAUSE = 3600, 6, 0.4  # 소식 없는 작업을 끝난 것으로 볼 시간, 끝난 뒤 더 읽을 시간, 읽는 간격(초)
RUNNING = {"Read": "note.reading", "Bash": "note.running", "Grep": "note.finding", "Glob": "note.finding",
           "WebSearch": "note.searching", "WebFetch": "note.reading"}
DONE = {"Read": "note.read", "Bash": "note.ran", "Grep": "note.found", "Glob": "note.found", "WebSearch": "note.searched", "WebFetch": "note.read"}
HELPERS = {"Agent", "Task"}


def allowed(path, roots=None):
    """읽어도 되는 기록 파일이면 실제 경로, 아니면 None."""
    if not path or not str(path).endswith(".jsonl"):
        return None
    real = Path(os.path.realpath(str(path)))
    return real if any(Path(os.path.realpath(r)) in real.parents for r in roots or ROOTS) else None


def moment(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def number(value):
    return value if isinstance(value, int) and value > 0 else 0


# ---- 기록 한 줄에서 숫자만 꺼내기 ----
# ("use", 시각, 응답 번호, 새로 읽음, 다시 읽음, 작성, [작업 번호]) | ("result", 시각, [(작업 번호, 성공)])
# ("ask", 시각) 새 요청 | ("other", 시각) 그 밖에 문맥에 더해진 것
def claude_line(raw, is_request):
    if not any(w in raw for w in (b'"assistant"', b'"user"', b'"attachment"')):
        return None
    d = json.loads(raw)
    kind, ts, message = d.get("type"), moment(d.get("timestamp")), d.get("message") or {}
    if kind == "attachment":
        return "other", ts
    content = message.get("content")
    parts = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    if kind == "assistant":
        u = message.get("usage") or {}
        new = number(u.get("input_tokens")) + number(u.get("cache_creation_input_tokens"))
        cached, out = number(u.get("cache_read_input_tokens")), number(u.get("output_tokens"))
        if not message.get("id") or not new + cached + out:       # 오류 안내처럼 AI가 답하지 않은 줄
            return None
        return "use", ts, message["id"], new, cached, out, [b.get("id") for b in parts if b.get("type") == "tool_use"]
    if kind != "user":
        return None
    results = [(b.get("tool_use_id"), not b.get("is_error")) for b in parts if b.get("type") == "tool_result"]
    if results:
        return ("result", ts, results) if len(results) == len(parts) else ("other", ts)
    text = content if isinstance(content, str) else " ".join(str(b.get("text", "")) for b in parts)
    return ("ask" if not d.get("isMeta") and is_request(text) else "other"), ts


def codex_line(raw, _):
    if not any(w in raw for w in (b'"token_count"', b'_output"', b'"task_started"')):
        return None
    d = json.loads(raw)
    p, ts = d.get("payload") or {}, moment(d.get("timestamp"))
    kind = p.get("type")
    if kind == "task_started":
        return "ask", ts
    if kind in ("function_call_output", "custom_tool_call_output"):
        return "result", ts, [(p.get("call_id"), None)]
    if kind != "token_count" or not p.get("info"):
        return None
    u, total = p["info"].get("last_token_usage") or {}, (p["info"].get("total_token_usage") or {}).get("total_tokens")
    cached = number(u.get("cached_input_tokens"))        # input_tokens에 포함된 값이라 뺀다
    # 같은 응답이 되풀이 기록되면 누적 합계가 그대로다. 누적 합계를 응답 번호로 쓰면 한 번만 세게 된다.
    return "use", ts, total, max(0, number(u.get("input_tokens")) - cached), cached, number(u.get("output_tokens")), []


READERS = {"claude": claude_line, "codex": codex_line}


class Tail:
    """기록 파일 하나. since는 이번 요청의 시각이며, 모르면 처음 읽을 때 파일에서 마지막 요청을 찾는다."""

    def __init__(self, path, agent, since=None, hub=None, offset=None):
        self.path, self.agent, self.since, self.hub, self.offset = path, agent, since, hub, offset
        self.opened = False
        self.uses = OrderedDict()      # 응답 번호 -> [시각, 새로 읽음, 다시 읽음, 작성]
        self.step = None               # 마지막 응답: [번호, 문맥 크기, 작업 번호들, 결과가 온 작업들, 짝이 확실한지]

    def read(self, is_request):
        """새로 늘어난 줄의 숫자. 쓰다 만 마지막 줄은 남겨 두었다가 다음에 읽는다."""
        found = []
        try:
            size = os.path.getsize(self.path)
            if self.offset is None:
                self.offset = max(0, size - BACK) if self.since else 0
            elif size < self.offset:
                self.offset = 0
            self.opened = True
            if size == self.offset:
                return found
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                rest = b""
                while True:
                    chunk = f.read(CHUNK)
                    if not chunk:
                        break
                    lines = (rest + chunk).split(b"\n")
                    rest = lines.pop()
                    for raw in lines:
                        self.offset += len(raw) + 1
                        try:
                            got = READERS[self.agent](raw, is_request)
                        except (ValueError, AttributeError, TypeError, KeyError):      # 중간부터 읽은 줄이나 모르는 형식
                            continue
                        if got:
                            found.append(got)
        except OSError:
            pass
        return found

    def take(self, found):
        """읽은 숫자를 더하고 (끝난 작업들, 작업별로 늘어난 문맥)을 돌려준다."""
        ended, grown = [], {}
        if self.since is None and self.opened:
            self.since = next((r[1] for r in reversed(found) if r[0] == "ask"), 0.0)
        for r in found:
            if r[1] < (self.since or 0):
                continue
            if r[0] == "use":
                _, ts, key, new, cached, out, tools = r
                size, last = new + cached, self.step
                if not last or last[0] != key:
                    if last and last[4] and len(last[2]) == 1 and last[3] == set(last[2]) and size > last[1]:
                        grown[last[2][0]] = size - last[1]
                    last = self.step = [key, size, [], set(), True]
                last[1] = size
                last[2] += tools
                self.uses[key] = [self.uses[key][0] if key in self.uses else ts, new, cached, out]
            elif r[0] == "result":
                ended += [(call, ok, r[1]) for call, ok in r[2]]
                if self.step:
                    self.step[3].update(call for call, _ in r[2])
            elif self.step:
                self.step[4] = False
        return ended, grown


# ---- 작업 칸 ----
def title(tool, args):
    """작업 칸의 이름: (문장 이름, 값). 문장 이름이 없으면 값을 그대로 보여 준다."""
    def short(*names):
        return " ".join(str(next((args[n] for n in names if args.get(n)), "")).split())[:80]
    if tool == "Read":
        return "cell.read", {"file": os.path.basename(str(args.get("file_path") or args.get("path") or ""))[:80]}
    key = {"Grep": "cell.find", "Glob": "cell.find", "WebSearch": "cell.search", "WebFetch": "cell.fetch"}.get(tool)
    if key:
        return key, {"text": short("pattern", "query", "url")}
    return None, (short("description", "command") if tool == "Bash" else "") or tool


def outcome(tool, answer):
    """작업 결과를 숫자로만 짧게 적는다: (문장 이름, 값)."""
    if isinstance(answer, dict):
        file = answer.get("file")
        if tool == "Read" and isinstance(file, dict) and number(file.get("numLines")):
            return "note.lines", {"n": file["numLines"]}
        if tool == "Grep" and number(answer.get("numMatches")):
            return "note.places", {"n": answer["numMatches"]}
        if tool in ("Grep", "Glob") and isinstance(answer.get("numFiles"), int):
            return "note.files", {"n": answer["numFiles"]}
    return DONE.get(tool, "note.done"), {}


class Flow:
    """세션 하나에서 가장 최근 요청 이후의 흐름."""

    def __init__(self, sid, agent):
        self.id, self.agent, self.project = sid, agent, ""
        self.path, self.last, self.until = None, time.time(), 0.0
        self.begin(None, "")

    def begin(self, since, ask):
        old = getattr(self, "tail", None)
        self.run, self.ask, self.busy = since or time.time(), ask, False
        self.asked = since is not None       # 요청이 시작된 시각을 아는지. 작업 중간에 앱을 켜면 모른다
        self.cells, self.helpers, self.early = OrderedDict(), OrderedDict(), {}
        self.tail = Tail(self.path, self.agent, since, None, old and old.offset) if self.path else None

    def tails(self):
        return [t for t in [self.tail] + [h["tail"] for h in self.helpers.values()] if t]

    def helper(self, key, path=None):
        h = self.helpers.get(key)
        if not h:
            h = self.helpers[key] = {"id": key, "name": "", "busy": False, "tail": None, "last": time.time()}
        if not h["tail"] and path:
            h["tail"] = Tail(path, self.agent, self.run if self.asked else 0.0, key)
        return h

    def add(self, key, tool, args, file=None, new=False, hub=None):
        cell = {"id": key + (":" + file if file else ""), "tool": key, "file": file, "hub": hub, "state": "run", "plus": 0,
                "kind": tool, "ts": time.time()}
        name, values = ("cell.write" if new else "cell.edit", {"file": os.path.basename(file)}) if file else title(tool, args)
        if name:
            put(cell, "name", name, **values)
        else:
            cell["name"] = values
        put(cell, "note", ("note.writing" if new else "note.editing") if file else RUNNING.get(tool, "note.running"))
        self.cells[cell["id"]] = cell
        while len(self.cells) > MAX_CELLS:
            self.cells.popitem(last=False)

    def end(self, key, ok, note=None):
        """ok가 None이면 끝난 것만 알고 결과는 모른다."""
        found = [c for c in self.cells.values() if c["tool"] == key]
        for c in found:
            if c["state"] == "run" or note:
                c["state"] = "end" if ok is None else "ok" if ok else "bad"
                name, values = ("note.ended", {}) if ok is None else ("note.failed", {}) if not ok else ("note.saved", {}) if c["file"] \
                    else note or outcome(c["kind"], None)
                put(c, "note", name, **values)
        return bool(found)

    def close(self, hub, every=False):
        for c in self.cells.values():
            if c["state"] == "run" and (every or c["hub"] == hub):
                put(c, "note", "note.ended")["state"] = "end"

    def alive(self, now):
        return self.busy or now < self.until or any(h["busy"] for h in self.helpers.values())

    def view(self):
        rows = sorted((u + [t.hub] for t in self.tails() for u in t.uses.values()), key=lambda u: u[0])
        def total(hub=False):
            mine = [u for u in rows if hub is False or u[4] == hub]
            return [sum(u[i] for u in mine) for i in (1, 3, 2)]      # 새로 읽음, 작성, 다시 읽음
        known = bool(self.tail and self.tail.opened and (rows or self.busy))
        return {"session": self.id, "agent": self.agent, "project": self.project, "run": self.run, "ts": self.last, "ask": self.ask,
                "busy": self.busy, "cells": list(self.cells.values()), "count": len(rows),
                "total": total() if known else None, "main": total(None) if known else None,
                "helpers": [{"id": h["id"], "name": h["name"], "busy": h["busy"],
                             "total": total(h["id"]) if h["tail"] and h["tail"].opened else None} for h in self.helpers.values()],
                "bars": [[u[1], u[3], int(u[4] is not None)] for u in rows[-MAX_BARS:]]}


class Flows:
    def __init__(self, glimpse, is_request, roots=None):
        self.glimpse, self.is_request, self.roots = glimpse, is_request, roots
        self.flows, self.bell = OrderedDict(), threading.Event()

    def views(self):
        return [f.view() for f in self.flows.values() if f.project]

    def tell(self, flow):
        if flow.project:
            self.glimpse.publish("flow", flow.view())

    # ---- 훅: 기억만 바꾸고 바로 돌아간다. 파일은 따로 도는 스레드가 읽는다 ----
    def hook(self, kind, event, agent, project, request, files):
        """files: 코드 작성이면 [(파일, 새 파일인지)], 아니면 None."""
        sid, now = str(event.get("session_id", "")), time.time()
        flow = self.flows.pop(sid, None) or Flow(sid, agent)
        self.flows[sid] = flow                # 최근 것을 뒤에 둔다
        while len(self.flows) > MAX_FLOWS:
            self.flows.popitem(last=False)
        flow.project, flow.last = project, now
        path = allowed(event.get("transcript_path"), self.roots) if agent in READERS else None
        if path and path != flow.path:
            flow.path = path
            flow.tail = Tail(path, agent, None if flow.tail is None else flow.run)
        key, call, tool = event.get("agent_id"), str(event.get("tool_use_id") or ""), event.get("tool_name", "")
        key = key if isinstance(key, str) and re.fullmatch(r"[\w-]{1,80}", key) else None
        if kind == "UserPromptSubmit":
            if request:                       # 도우미가 끝났다는 자동 알림은 새 요청이 아니다
                flow.begin(now, request[:80])
            flow.busy = True
        elif kind in ("SubagentStart", "SubagentStop") and key:
            h = self._helper(flow, key, event)
            h["busy"] = kind == "SubagentStart"
            if not h["busy"]:
                flow.close(key)
                flow.until = now + LINGER
        elif kind == "PreToolUse":
            if key:
                self._helper(flow, key, event)["busy"] = True
            else:
                flow.busy = True
            if tool not in HELPERS and call:
                for file, new in files if files else [(None, False)]:
                    flow.add(call, tool, event.get("tool_input") or {}, file, new, key)
                if call in flow.early:        # 기다리지 않는 훅은 순서가 바뀌어 올 수 있다
                    flow.end(call, *flow.early.pop(call))
        elif kind in ("PostToolUse", "PostToolUseFailure"):
            result = kind == "PostToolUse", outcome(tool, event.get("tool_response"))
            if tool not in HELPERS and call and not flow.end(call, *result):
                flow.early[call] = result
        elif kind in ("Stop", "SessionEnd"):
            flow.busy, flow.until = False, now + LINGER
            flow.close(None, kind == "SessionEnd")
            if kind == "SessionEnd":
                for h in flow.helpers.values():
                    h["busy"] = False
        self.tell(flow)
        self.bell.set()

    def _helper(self, flow, key, event):
        path = event.get("agent_transcript_path") or (flow.path and "%s/subagents/agent-%s.jsonl" % (str(flow.path)[:-6], key))
        h = flow.helper(key, allowed(path, self.roots) if flow.agent in READERS else None)
        h["last"] = time.time()
        return h

    # ---- 기록 읽기 ----
    def step(self):
        """진행 중인 세션의 기록을 한 번 이어 읽는다. 더 읽을 세션이 없으면 False."""
        now, lock = time.time(), self.glimpse.lock
        with lock:
            live = [f for f in self.flows.values() if f.alive(now)]
            work = [(f, t) for f in live for t in f.tails()]
        changed = set()
        for flow, tail in work:
            was = tail.opened
            found, name = tail.read(self.is_request), None
            if tail.hub and not flow.helpers.get(tail.hub, {}).get("name"):
                name = self._name(tail.path)
            with lock:
                if tail not in flow.tails():      # 읽는 사이에 새 요청이 시작되었다
                    continue
                if name:
                    flow.helpers[tail.hub]["name"] = name
                if found:
                    flow.last = max(flow.last, now)
                    if tail.hub:
                        flow.helpers[tail.hub]["last"] = now
                ended, grown = tail.take(found)
                for call, ok, ts in ended:
                    if not flow.end(call, ok) and flow.agent == "codex":
                        # Codex는 여러 명령을 한 번호로 묶어 실행하기도 한다. 결과가 왔으면 그 전에 시작한 명령은 끝났다.
                        for c in flow.cells.values():
                            if c["state"] == "run" and not c["file"] and c["ts"] < ts:
                                put(c, "note", "note.ended")["state"] = "end"
                for call, size in grown.items():
                    for c in [c for c in flow.cells.values() if c["tool"] == call][:1]:
                        c["plus"] = size
                if found or name or was != tail.opened:
                    changed.add(flow.id)
        with lock:
            for flow in live:
                stale = [h for h in flow.helpers.values() if h["busy"] and h["last"] < now - QUIET / 4]
                for h in stale:
                    h["busy"] = False
                if flow.busy and flow.last < now - QUIET:
                    flow.busy = False
                    flow.close(None, True)
                    stale.append(flow)
                if stale or flow.id in changed or 0 < flow.until <= now:
                    self.tell(flow)
                if flow.until <= now:
                    flow.until = 0.0
            return any(f.alive(now) for f in self.flows.values())

    @staticmethod
    def _name(path):
        """도우미에게 맡긴 일의 짧은 제목."""
        try:
            return " ".join(str(json.loads(path.with_suffix(".meta.json").read_text("utf-8")).get("description") or "").split())[:40]
        except (OSError, ValueError, AttributeError):
            return None

    def run(self):
        while True:
            self.bell.wait()
            self.bell.clear()
            try:
                more = self.step()
            except Exception as e:  # 한 번 실패해도 계속 읽는다
                print("흐름 읽기 오류:", type(e).__name__, e, file=sys.stderr, flush=True)
                more = True
            if more:
                self.bell.set()
            time.sleep(PAUSE)
