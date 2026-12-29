"""Tokens per project and day, from Claude Code's own transcripts on this computer. Nothing leaves it.

Reading every transcript takes seconds, so what was counted is kept in usage.json with the place where
reading stopped; after that only what was appended is read."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import files, sessions
from .config import STATE_DIR

CACHE = STATE_DIR / "usage.json"
VERSION = 1
KEEP_DAYS = 31
_lock = threading.Lock()
_last: dict = {"at": 0.0, "root": None, "files": {}}


def _read(path: Path, old: dict | None) -> dict:
    """{"at": bytes read, "cwd", "last": [message id, day, used, cached], "days": {day: [used, cached]}}.
    used: input, cache writes and output. cached: cache reads, which are about ten times cheaper."""
    size = path.stat().st_size
    r = old if old and old["at"] <= size else {"at": 0, "cwd": "", "last": None, "days": {}}
    if r["at"] == size:
        return r
    r = {**r, "days": {k: list(v) for k, v in r["days"].items()}}
    with path.open("rb") as f:
        f.seek(r["at"])
        for ln in f:
            if not ln.endswith(b"\n"):              # still being written: next time
                break
            r["at"] += len(ln)
            if b'"usage"' not in ln or b'"assistant"' not in ln:
                continue
            try:
                d = json.loads(ln)
                m = d["message"]
                u, mid = m["usage"], m["id"]
                day = datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
                used = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("output_tokens", 0)
                cached = u.get("cache_read_input_tokens", 0)
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            if d.get("type") != "assistant":
                continue
            r["cwd"] = r["cwd"] or d.get("cwd") or ""
            last = r["last"]
            if last and last[0] == mid:             # one answer is written as several lines: the last one counts
                b = r["days"][last[1]]
                b[0] -= last[2]
                b[1] -= last[3]
            b = r["days"].setdefault(day, [0, 0])
            b[0] += used
            b[1] += cached
            r["last"] = [mid, day, used, cached]
    return r


def _scan(root: Path, now: float) -> dict[str, dict]:
    try:
        c = json.loads(files.read_text(CACHE))
        known = c["files"] if c.get("v") == VERSION and c.get("root") == str(root) else {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        known = {}
    res, changed = {}, False
    for folder, _dirs, names in os.walk(root):       # sub-agents have their own files, deeper down
        for name in names:
            p = Path(folder, name)
            try:
                if p.suffix != ".jsonl" or now - p.stat().st_mtime > KEEP_DAYS * 86400:
                    continue
                k = str(p.relative_to(root))
                res[k] = _read(p, known.get(k))
            except OSError:
                continue
            changed = changed or res[k] is not known.get(k)
    if changed or len(res) != len(known):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(f".{os.getpid()}.tmp")
        files.write_text(tmp, json.dumps({"v": VERSION, "root": str(root), "files": res}))
        files.replace(tmp, CACHE)
    return res


def report(days: int = 7, root: Path | None = None, now: float | None = None) -> dict:
    """{"days": [date…], "daily": [used…], "used", "cached", "projects": [{"name", "path", "used", "cached", "daily"}]},
    oldest day first, the biggest project first."""
    root, real = root or sessions.PROJECTS_DIR, now is None
    now = now or time.time()
    with _lock:
        if not real or now - _last["at"] > 30 or _last["root"] != root:
            _last.update(files=_scan(root, now), at=now, root=root)
        found = _last["files"]
    today = datetime.fromtimestamp(now).date()
    dates = [(today - timedelta(days=i)).isoformat() for i in range(max(1, min(days, KEEP_DAYS)) - 1, -1, -1)]
    at = {d: i for i, d in enumerate(dates)}
    ps: dict[str, dict] = {}
    cwds = {k.replace("\\", "/").split("/")[0]: v["cwd"] for k, v in found.items() if v["cwd"]
            and k.replace("\\", "/").count("/") == 1}
    for k, v in found.items():
        folder = k.replace("\\", "/").split("/")[0]            # one folder per project, whatever a session cd'd into
        path = cwds.get(folder) or v["cwd"] or folder
        for d, (used, cached) in v["days"].items():
            if d in at:
                p = ps.setdefault(folder, {"name": path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1] or path, "path": path,
                                           "used": 0, "cached": 0, "daily": [0] * len(dates)})
                p["used"] += used
                p["cached"] += cached
                p["daily"][at[d]] += used
    lst = sorted((p for p in ps.values() if p["used"] or p["cached"]), key=lambda p: -p["used"])
    return {"days": dates, "daily": [sum(p["daily"][i] for p in lst) for i in range(len(dates))],
            "used": sum(p["used"] for p in lst), "cached": sum(p["cached"] for p in lst), "projects": lst}


def short(n: float) -> str:
    return f"{n / 1e9:.1f}B" if n >= 1e9 else f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(round(n))


def day_name(day: str, brief: bool = False) -> str:
    """"Mon", or "Mon 28 Dec". Not strftime: it would follow the system's language."""
    d = datetime.fromisoformat(day)
    wd = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[d.weekday()]
    return wd if brief else f"{wd} {d.day} " + ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov",
                                                "Dec")[d.month - 1]


def summary(u: dict) -> str:
    if "error" in u:
        return f"Could not be counted: {u['error']}"
    n = len(u["days"])
    return (f"Last {n} days · {short(u['used'])} new tokens · {short(u['cached'])} read from the cache" if u["used"] or u["cached"]
            else f"Claude Code was not used in the last {n} days")


def text(u: dict) -> str:
    """Plain lines, for Telegram."""
    return "\n".join([summary(u), *(f"{day_name(d)}: {short(v)}" for d, v in zip(u["days"], u["daily"]) if v),
                      *([""] if u["projects"] else []), *(f"{p['name']}: {short(p['used'])}" for p in u["projects"][:8])])
