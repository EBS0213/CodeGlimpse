"""프로젝트 파일을 영역(뱃지)으로 묶고 영역 사이의 연결을 찾는다. AI를 호출하지 않는다."""
import posixpath
import re

from words import korean

MAX_AREAS = 9
LABELS = {      # 폴더 이름 -> 번역 파일의 문장 이름
    "components": "area.components", "ui": "area.screen", "views": "area.screen", "pages": "area.pages", "app": "area.app",
    "styles": "area.design", "css": "area.design", "public": "area.public", "assets": "area.assets",
    "lib": "area.shared", "utils": "area.shared", "api": "area.api", "server": "area.server",
    "scripts": "area.scripts", "tests": "area.tests", "test": "area.tests", "docs": "area.docs",
    "desktop": "area.mac", "mac": "area.mac", "widget": "area.widget", "workers": "area.workers", "sources": "area.sources",
}
JS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte")
JS_REF = re.compile(r"""(?:\bfrom|\bimport|\brequire\(|\bimport\()\s*["']([^"'\n]+)["']""")
PY_REF = re.compile(r"^\s*(?:from\s+([.\w]+)\s+import\s+([\w, ]+)|import\s+([\w., ]+))", re.M)
WEB_REF = re.compile(r"""(?:src|href)=["']([^"'#?\n]+)|@import\s+(?:url\()?["']([^"'\n]+)""")
SWIFT_TYPE = re.compile(r"\b(?:class|struct|enum|protocol|actor)\s+([A-Z]\w+)")
WORD = re.compile(r"\b[A-Z]\w+")


def references(path, text):
    """파일 하나가 언급하는 이름. ("path"|"module"|"type"|"declare", 값) 집합."""
    ext = posixpath.splitext(path)[1].lower()
    if ext in JS:
        return {("path", m) for m in JS_REF.findall(text)}
    if ext == ".py":
        out = set()
        for source, names, plain in PY_REF.findall(text):
            if source:
                out.add(("module", source))
                out.update(("module", source.rstrip(".") + "." + n.split(" as ")[0].strip()
                            if source.strip(".") else source + n.split(" as ")[0].strip())
                           for n in names.split(",") if n.strip())
            else:
                out.update(("module", n.split(" as ")[0].strip()) for n in plain.split(",") if n.strip())
        return out
    if ext in (".html", ".css"):
        return {("path", a or b) for a, b in WEB_REF.findall(text)}
    if ext == ".swift":
        declared = set(SWIFT_TYPE.findall(text))
        return {("declare", n) for n in declared} | {("type", n) for n in set(WORD.findall(text)) - declared}
    return set()


def _resolve(path, kind, value, stems, types):
    here = posixpath.dirname(path)
    if kind == "type":
        return types.get(value)
    if kind == "module":
        dots = len(value) - len(value.lstrip("."))
        name = value.lstrip(".").replace(".", "/")
        base = here
        for _ in range(max(0, dots - 1)):
            base = posixpath.dirname(base)
        tries = [posixpath.join(base, name)] + ([] if dots else [name])
    elif "://" in value or value.startswith(("data:", "mailto:")):
        return None
    elif value.startswith("@/"):
        tries = [value[2:], "src/" + value[2:]]
        top = path.split("/")[0]
        tries += [top + "/" + t for t in tries]
    elif value.startswith("/"):
        tries = [value[1:], posixpath.join(here, value[1:])]
    else:
        tries = [posixpath.join(here, value)]
    for t in tries:
        t = posixpath.normpath(t)
        for c in (t, posixpath.splitext(t)[0], t + "/index", t + "/__init__"):
            if c in stems:
                return stems[c]
    return None


def _children(folder, files):
    """폴더 바로 아래의 (하위 폴더별 파일, 낱개 파일)."""
    cut = len(folder) + 1 if folder else 0
    dirs, loose = {}, []
    for f in files:
        head, sep, _ = f[cut:].partition("/")
        if sep:
            dirs.setdefault(posixpath.join(folder, head), []).append(f)
        else:
            loose.append(f)
    return dirs, loose


def group(files):
    """파일 목록을 최대 MAX_AREAS개의 {영역 id: 파일 목록}으로 나눈다."""
    def split(folder, members, room):
        dirs, loose = _children(folder, members)
        while len(dirs) == 1 and not loose:
            folder = next(iter(dirs))
            dirs, loose = _children(folder, dirs[folder])
        out = {"d:" + d: v for d, v in dirs.items()}
        # 낱개 파일은 폴더가 거의 없을 때만 하나씩 보여 주고, 아니면 한 영역으로 묶는다.
        if len(loose) <= (2 if len(dirs) > 1 else room - len(dirs)):
            out.update(("f:" + f, [f]) for f in loose)
        elif loose:
            out["r:" + folder] = loose
        if len(out) > room:
            rest = out.pop("r:" + folder, [])
            for a in sorted(out, key=lambda a: (len(out[a]), a))[:len(out) - room + 1]:
                rest = rest + out.pop(a)
            out["r:" + folder] = sorted(rest)
        return out

    if not files:
        return {}
    areas = split("", sorted(files), MAX_AREAS)
    while len(areas) < MAX_AREAS - 1:
        big = max((a for a in areas if a.startswith("d:")), key=lambda a: len(areas[a]), default=None)
        if big is None or len(areas[big]) < 4 or (len(areas) >= 6 and len(areas[big]) * 5 < len(files) * 2):
            break
        parts = split(big[2:], areas[big], MAX_AREAS - len(areas) + 1)
        if len(parts) < 2:
            break
        del areas[big]
        areas.update(parts)
    return areas


def label(area):
    """자동으로 정한 이름. label은 한국어, auto는 화면이 언어에 맞게 쓸 {문장 이름 또는 폴더 이름, 나머지 묶음인지}."""
    kind, path = area.split(":", 1)
    name = posixpath.basename(path)
    key = LABELS.get(name.lower()) if kind != "f" else None
    if kind == "r" and not name:
        key = "area.base"
    text, rest = korean(key, {}) if key else name, kind == "r" and bool(name)
    return {"label": korean("area.other", {"area": text}) if rest else text, "auto": {"key": key, "name": name, "rest": rest}}


def build(refs, labels=None, moves=None):
    """refs: {상대 경로: references() 결과}. 화면에 그릴 구조망을 만든다."""
    labels, moves = labels or {}, moves or {}
    areas = group(list(refs))
    owner = {f: a for a, fs in areas.items() for f in fs}
    for f, a in moves.items():
        if f in owner and a in areas and owner[f] != a:
            areas[owner[f]].remove(f)
            areas[a].append(f)
            owner[f] = a
    stems, types = {}, {}
    for f in sorted(refs):
        stems[f] = f
        stems.setdefault(posixpath.splitext(f)[0], f)
        for kind, value in refs[f]:
            if kind == "declare":
                types.setdefault(value, f)
    edges = set()
    for f, found in refs.items():
        for kind, value in found:
            if kind == "declare":
                continue
            target = _resolve(f, kind, value, stems, types)
            if target and owner[target] != owner[f]:
                edges.add(tuple(sorted((owner[f], owner[target]))))
    nodes = [dict({"label": labels[a]} if labels.get(a) else label(a), id=a, files=sorted(fs)) for a, fs in sorted(areas.items()) if fs]
    return {"nodes": nodes, "edges": sorted(edges)}
