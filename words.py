"""화면에 보일 문장의 이름과 값. 문장은 화면이 고른 언어로 쓴다(ui/lang).

이름이 없는 글(직접 지은 영역 이름, 요청 문구)과 같은 자리에 담기도록 한국어 문장도 함께 적는다. 화면은 이름이 있으면 이름을 쓴다.
"""
import json
import re
from pathlib import Path

LANG = Path(__file__).resolve().parent / "ui/lang"
CODES = ("en", "zh", "ko", "ja", "es", "pt", "de", "fr", "it", "ru")
KOREAN = json.loads((LANG / "ko.json").read_text("utf-8"))


def korean(key, values):
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m[1], "")), KOREAN[key])


def put(target, field, key, **values):
    """target[field]에 한국어 문장을, target[field + "Say"]에 [이름, 값]을 적는다."""
    target[field], target[field + "Say"] = korean(key, values), [key, values]
    return target
