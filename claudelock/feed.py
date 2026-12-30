"""A conversation as the phone shows it, read from Claude Code's transcript.

A transcript only ever grows, one JSON object per line, so a place in it is a byte offset: the phone asks for
the last page, for the page before an offset, or for what came after one. Nothing is kept in memory here, and a
page is read from the end of the file: they reach tens of megabytes."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

PAGE = 60
TEXT = 24_000                                          # one message
RESULT = 2_500                                         # what a tool answered; the rest on request
FULL = 300_000                                         # one item in full
CHUNK = 512 * 1024
MOST = 16 * 1024 * 1024                                # read for one page at most

# a message of ours comes back as the feedback of a hook (remote_hook.words)
_OURS = re.compile(r"The user sent (?:this message|these \d+ messages) from the Claude Lock app on [^:\n]+:\n\n(.*?)"
                   r"\s*(?:</system-reminder>\s*)?$", re.S)
# files that came with a message (remote._with): people see their names, Claude the paths
ATTACHED = "Attached from the phone, saved on this computer:"
_FILES = re.compile(re.escape(ATTACHED) + r"((?:\n- [^\n]+)+)")
_TAGS = re.compile(r"<(system-reminder|ide_selection|ide_opened_file|local-command-caveat)>.*?</\1>\s*", re.S)


def _cut(text: str, most: int) -> tuple[str, bool]:
    return (text, False) if len(text) <= most else (text[:most].rstrip(), True)


def _time(d: dict) -> float:
    try:
        return datetime.fromisoformat(str(d.get("timestamp")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


# ---------- what a tool is about to do, in words ----------
def _name(path) -> str:
    return re.split(r"[\\/]", str(path or "").rstrip("\\/"))[-1] or str(path or "")


def describe(tool: str, data: dict, most: int = 6_000) -> dict:
    """{"title", "detail", "body", "edits": [{"old", "new"}], "cut"} for a tool call: the phone draws only this."""
    g = lambda k: str(data.get(k) or "")               # noqa: E731
    title, detail, body, edits = tool, "", "", []
    if tool in ("Bash", "PowerShell"):
        title, body = g("description") or "Run a command", g("command")
        detail = "in the background" if data.get("run_in_background") else ""
    elif tool in ("Edit", "MultiEdit"):
        title, detail = f"Edit {_name(g('file_path'))}", g("file_path")
        edits = [{"old": str(e.get("old_string") or ""), "new": str(e.get("new_string") or "")}
                 for e in (data.get("edits") or [data]) if isinstance(e, dict)]
    elif tool == "Write":
        title, detail, body = f"Write {_name(g('file_path'))}", g("file_path"), g("content")
    elif tool == "NotebookEdit":
        title, detail, body = f"Edit {_name(g('notebook_path'))}", g("notebook_path"), g("new_source")
    elif tool == "Read":
        title, detail = f"Read {_name(g('file_path'))}", g("file_path")
    elif tool in ("Grep", "Glob"):
        title, detail = f"Search {g('pattern')}", g("path")
    elif tool == "WebFetch":
        title, detail, body = "Open a web page", g("url"), g("prompt")
    elif tool == "WebSearch":
        title = f"Search the web: {g('query')}"
    elif tool in ("Agent", "Task"):
        title, detail, body = f"Agent: {g('description')}", g("subagent_type"), g("prompt")
    elif tool == "Skill":
        title, detail = f"Skill {g('skill')}", g("args")
    elif tool == "TodoWrite":
        title = "Update the to-do list"
        mark = {"completed": "✓", "in_progress": "▸"}
        body = "\n".join(f"{mark.get(t.get('status'), '○')} {t.get('content', '')}" for t in data.get("todos") or []
                         if isinstance(t, dict))
    elif tool == "ExitPlanMode":
        title, body = "Plan ready", g("plan")
    elif tool == "AskUserQuestion":
        title = "Question"
        body = "\n".join(str(q.get("question") or "") for q in data.get("questions") or [] if isinstance(q, dict))
    else:
        m = re.fullmatch(r"mcp__(.+?)__(.+)", tool)
        if m:
            title, detail = m[2].replace("_", " "), m[1].replace("_", " ")
        body = json.dumps(data, ensure_ascii=False, indent=1) if data else ""
    title, cut = _cut(" ".join(title.split()), 200)
    body, c = _cut(body, most)
    cut |= c
    for e in edits:
        for k in ("old", "new"):
            e[k], c = _cut(e[k], most)
            cut |= c
    if len(edits) > 20:
        edits, cut = edits[:20], True
    return {"title": title, "detail": detail[:1000], "body": body, "edits": edits, "cut": cut}


# ---------- lines to items ----------
def _named(text: str) -> str:
    return _FILES.sub(lambda m: "\n".join("📎 " + _name(ln[2:]) for ln in m[1].strip().split("\n")), text)


def _said(text: str) -> tuple[str, str]:
    """What a person said in a "user" line, and how: ("you" | "phone" | "command" | "", text)."""
    m = _OURS.search(text)
    if m and ("hook" in text[:m.start()] or not text[:m.start()].strip()):
        return "phone", _named(m[1].strip())
    if "<command-name>" in text:
        name = re.search(r"<command-name>(.*?)</command-name>", text, re.S)
        args = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
        return "command", " ".join(x[1].strip() for x in (name, args) if x and x[1].strip())
    text = _TAGS.sub("", text).strip()
    if not text or text.startswith(("<task-notification", "<local-command", "<bash-", "<command-", "Caveat:")):
        return "", ""
    return "you", _named(text)


def _result(b: dict) -> str:
    c = b.get("content")
    if isinstance(c, str):
        return c
    out = []
    for x in c if isinstance(c, list) else ():
        if isinstance(x, dict):
            out.append(str(x.get("text") or "") if x.get("type") == "text" else f"[{x.get('type')}]")
    return "\n".join(out)


def _items(d: dict, at: int, whole: bool = False) -> list[dict]:
    """The items one line of the transcript gives. whole: nothing is shortened."""
    if not isinstance(d, dict) or d.get("isSidechain") or d.get("isMeta"):
        return []
    kind, t = d.get("type"), _time(d)
    text_most, result_most = (FULL, FULL) if whole else (TEXT, RESULT)
    res: list[dict] = []

    def add(k: str, **more) -> None:
        res.append({"at": at, "n": len(res), "k": k, "t": t, **more})

    def said(text: str) -> None:
        how, text = _said(text)
        if "[Request interrupted" in text:
            add("note", text="Stopped")
        elif how:
            text, cut = _cut(text, text_most)
            add("user", via=how, text=text, cut=cut)

    if kind == "system":
        if d.get("subtype") == "compact_boundary":
            add("note", text="The conversation was summarized to make room")
        elif d.get("subtype") == "api_error":
            e = d.get("error")
            add("note", text=str((e.get("formatted") or e.get("message")) if isinstance(e, dict) else e or "Connection error")[:300],
                bad=True)
        return res
    if kind == "attachment":                           # typed while Claude was working
        a = d.get("attachment") or {}
        if a.get("type") == "queued_command" and a.get("commandMode") in (None, "prompt") and isinstance(a.get("prompt"), str):
            said(a["prompt"])
        return res
    if kind not in ("user", "assistant") or d.get("isCompactSummary"):
        return res
    c = (d.get("message") or {}).get("content")
    if isinstance(c, str):
        c = [{"type": "text", "text": c}]
    for b in c if isinstance(c, list) else ():
        if not isinstance(b, dict):
            continue
        what = b.get("type")
        if what == "text" and kind == "user":
            said(str(b.get("text") or ""))
        elif what == "text" and str(b.get("text") or "").strip():
            text, cut = _cut(str(b["text"]).strip(), text_most)
            add("claude", text=text, cut=cut, **({"bad": True} if d.get("isApiErrorMessage") else {}))
        elif what == "image" and kind == "user":
            add("user", via="you", text="[picture]", cut=False)
        elif what == "tool_use":
            data = b.get("input") if isinstance(b.get("input"), dict) else {}
            add("tool", id=str(b.get("id")), tool=str(b.get("name")),
                **describe(str(b.get("name")), data, FULL if whole else 3_000))
        elif what == "tool_result":
            text, cut = _cut(_TAGS.sub("", _result(b)).strip(), result_most)
            add("result", id=str(b.get("tool_use_id")), text=text, cut=cut, bad=bool(b.get("is_error")))
    return res


def _parse(blob: bytes, at: int) -> list[dict]:
    """Items of whole lines; `at` is where the blob starts in the file."""
    res = []
    for ln in blob.split(b"\n"):
        if ln.strip():
            try:
                res += _items(json.loads(ln), at)
            except (ValueError, AttributeError, TypeError):    # one odd line must not hide the conversation
                pass
        at += len(ln) + 1
    return res


# ---------- pages ----------
def size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def page(path: Path, before: int | None = None, n: int = PAGE) -> dict:
    """The last n items (before an offset): {"items", "first": the offset they start at, "next": where to go on
    reading, "more": there is something older}."""
    with path.open("rb") as f:
        end = f.seek(0, 2)
        if before is not None:
            end = min(end, max(0, before))
        start, blob, got, head, chunk = end, b"", [], 0, CHUNK
        while start > 0 and len(blob) < MOST:
            step, chunk = min(chunk, start), chunk * 2
            start -= step
            f.seek(start)
            blob = f.read(step) + blob
            head = 0 if start == 0 else blob.find(b"\n") + 1
            if start and not head:
                continue                               # one very long line: further back
            tail = blob.rfind(b"\n") + 1               # the last line may be half written
            got = _parse(blob[head:tail], start + head)
            if len(got) >= n:
                break
    nxt = start + blob.rfind(b"\n") + 1 if blob else end
    first = start + head if blob else 0
    if len(got) > n:
        first = got[-n]["at"]                          # never half a line: its other items come along
        got = [x for x in got if x["at"] >= first]
    return {"items": got, "first": first, "next": nxt, "more": first > 0}


def since(path: Path, at: int) -> dict:
    """What was added after an offset. A file that became shorter is another one: {"reset": True}."""
    with path.open("rb") as f:
        end = f.seek(0, 2)
        if at > end:
            return {"items": [], "next": 0, "reset": True}
        f.seek(at)
        blob = f.read(MOST)
    tail = blob.rfind(b"\n") + 1
    return {"items": _parse(blob[:tail], at), "next": at + tail}


def item(path: Path, at: int, n: int) -> dict | None:
    """One item again, in full."""
    with path.open("rb") as f:
        if at > 0:
            f.seek(at - 1)
            if f.read(1) != b"\n":                     # not the start of a line
                return None
        ln = f.readline(64 * 1024 * 1024)
    try:
        return next((x for x in _items(json.loads(ln), at, whole=True) if x["n"] == n), None)
    except ValueError:
        return None


def last_words(path: Path) -> str:
    """The end of what Claude said last, for a notification."""
    try:
        return next((x["text"] for x in reversed(page(path, n=30)["items"]) if x["k"] == "claude"), "")
    except OSError:
        return ""
