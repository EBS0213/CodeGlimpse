#!/bin/sh
# AI 도구의 훅. 첫 인수는 도구 이름(claude, codex, gemini)이다.
# 뷰어가 꺼져 있거나 응답하지 않아도 AI 작업에 영향을 주지 않는다.
d="${CODEGLIMPSE_DATA:-$HOME/Library/Application Support/CodeGlimpse}"
[ -r "$d/port" ] && [ -r "$d/header" ] || exit 0
curl -s -m 2 --connect-timeout 1 --noproxy '*' -H "@$d/header" -H 'Content-Type: application/json' -H "X-Glimpse-Agent: ${1:-claude}" \
  --data-binary @- "http://127.0.0.1:$(cat "$d/port")/hook" >/dev/null 2>&1
exit 0
