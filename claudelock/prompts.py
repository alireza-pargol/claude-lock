"""Ready-made prompts of your own, for tasks and messages: one list on the computer, the same on every phone."""
from __future__ import annotations

import json
import os
import re
import secrets
import threading

from . import files, system
from .config import CONFIG_DIR
from .system import OpError

FILE, LOCK = CONFIG_DIR / "prompts.json", CONFIG_DIR / "prompts.lock"
MOST, NAME, TEXT = 60, 40, 20_000
_ID = re.compile(r"[0-9a-f]{8}")
_lock = threading.Lock()


def all_() -> list[dict]:
    """[{"id", "name", "text"}] in your order."""
    try:
        d = json.loads(files.read_text(FILE))
    except (OSError, ValueError):
        return []
    return [{k: str(p[k]) for k in ("id", "name", "text")} for p in d
            if isinstance(p, dict) and all(isinstance(p.get(k), str) for k in ("id", "name", "text"))] if isinstance(d, list) else []


def _change(fn):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with _lock:
        fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            for _ in range(100):
                try:
                    system.lock_fd(fd)
                    break
                except BlockingIOError:
                    threading.Event().wait(0.05)
            else:
                raise OpError("The prompts are busy. Try again")
            if FILE.exists() and not all_():           # written by hand and broken: not replaced without a word
                try:
                    if json.loads(files.read_text(FILE)):
                        raise ValueError
                except ValueError:
                    raise OpError(f"{FILE} cannot be read. Repair it, or delete it")
            l = all_()
            res = fn(l)
            tmp = FILE.with_suffix(".tmp")
            files.write_text(tmp, json.dumps(l, ensure_ascii=False, indent=1))
            files.replace(tmp, FILE)
            system.unlock_fd(fd)
            return res
        finally:
            os.close(fd)


def _at(l: list[dict], pid: str) -> int:
    if not isinstance(pid, str) or not _ID.fullmatch(pid):
        raise ValueError("id")
    i = next((i for i, p in enumerate(l) if p["id"] == pid), None)
    if i is None:
        raise OpError("That prompt is gone")
    return i


def save(name: str, text: str, pid: str = "") -> dict:
    """A new one, or the one with this id in new words. A name is there once."""
    name, text = " ".join(name.split()), text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not name or not text:
        raise OpError("A prompt needs a name and a text")
    if len(name) > NAME:
        raise OpError(f"The name is too long ({NAME} characters at most)")
    if len(text) > TEXT:
        raise OpError(f"The text is too long ({TEXT} characters at most)")

    def go(l):
        i = _at(l, pid) if pid else None
        if any(p["name"].casefold() == name.casefold() for n, p in enumerate(l) if n != i):
            raise OpError(f"There is a prompt “{name}” already")
        if i is not None:
            l[i] = {"id": pid, "name": name, "text": text}
            return pid
        if len(l) >= MOST:
            raise OpError(f"{MOST} prompts are the most")
        l.append({"id": secrets.token_hex(4), "name": name, "text": text})
        return l[-1]["id"]
    return {"message": f"“{name}” is saved", "id": _change(go)}


def remove(pid: str) -> str:
    return f"“{_change(lambda l: l.pop(_at(l, pid)))['name']}” is removed"


def first(pid: str) -> str:
    def go(l):
        l.insert(0, l.pop(_at(l, pid)))
        return l[0]["name"]
    return f"“{_change(go)}” comes first"
