"""AI 도구마다 다른 훅 형식을 Claude Code 형식 하나로 맞춘다."""
import hashlib
import json

NAMES = {"claude": "Claude", "codex": "GPT", "gemini": "Gemini"}
GEMINI_EVENTS = {"BeforeTool": "PreToolUse", "AfterTool": "PostToolUse", "BeforeAgent": "UserPromptSubmit", "AfterAgent": "Stop"}
GEMINI_TOOLS = {"write_file": "Write", "replace": "Edit", "read_file": "Read", "run_shell_command": "Bash",
                "grep_search": "Grep", "glob": "Glob", "google_web_search": "WebSearch", "web_fetch": "WebFetch"}


def normalize(agent, event):
    if agent != "gemini":
        return event
    kind = GEMINI_EVENTS.get(event.get("hook_event_name"), event.get("hook_event_name"))
    tool, args = event.get("tool_name", ""), dict(event.get("tool_input") or {})
    # Gemini는 호출 번호를 주지 않으므로 같은 입력을 같은 호출로 본다.
    call = hashlib.sha1(json.dumps([event.get("session_id"), tool, args], sort_keys=True).encode()).hexdigest()
    if args.get("allow_multiple"):
        args["replace_all"] = True
    if kind == "PostToolUse" and (event.get("tool_response") or {}).get("error"):
        kind = "PostToolUseFailure"
    return dict(event, hook_event_name=kind, tool_name=GEMINI_TOOLS.get(tool, tool), tool_input=args, tool_use_id=call)


def parse_patch(patch):
    """Codex apply_patch 문법을 [(동작, 경로, 옮길 경로, 묶음 목록)]으로 읽는다. 묶음은 [(기호, 내용)]이다."""
    files = []
    for line in patch.splitlines():
        for head, action in (("*** Add File: ", "add"), ("*** Update File: ", "update"), ("*** Delete File: ", "delete")):
            if line.startswith(head):
                files.append([action, line[len(head):].strip(), None, [[]]])
                break
        else:
            if not files:
                continue
            if line.startswith("*** Move to: "):
                files[-1][2] = line[len("*** Move to: "):].strip()
            elif line.startswith("***"):
                continue
            elif line.startswith("@@"):
                files[-1][3].append([])
            elif line[:1] in ("+", "-", " ") or not line:
                files[-1][3][-1].append((line[:1] or " ", line[1:]))
    return [(a, p, m, [h for h in hunks if h]) for a, p, m, hunks in files]


def patched(action, hunks, old):
    """패치를 적용한 파일 내용. 원본에서 자리를 찾지 못하면 None."""
    if action == "delete":
        return ""
    if action == "add":
        return "".join(text + "\n" for h in hunks for sign, text in h if sign == "+")
    lines, start = old.splitlines(), 0
    for hunk in hunks:
        before = [t for s, t in hunk if s != "+"]
        after = [t for s, t in hunk if s != "-"]
        for i in list(range(start, len(lines) - len(before) + 1)) + list(range(0, start)):
            if [x.rstrip() for x in lines[i:i + len(before)]] == [x.rstrip() for x in before]:
                break
        else:
            return None
        if not before:
            i = len(lines)
        lines[i:i + len(before)] = after
        start = i + len(after)
    return "".join(x + "\n" for x in lines)
