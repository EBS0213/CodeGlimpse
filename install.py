#!/usr/bin/env python3
"""앱을 만들어 ~/Applications에 설치하고 Claude Code, Codex, Gemini CLI에 훅을 등록한다. 제거: python3 install.py --remove"""
import argparse
import json
import plistlib
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
APP = HOME / "Applications/CodeGlimpse.app"
DATA = HOME / "Library/Application Support/CodeGlimpse"
MARK = "CodeGlimpse/hook.sh"
COMMAND = '/bin/sh "$HOME/Library/Application Support/CodeGlimpse/hook.sh"'
CLAUDE_EDIT = "Write|Edit|MultiEdit|NotebookEdit"
CLAUDE_WORK = "Read|Bash|Grep|Glob|WebSearch|WebFetch"
GEMINI_EDIT = "write_file|replace"
# 도구별 (설정 파일, [(이벤트, 대상 도구, 전달이 끝날 때까지 기다릴지)])
# 코드 작성 전후는 순서가 바뀌면 안 되므로 기다린다(최대 2초, 보통 수십 ms).
AGENTS = {
    "claude": (HOME / ".claude/settings.json", [
        ("PreToolUse", CLAUDE_EDIT, True), ("PostToolUse", CLAUDE_EDIT, True), ("PostToolUseFailure", CLAUDE_EDIT, True),
        ("PreToolUse", CLAUDE_WORK + "|Task|Agent", False), ("PostToolUse", CLAUDE_WORK, False), ("PostToolUseFailure", CLAUDE_WORK, False),
        ("SubagentStart", None, False), ("SubagentStop", None, False), ("UserPromptSubmit", None, False), ("Stop", None, False), ("SessionEnd", None, False)]),
    "codex": (HOME / ".codex/hooks.json", [
        ("PreToolUse", "apply_patch", True), ("PostToolUse", "apply_patch", True), ("PreToolUse", "Bash", False),
        ("UserPromptSubmit", None, False), ("Stop", None, False)]),
    "gemini": (HOME / ".gemini/settings.json", [
        ("BeforeTool", GEMINI_EDIT, True), ("AfterTool", GEMINI_EDIT, True),
        ("BeforeTool", "read_file|run_shell_command|grep_search|glob|google_web_search|web_fetch", True),
        ("BeforeAgent", None, True), ("AfterAgent", None, True)]),
}


def with_hooks(settings, install=True, agent="claude"):
    """다른 훅은 그대로 두고 CodeGlimpse 항목만 새로 넣거나 뺀 설정을 돌려준다."""
    out = json.loads(json.dumps(settings))
    hooks = out.setdefault("hooks", {})
    for event in list(hooks):
        if not isinstance(hooks[event], list):
            continue
        groups = []
        for g in hooks[event]:
            rest = [h for h in g.get("hooks", []) if MARK not in h.get("command", "")]
            if rest or not g.get("hooks"):
                groups.append(dict(g, hooks=rest) if "hooks" in g else g)
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if install:
        for event, matcher, wait in AGENTS[agent][1]:
            hook = {"type": "command", "command": COMMAND if agent == "claude" else COMMAND + " " + agent,
                    "timeout": 5000 if agent == "gemini" else 5}
            if not wait:
                hook["async"] = True
            hooks.setdefault(event, []).append(dict({"matcher": matcher} if matcher else {}, hooks=[hook]))
    if not hooks:
        del out["hooks"]
    return out


def update_settings(install):
    for agent, (path, _) in AGENTS.items():
        if not path.parent.is_dir():
            print("Not installed, skipped:", agent)
            continue
        before = json.loads(path.read_text("utf-8")) if path.exists() else {}
        after = with_hooks(before, install, agent)
        if after == before:
            continue
        if path.exists():
            backup = path.with_name("%s.codeglimpse-%s" % (path.name, time.strftime("%Y%m%d-%H%M%S")))
            shutil.copy2(path, backup)
            print("Settings backed up:", backup)
        # 설정 파일이 링크여도 링크를 유지하도록 내용만 바꾼다.
        path.write_text(json.dumps(after, ensure_ascii=False, indent=2) + "\n", "utf-8")
        print("Hooks added:" if install else "Hooks removed:", path)


def build():
    with tempfile.TemporaryDirectory() as tmp:
        app = Path(tmp) / APP.name
        res = app / "Contents/Resources"
        (app / "Contents/MacOS").mkdir(parents=True)
        res.mkdir()
        subprocess.run(["xcrun", "swiftc", str(HERE / "mac/App.swift"), "-O", "-module-cache-path", tmp + "/cache",
                        "-framework", "Cocoa", "-framework", "WebKit", "-o", str(app / "Contents/MacOS/CodeGlimpse")], check=True)
        for name in ("server.py", "structure.py", "agents.py", "flow.py", "words.py", "mac/AppIcon.icns"):
            shutil.copy2(HERE / name, res)
        shutil.copytree(HERE / "ui", res / "ui")
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps({
            "CFBundleName": "CodeGlimpse", "CFBundleDisplayName": "CodeGlimpse", "CFBundleExecutable": "CodeGlimpse",
            "CFBundleIdentifier": "io.github.ebs0213.codeglimpse", "CFBundlePackageType": "APPL", "CFBundleIconFile": "AppIcon",
            "CFBundleShortVersionString": "1.11", "CFBundleVersion": "15", "LSMinimumSystemVersion": "13.0",
            "NSHighResolutionCapable": True, "CFBundleDevelopmentRegion": "en",
            # macOS가 직접 보여 주는 메뉴의 언어
            "CFBundleLocalizations": sorted({"zh": "zh-Hans"}.get(p.stem, p.stem) for p in (HERE / "ui/lang").glob("*.json")),
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True}}))
        subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True)
        APP.parent.mkdir(exist_ok=True)
        if APP.exists():
            shutil.rmtree(APP)
        shutil.copytree(app, APP, symlinks=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--remove", action="store_true")
    if ap.parse_args().remove:
        update_settings(False)
        shutil.rmtree(APP, ignore_errors=True)
        print("Removed. Your history is still in %s." % DATA)
        return
    build()
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.copy2(HERE / "hook.sh", DATA / "hook.sh")
    update_settings(True)
    print("Installed:", APP)


if __name__ == "__main__":
    main()
