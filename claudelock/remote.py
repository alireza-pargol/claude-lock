"""Control sessions from the phone: see what each one does, write to it, answer it, stop it, start one.

Claude Code has no door for this, so three of its own are used:

- hooks in ~/.claude/settings.json (remote_hook.py) reach every session people use, the VS Code extension's
  included: a question is offered to the phone while its dialog stays open at the computer (the first answer
  counts), a message waits until the session is idle and then starts its next turn;
- a session in tmux is typed into like by hand: there a message is an ordinary one, and / commands work;
- the transcript says what happened (feed.py).

It is off until it is switched on at this computer, and the phone cannot switch it on: whoever holds a paired
phone can then make Claude run things here."""
from __future__ import annotations

import dataclasses
import json
import os
import re
import secrets
import shlex
import shutil
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import feed, files, sessions, system
from .config import STATE_DIR, Config
from .system import OpError

DIR = STATE_DIR / "remote"
ON, ASKS, ANSWERS, INBOX, LISTEN, HALT, FILES = (DIR / n for n in ("on", "asks", "answers", "inbox", "listen", "halt", "files"))
BACKUP = STATE_DIR / "settings.json.before-remote"
HOOK = Path(__file__).with_name("remote_hook.py")
FOREVER = 1_728_000                                    # 20 days: a hook's timeout must fit a 32-bit timer
MESSAGE = 20_000                                       # characters
FILE = 30 * 1024 * 1024                                # bytes of one attached file
ATTACHED = 10                                          # files with one message
KEEP = 30 * 86400                                      # seconds an attached file stays here
_SID = re.compile(r"[0-9A-Za-z-]{8,64}")
_ASK = re.compile(r"ask-[0-9a-f]{12}")
GONE = "This session is not running any more. Open it again to write to it"


# ---------- switching it on ----------
def _hook(what: str, windows: bool | None = None, **more) -> dict:
    windows = system.WINDOWS if windows is None else windows
    # Python ends with 2 when its script is missing, and 2 means "stop" or "wake up" to Claude Code: without this
    # check a deleted Claude Lock would keep every session from working
    if windows:                                        # no shell in between: PowerShell and Git Bash quote differently
        return {"type": "command", "command": sys.executable, "args": ["-I", "-S", "-c", _GUARD, str(HOOK), what, str(DIR)], **more}
    need_ = ["-f", str(HOOK)], ["-e", str(HALT if what == "halt" else ON)]     # cheap: halt runs around every tool call
    return {"type": "command", "command": " && ".join([*(f"[ {a} {shlex.quote(b)} ]" for a, b in need_), "exec " + shlex.join(
        [sys.executable, "-I", "-S", str(HOOK), what, str(DIR)])]) + " || exit 0", **more}


_GUARD = ("import os, runpy, sys; p = sys.argv.pop(1); "
          "os.path.isfile(p) and runpy.run_path(p, run_name='__main__')")


def hooks(windows: bool | None = None) -> dict:
    listen = {"hooks": [_hook("listen", windows, asyncRewake=True, timeout=FOREVER)]}
    ask = {"hooks": [_hook("ask", windows, timeout=FOREVER)]}
    halt = {"hooks": [_hook("halt", windows, timeout=10)]}
    # ConfigChange: sessions that sit idle while this is switched on start to listen as well
    return {"SessionStart": [listen], "Stop": [listen], "ConfigChange": [{"matcher": "user_settings", **listen}],
            "PermissionRequest": [ask], "PreToolUse": [halt], "PostToolUse": [halt]}


def _ours(h) -> bool:
    return isinstance(h, dict) and HOOK.name in json.dumps([h.get("command"), h.get("args")])


def _without(d: dict) -> dict:
    """The settings without our hooks; everybody else's stay as they are."""
    all_ = d.get("hooks")
    if not isinstance(all_, dict):
        return d
    left = {}
    for ev, groups in all_.items():
        if not isinstance(groups, list):
            left[ev] = groups
            continue
        keep = []
        for g in groups:
            hs = g.get("hooks") if isinstance(g, dict) else None
            if isinstance(hs, list) and any(map(_ours, hs)):
                hs = [h for h in hs if not _ours(h)]
                if not hs:
                    continue
                g = {**g, "hooks": hs}
            keep.append(g)
        if keep or not groups:
            left[ev] = keep
    d = {**d, "hooks": left}
    if not left:
        d.pop("hooks")
    return d


def _settings(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        d = json.loads(files.read_text(path))
    except (OSError, ValueError) as e:
        raise OpError(f"{path} cannot be read ({e}), so it was left alone") from e
    if not isinstance(d, dict):
        raise OpError(f"{path} is not a settings file, so it was left alone")
    return d


def _save(path: Path, d: dict) -> None:
    path = Path(os.path.realpath(path))                # a link into somebody's dotfiles stays a link
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    files.write_text(tmp, json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    if path.exists():
        shutil.copymode(path, tmp)
    files.replace(tmp, path)


def installed(path: str | Path) -> bool:
    """Every hook is in the settings, as this version writes it."""
    try:
        have = _settings(Path(path)).get("hooks") or {}
        return all(g in (have.get(ev) or []) for ev, gs in hooks().items() for g in gs)
    except (OpError, AttributeError):
        return False


@contextmanager
def switching():
    """On and off, each in a process of its own, one after the other: the last one wins."""
    DIR.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(DIR.parent / "remote.lock", os.O_RDWR | os.O_CREAT, 0o600)
    end = time.monotonic() + 20
    try:
        while True:
            try:
                system.lock_fd(fd)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise OpError("Session control is being switched on or off already")
                time.sleep(0.1)
        yield
        system.unlock_fd(fd)
    finally:
        os.close(fd)


def turn_on(path: str | Path, progress=lambda _m: None, wait: float = 2.0) -> str:
    path = Path(path)
    d = _settings(path)
    if d.get("disableAllHooks"):
        raise OpError(f"disableAllHooks is set in {path}: without hooks sessions cannot be reached")
    for p in (DIR, ASKS, ANSWERS, INBOX, LISTEN):
        p.mkdir(parents=True, exist_ok=True)
        if not system.WINDOWS:
            os.chmod(p, 0o700)
    shutil.rmtree(HALT, ignore_errors=True)
    if path.exists() and not BACKUP.exists():
        shutil.copy(path, BACKUP)
    new = _without(d)
    have = dict(new.get("hooks") or {})
    for ev, groups in hooks().items():
        have[ev] = [*(have.get(ev) or []), *groups]
    files.write_text(ON, "")
    progress("Adding the hooks to Claude Code…")
    _save(path, {**new, "hooks": have})
    if wait:                                           # sessions take the hooks up by themselves; the second change
        time.sleep(wait)                               # is the first one that ConfigChange can tell them about
        now = _settings(path)                          # Claude Code may have saved something meanwhile
        os.utime(path)
        _save(path, now)
    return "Sessions can be controlled from the phone"


def turn_off(path: str | Path) -> str:
    files.unlink(ON)                                   # first: every waiting hook leaves by itself
    path = Path(path)
    d = _settings(path)
    new = _without(d)
    if new != d:
        _save(path, new)
    for p in (ASKS, ANSWERS, INBOX, HALT):
        shutil.rmtree(p, ignore_errors=True)
    return "Sessions can no longer be controlled from the phone"


def status(cfg: Config) -> dict:
    on = bool(cfg.remote_sessions)
    return {"on": on, "ready": on and ON.exists() and installed(cfg.claude_settings)}


# the switch in every UI
TITLE = "Control sessions"
HELP = "Paired phones can read, answer, stop and start Claude sessions, VS Code included. Whoever holds one can run things here"
MISSING = "On, but the hooks are missing from Claude Code's settings: switch it off and on"


def need(cfg: Config) -> None:
    if not cfg.remote_sessions:
        raise OpError("Controlling sessions is off. Turn it on at the computer: Claude Lock → Phone → "
                      "Control sessions, or: claude-lock phone control on")


# ---------- files shared with the hooks ----------
def _read(p: Path):
    try:
        return json.loads(files.read_text(p))
    except (OSError, ValueError):
        return None


def _write(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    files.replace(tmp, p)


def _held(lock: Path) -> bool:
    """Somebody holds this lock: its hook is alive."""
    try:
        fd = os.open(lock, os.O_RDWR)
    except OSError:
        return False
    try:
        system.lock_fd(fd)
        system.unlock_fd(fd)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


def _listener(sid: str, pid: int) -> bool:
    return _held(LISTEN / f"{sid}.{pid}.lock")


# ---------- sessions, without reading their transcripts ----------
def _live() -> list[dict]:
    """{"pid", "id", "cwd", "status", …} of every running session: cheap, for questions asked many times a minute."""
    res = []
    for pid in system.claude_pids():
        m = sessions._meta(pid)
        if _SID.fullmatch(str(m.get("sessionId") or "")):
            res.append({"pid": pid, "id": m["sessionId"], "cwd": m.get("cwd") or system.proc_cwd(pid),
                        "status": m.get("status") or "", "waiting_for": m.get("waitingFor") or "",
                        "entrypoint": m.get("entrypoint") or "", "name": m.get("name") or "",
                        "updated": (m.get("updatedAt") or 0) / 1000, "since": (m.get("statusUpdatedAt") or 0) / 1000})
    return res


def _find(sid: str) -> dict | None:
    """The newest process of a session (VS Code and a terminal may both have it open)."""
    hits = [x for x in _live() if x["id"] == sid]
    return max(hits, key=lambda x: x["updated"]) if hits else None


def _running(sid: str) -> dict:
    x = _find(sid)
    if not x:
        raise OpError(GONE)
    return x


def _transcript(sid: str, cwd: str = "") -> Path:
    if not _SID.fullmatch(sid or ""):
        raise ValueError("id")
    p = sessions.transcript_path(sid, cwd)
    if not p:
        raise OpError("This conversation has no messages yet" if _find(sid) else "That conversation is gone")
    return p


def _label(sid: str, cwd: str, name: str = "") -> str:
    p = sessions.transcript_path(sid, cwd)
    return (sessions.transcript_info(p).get("title") if p else "") or name or Path(cwd).name or sid[:8]


# ---------- tmux ----------
def _parents(pid: int) -> list[int]:
    res = [pid]
    while res[-1] > 1 and len(res) < 30:
        try:
            res.append(int(Path(f"/proc/{res[-1]}/stat").read_text().rsplit(")", 1)[1].split()[1]))
        except (OSError, ValueError, IndexError):
            break
    return res


def pane(pid: int) -> str | None:
    """The tmux pane a session runs in, whoever opened it."""
    if system.WINDOWS or not shutil.which("tmux"):
        return None
    out = system.out(["tmux", "list-panes", "-a", "-F", "#{pane_pid} #{pane_id}"], 5)
    panes = {int(a): b for a, _, b in (ln.partition(" ") for ln in out.splitlines()) if a.isdigit()}
    return next((panes[p] for p in _parents(pid) if p in panes), None)


_SGR = re.compile(r"\x1b\[[0-9;:]*m")


def _draft(target: str) -> str:
    """What stands unsent in Claude's input box; its grey suggestion does not count."""
    lines = system.out(["tmux", "capture-pane", "-p", "-e", "-t", target], 5).splitlines()
    for i in range(len(lines) - 1, -1, -1):
        raw = lines[i]
        text = _SGR.sub("", raw).replace("\xa0", " ").strip()
        if text.startswith("❯"):
            text = text[1:].strip()
            return "" if re.search(r"\x1b\[(?:[0-9;]*;)?(?:2|7)(?:;[0-9;]*)?m", raw) else text
    return ""


def _type(target: str, text: str) -> None:
    if _draft(target):
        raise OpError("Something is typed there at the computer and not sent yet, so nothing was added to it")
    buf = "claude-lock-" + secrets.token_hex(4)
    r = system.run(["tmux", "load-buffer", "-b", buf, "-"], 5, text)
    if r.returncode == 0:                              # as one paste: a line break in it does not send it
        r = system.run(["tmux", "paste-buffer", "-p", "-d", "-b", buf, "-t", target], 5)
    if r.returncode != 0:
        raise OpError(f"tmux: {r.stderr.strip()}")
    for _ in range(8):
        time.sleep(0.25)
        system.run(["tmux", "send-keys", "-t", target, "Enter"], 5)
        time.sleep(0.25)
        if not _draft(target):
            return
    raise OpError("The message stands in the session's input box, but could not be sent")


# ---------- writing to a session ----------
def _queued(sid: str) -> list[dict]:
    res = []
    for p in sorted((INBOX / sid).glob("*.json")):
        d = _read(p)
        if d:
            res.append({"id": p.stem, "text": d.get("said", d.get("text", "")), "files": d.get("files") or [], "at": d.get("at", 0)})
    return res


# ---------- files that come with a message ----------
def _file_name(name: str) -> str:
    """A name from the phone, fit for a file on Linux and Windows and for one line of a message."""
    name = re.split(r"[\\/]", name)[-1]
    name = "".join("_" if c in '<>:"|?*' or not c.isprintable() else c for c in name).strip(" .")
    stem, dot, end = name.rpartition(".")
    if not dot or len(end) > 10:
        stem, end = name, ""
    if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", stem.split(".")[0].strip()):
        stem = "_" + stem
    stem = stem.encode()[:120].decode(errors="ignore").strip(" .") or "file"      # a file name has 255 bytes at most
    return f"{stem}.{end}" if end else stem


def receive(key: str, name: str, size: int, read) -> dict:
    """One file from the phone; read(n) gives its next bytes. key: the phone's own number for it, as in send()."""
    if not _KEY.fullmatch(key):
        raise ValueError("key")
    if size <= 0:
        raise OpError("That file is empty")
    if size > FILE:
        raise OpError(f"That file is too large ({size / 1048576:.0f} MB, {FILE // 1048576} MB at most)")
    name = _file_name(name)
    FILES.mkdir(parents=True, exist_ok=True, mode=0o700)
    part = FILES / f"{key}.{secrets.token_hex(4)}.part"
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            left = size
            while left:
                b = read(min(left, 1 << 16))
                if not b:
                    raise ConnectionError("the phone left in the middle of a file")
                f.write(b)
                left -= len(b)
        with _SENDING:
            if not _file(key):                         # there already: the answer to the first try was lost
                (FILES / key).mkdir(mode=0o700, exist_ok=True)
                files.replace(part, FILES / key / name)
    finally:
        files.unlink(part)
    return {"id": key, "name": name, "message": f"{name} has arrived"}


def _file(key: str) -> Path | None:
    try:
        return next((p for p in (FILES / key).iterdir() if p.is_file()), None)
    except OSError:
        return None


def _attached(keys) -> list[dict]:
    if not isinstance(keys or [], list) or not all(isinstance(k, str) and _KEY.fullmatch(k) for k in keys or []):
        raise ValueError("files")
    if len(keys or []) > ATTACHED:
        raise OpError(f"{ATTACHED} files at most with one message")
    res = [(k, _file(k)) for k in keys or []]
    if not all(p for _, p in res):
        raise OpError("An attached file is not on the computer any more. Attach it again")
    return [{"id": k, "name": p.name} for k, p in res]


def _with(text: str, attached: list[dict]) -> str:
    """The message as Claude gets it: it opens the files itself. feed.py turns this into names again."""
    if not attached:
        return text
    return "\n\n".join(filter(None, [text, "\n".join([feed.ATTACHED, *(f"- {FILES / a['id'] / a['name']}" for a in attached)])]))


_KEY = re.compile(r"[0-9A-Za-z]{6,40}")


def send(sid: str, text: str, nonce: str = "", via: str = "phone", attached=None) -> str:
    """nonce: the phone's own number for this message, so that a second try after a lost answer changes nothing.
    attached: the keys of files it sent before (receive)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text and not attached:
        raise OpError("The message is empty")
    if len(text) > MESSAGE:
        raise OpError(f"The message is too long ({len(text)} characters, {MESSAGE} at most)")
    if nonce and not _KEY.fullmatch(nonce):
        raise ValueError("nonce")
    with _SENDING:
        if nonce and nonce in _SENT:
            return _SENT[nonce]
        msg = _send(_running(sid), text, nonce or secrets.token_hex(6), via, _attached(attached))
        if nonce:
            _SENT[nonce] = msg
            while len(_SENT) > 200:
                _SENT.pop(next(iter(_SENT)))
        if via == "phone":
            _WROTE[sid] = time.time()
        return msg


_SENDING = threading.Lock()
_SENT: dict[str, str] = {}
_WROTE: dict[str, float] = {}                          # sessions written to from the phone: it hears when they are done


def _send(x: dict, said: str, nonce: str, via: str, attached: list[dict]) -> str:
    sid, pid, text = x["id"], x["pid"], _with(said, attached)
    frozen = sessions.is_frozen(pid)
    target = pane(pid)
    if target and not frozen and x["status"] in ("idle", "busy"):
        _type(target, text)
        return "Sent" if x["status"] == "idle" else "Sent: Claude reads it while it works"
    here = _listener(sid, pid)
    if not here and x["status"] == "idle":
        raise OpError("This session cannot be reached yet: it has been idle since before session control was "
                      "switched on. Use “Continue here”, or write to it once at the computer")
    p = INBOX / sid / f"{int(time.time() * 1000)}-{nonce}.json"
    _write(p, {"text": text, "said": said, "files": attached, "pid": pid, "at": time.time(), "via": via})
    if frozen:
        return "Claude is frozen: it gets this when it carries on"
    if x["status"] != "idle":
        return "In line: Claude gets it when this turn is done"
    for _ in range(25):
        time.sleep(0.2)
        if not p.exists():
            return "Sent"
    return "In line: the session has not taken it yet"


def unsend(sid: str, mid: str) -> str:
    if not _SID.fullmatch(sid) or not re.fullmatch(r"\d+-[0-9A-Za-z]+", mid):
        raise ValueError("id")
    p = INBOX / sid / f"{mid}.json"
    if not p.exists():
        raise OpError("Claude has it already")
    files.unlink(p)
    return "Taken back"


# ---------- questions and approvals ----------
def _rule(s: dict) -> str:
    """A suggestion of Claude Code ("do not ask again for …") in words."""
    where = {"session": "for this session", "localSettings": "in this project", "projectSettings": "for everyone in this project",
             "userSettings": "in all projects"}.get(s.get("destination"), "")
    kind = s.get("type")
    if kind == "addRules" and s.get("behavior") == "allow":
        rules = [f"{r.get('toolName')}({r['ruleContent']})" if r.get("ruleContent") else str(r.get("toolName"))
                 for r in s.get("rules") or [] if isinstance(r, dict)]
        return f"Always allow {', '.join(rules)} {where}".strip() if rules else ""
    if kind == "setMode":
        mode = {"acceptEdits": "Accept all edits", "default": "Ask before every step", "auto": "Auto mode",
                "plan": "Plan first"}.get(s.get("mode"))
        return f"{mode} {where}".strip() if mode else ""   # never offer to switch every question off
    if kind == "addDirectories":
        return f"Allow {', '.join(map(str, s.get('directories') or []))} {where}".strip()
    return ""


def _raw_asks() -> list[dict]:
    """Questions whose hook is still waiting, oldest first; what a killed hook left behind is removed."""
    res = []
    for p in ASKS.glob("ask-*.json"):
        d = _read(p)
        if not d or not _ASK.fullmatch(str(d.get("id"))):
            continue
        if _held(p.with_suffix(".lock")):
            res.append(d)
        elif time.time() - d.get("at", 0) > 5:
            for x in (p, p.with_suffix(".lock"), ANSWERS / p.name):
                files.unlink(x)
    return sorted(res, key=lambda d: d.get("at", 0))


def asks(cfg: Config) -> list[dict]:
    """Every open question as the UIs show it. (The file, not the setting: a window that was open before the
    feature was switched on still has the old settings.)"""
    if not ON.exists():
        return []
    now, res = time.time(), []
    for d in _raw_asks():
        tool, data = d["tool"], d.get("input") if isinstance(d.get("input"), dict) else {}
        what = feed.describe(tool, data, 20_000)
        sm = sessions._meta(d["pid"]) if d.get("pid") else {}
        kind = {"AskUserQuestion": "question", "ExitPlanMode": "plan"}.get(tool, "approval")
        res.append({
            "id": d["id"], "session": d["session"], "label": _label(d["session"], d.get("cwd") or "", sm.get("name") or ""),
            "cwd": d.get("cwd", ""), "kind": kind, "tool": tool, "at": d["at"], **what,
            "questions": data.get("questions") if kind == "question" else None,
            "always": [{"n": i, "label": t} for i, s in enumerate(d.get("always") or [])
                       if kind == "approval" and isinstance(s, dict) and (t := _rule(s))],
            "announced": now - d["at"] >= cfg.remote_notify_after})
    return res


def _as_prompt(a: dict) -> dict:
    """An approval in the form of sessions.prompts(), for the UIs that only know Approve and Deny."""
    body = "\n".join(filter(None, [a["title"], a["detail"], a["body"],
                                   *(f"- {e['old']}\n+ {e['new']}" for e in a["edits"])]))
    if a["cut"]:
        body += "\n… (too long to show completely)"
    return {"id": a["id"], "key": a["id"], "label": a["label"], "question": body, "options": ["Yes"], "ask": True,
            "session": a["session"], "long": a["cut"] or len(body) > 350, "announced": a["announced"]}


def prompts(cfg: Config, mine: list[dict] | None = None) -> list[dict]:
    """Everything that can be answered with Approve or Deny: what the hooks offer, and the screens of sessions we
    opened where no hook is waiting (the feature is off, or Claude Code asks whether to trust a folder)."""
    mine = asks(cfg) if mine is None else mine
    screens = sessions.prompts()
    if mine and screens:
        covered = {pane(d["pid"]) for d in _raw_asks() if d.get("pid")} - {None}
        screens = [p for p in screens if _pane_of(p["id"]) not in covered]
    return [_as_prompt(a) for a in mine if a["kind"] != "question"] + screens


def _pane_of(name: str) -> str:
    return "" if system.WINDOWS else system.out(["tmux", "display-message", "-p", "-t", f"={name}:", "#{pane_id}"], 5)


def answer(aid: str, yes: bool, answers: dict | None = None, always: int | None = None, say: str = "",
           stop: bool = False) -> str:
    """Settle a question. Only what was asked can be answered, and a rule is one Claude Code suggested itself."""
    if not _ASK.fullmatch(aid):
        raise ValueError("id")
    d = next((x for x in _raw_asks() if x["id"] == aid), None)
    if not d:
        raise OpError("That was already answered")
    a: dict = {"yes": bool(yes)}
    if yes and d["tool"] == "AskUserQuestion":
        qs = [q.get("question") for q in (d.get("input") or {}).get("questions") or [] if isinstance(q, dict)]
        given = {k: str(v).strip() for k, v in (answers or {}).items() if k in qs}
        if set(given) != set(qs) or not all(given.values()):
            raise OpError("Answer every question first")
        if any(len(v) > MESSAGE for v in given.values()):
            raise OpError("That answer is too long")
        a["answers"] = given
    if yes and always is not None:
        rules = d.get("always") or []
        if not isinstance(always, int) or isinstance(always, bool) or not 0 <= always < len(rules) or not _rule(rules[always]):
            raise ValueError("always")
        a["always"] = always
    if not yes:
        a.update(say=say.strip()[:4000], stop=bool(stop))
    p = ANSWERS / f"{aid}.json"
    _write(p, a)
    for _ in range(40):                                # done only when the hook has passed it on
        time.sleep(0.1)
        if not (ASKS / f"{aid}.json").exists():
            files.unlink(p)
            return "Answered" if d["tool"] == "AskUserQuestion" else "Approved" if yes else "Denied"
    if d.get("pid") and sessions.is_frozen(d["pid"]):
        return "Claude is frozen: it gets the answer when it carries on"
    files.unlink(p)
    raise OpError("The session did not take the answer. Try again, or answer at the computer")


# ---------- stop, move, open ----------
def stop(sid: str) -> str:
    x = _running(sid)
    if sessions.is_frozen(x["pid"]):
        raise OpError("Claude is frozen: it does nothing right now")
    for d in _raw_asks():                              # it waits for an answer: no, and stop
        if d["session"] == sid:
            answer(d["id"], False, stop=True)
            return "Stopped"
    if x["status"] == "idle":
        raise OpError("Claude is not working right now")
    target = pane(x["pid"])
    if target and x["status"] == "busy":
        system.run(["tmux", "send-keys", "-t", target, "Escape"], 5)
        if _becomes_idle(sid, 5):
            return "Stopped"
    _write(HALT / f"{sid}.json", {"at": time.time()})
    if _becomes_idle(sid, 4):
        _unhalt(sid)
        return "Stopped"
    threading.Thread(target=lambda: (_becomes_idle(sid, 1800), _unhalt(sid)), daemon=True).start()
    return "Claude stops as soon as the step it is on is done"


def _becomes_idle(sid: str, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        x = _find(sid)
        if not x or x["status"] == "idle":
            return True
        time.sleep(0.3)
    return False


def _unhalt(sid: str) -> None:
    """The next turn must not be stopped as well, and without the folder the hook costs nothing."""
    files.unlink(HALT / f"{sid}.json")
    try:
        HALT.rmdir()
    except OSError:
        pass


def _here(cfg: Config) -> Config:
    if not system.WINDOWS and not shutil.which("tmux"):
        raise OpError("This needs tmux on the computer: sudo apt install tmux")
    return cfg if system.WINDOWS else dataclasses.replace(cfg, resume_in="tmux")


def _attach_hint(where: str) -> str:
    m = re.search(r"tmux session (\S+)", where)
    return f". At the computer: tmux attach -t {m[1]}" if m else ""


def takeover(sid: str, cfg: Config) -> str:
    """Close a session where it runs (VS Code, a plain terminal) and carry it on in tmux, where everything works."""
    cfg = _here(cfg)
    x = _running(sid)
    if pane(x["pid"]):
        raise OpError("This session can already be controlled completely")
    s = next((s for s in sessions.live() if s.pid == x["pid"]), None)
    if not s or not s.transcript:
        raise OpError("This session has no conversation to carry on yet")
    left = [_with(m["text"], m["files"]) for m in _queued(sid)]
    sessions.remember([s], "moved for the phone", auto=False)      # if the next step fails it can be resumed
    sessions.kill([x["pid"]])
    msg = sessions.resume(sid, s.cwd, cfg, "\n\n".join(left) or None, s.label)
    shutil.rmtree(INBOX / sid, ignore_errors=True)
    return f"{s.label} carries on here{_attach_hint(msg)}"


def reopen(sid: str, cfg: Config) -> str:
    """A conversation from the past, as it was left."""
    cfg = _here(cfg)
    if _find(sid):
        raise OpError("That session is already running")
    p = _transcript(sid)
    cwd = _origin(p)["cwd"]
    if not cwd:
        raise OpError("The folder of that conversation is not known")
    label = sessions.transcript_info(p).get("title") or Path(cwd).name
    return f"{label} is open again{_attach_hint(sessions.resume(sid, cwd, cfg, None, label))}"


def start(cwd: str, text: str, cfg: Config, attached=None) -> dict:
    cfg = _here(cfg)
    if cwd not in {f["path"] for f in folders()}:      # Claude Code trusts it already; the phone names no other
        raise OpError("Start Claude in that folder once at the computer first")
    if len(text) > MESSAGE:
        raise OpError("The message is too long")
    text = _with(text.strip(), _attached(attached))
    sid, where = sessions.start(cwd, cfg, text)
    if text:
        _WROTE[sid] = time.time()
    return {"message": f"Started in {Path(cwd).name}{_attach_hint(where)}", "id": sid}


def folders() -> list[dict]:
    """The folders where you told Claude Code that you trust them, those used last first."""
    base = Path(os.environ["CLAUDE_CONFIG_DIR"]) if os.environ.get("CLAUDE_CONFIG_DIR") else sessions.HOME
    d = _read(base / ".claude.json") or {}
    res = []
    for path, p in (d.get("projects") or {}).items():
        if isinstance(p, dict) and p.get("hasTrustDialogAccepted") and os.path.isdir(path):
            try:
                used = (sessions.PROJECTS_DIR / re.sub(r"[^A-Za-z0-9]", "-", path)).stat().st_mtime
            except OSError:
                used = 0
            res.append({"path": path, "name": Path(path).name or path, "used": used})
    return sorted(res, key=lambda f: -f["used"])[:60]


def _origin(p: Path) -> dict:
    """Folder and kind of a conversation, from its first lines."""
    res = {"cwd": "", "entrypoint": ""}
    try:
        with p.open(encoding="utf-8", errors="replace") as f:
            for _, ln in zip(range(60), f):
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                for k in res:
                    res[k] = res[k] or str(d.get(k) or "")
                if all(res.values()):
                    break
    except OSError:
        pass
    return res


def past(n: int = 20, cwd: str = "") -> list[dict]:
    """Conversations that are not open anywhere, newest first; those of one folder, or of all."""
    live, res = {x["id"] for x in _live()}, []
    found = []
    where = re.sub(r"[^A-Za-z0-9]", "-", cwd) if cwd else "*"
    for p in sessions.PROJECTS_DIR.glob(f"{where}/*.jsonl"):
        try:
            found.append((p.stat().st_mtime, p))
        except OSError:
            pass
    for at, p in sorted(found, key=lambda x: -x[0])[:n * 3]:
        if p.stem in live or not _SID.fullmatch(p.stem):
            continue
        o = _origin(p)
        if o["entrypoint"].startswith("sdk") or not o["cwd"] or not os.path.isdir(o["cwd"]):
            continue
        i = sessions.transcript_info(p)
        if i.get("title") or i.get("last_prompt"):
            res.append({"id": p.stem, "label": i.get("title") or i["last_prompt"][:80], "cwd": o["cwd"],
                        "updated": at, "last_prompt": i.get("last_prompt", "")})
        if len(res) >= n:
            break
    return res


# ---------- what the phone watches ----------
def state(sid: str, cfg: Config) -> dict:
    x = _find(sid)
    if not x:
        return {"id": sid, "running": False, "asks": [], "queued": []}
    frozen, target = sessions.is_frozen(x["pid"]), pane(x["pid"])
    listens = _listener(sid, x["pid"])
    return {"id": sid, "running": True, "pid": x["pid"], "cwd": x["cwd"], "status": x["status"],
            "waiting_for": x["waiting_for"], "frozen": frozen,
            "where": sessions.Session(pid=None, entrypoint=x["entrypoint"]).where,
            # full: typed into; turns: between two turns; later: once it has finished the turn it is in; no: not at all yet
            "reach": "full" if target else "turns" if listens else "later" if x["status"] in ("busy", "waiting") else "no",
            # on Windows a new window can do no more, except listen
            "movable": not target and (not listens if system.WINDOWS else bool(shutil.which("tmux"))),
            "asks": [a for a in asks(cfg) if a["session"] == sid], "queued": _queued(sid)}


def _sign(sid: str, path: Path | None) -> tuple:
    """Changes whenever the phone should hear something."""
    x = _find(sid)
    names = tuple(sorted(p.name for d in (ASKS, INBOX / sid) for p in d.glob("*.json")))
    if not x:
        return ("gone", feed.size(path) if path else 0, names)
    return (x["pid"], x["status"], sessions.is_frozen(x["pid"]), _listener(sid, x["pid"]), names, feed.size(path) if path else 0)


def _path(sid: str) -> Path | None:
    if not _SID.fullmatch(sid or ""):
        raise ValueError("id")
    x = _find(sid)
    p = sessions.transcript_path(sid, x["cwd"] if x else "")
    if not p and not x:
        raise OpError("That conversation is gone")
    return p


def open_(sid: str, cfg: Config, before: int | None = None) -> dict:
    p = _path(sid)
    _WATCHED[sid] = time.time()
    pg = feed.page(p, before) if p else {"items": [], "first": 0, "next": 0, "more": False}
    x = _find(sid) or {}
    return {**pg, "state": state(sid, cfg), "sign": _hash(_sign(sid, p)),
            "label": _label(sid, x.get("cwd", ""), x.get("name", ""))}


def follow(sid: str, cfg: Config, at: int, sign: str, seconds: float, gone=lambda: False) -> dict:
    """Answers as soon as anything changed after `at` and `sign`, or after `seconds`. gone(): the phone hung up, so
    nobody is looking any more."""
    end = time.monotonic() + seconds
    while True:
        p = _path(sid)
        if gone():
            _WATCHED.pop(sid, None)
            return {}
        _WATCHED[sid] = time.time()
        now = _hash(_sign(sid, p))
        if now != sign or time.monotonic() >= end:
            new = feed.since(p, at) if p else {"items": [], "next": 0}
            return {**new, "state": state(sid, cfg), "sign": now}
        time.sleep(0.4)


def _hash(x) -> str:
    return sessions.hashlib_short(repr(x))


def item(sid: str, at: int, n: int) -> dict:
    x = feed.item(_transcript(sid), at, n)
    if not x:
        raise OpError("That message is gone")
    return x


_WATCHED: dict[str, float] = {}                        # sessions on a phone's screen right now


def _on_screen(sid: str) -> bool:
    return time.time() - _WATCHED.get(sid, 0) < 5


class Announcer(threading.Thread):
    """Tells a phone in the background: a question nobody has answered, and an answer to what it wrote. Runs in the
    phone API; the event wakes the phone's open request (core.wait_event)."""

    def __init__(self, cfg: Config):
        super().__init__(name="announcer", daemon=True)
        self.cfg, self.told = cfg, {}                   # question id -> whose, of those the phone heard about

    def run(self) -> None:
        shutil.rmtree(HALT, ignore_errors=True)        # from before a restart: nobody would take it away again
        try:                                           # an update moved Python or this folder, or the hooks were lost
            if self.cfg.remote_sessions and not status(self.cfg)["ready"]:
                with switching():
                    turn_on(self.cfg.claude_settings, wait=0)
        except OpError as e:
            print(f"[claude-lock api] session control: {e}", flush=True)
        while True:
            try:
                if self.cfg.remote_sessions:
                    self.look()
            except Exception as e:                     # noqa: BLE001  (one odd file must not end the watch)
                print(f"[claude-lock api] announcer: {e}", flush=True)
            time.sleep(2)

    def look(self) -> None:
        from . import telegram
        from .core import event
        now = asks(self.cfg)
        for a in now:
            if a["id"] in self.told or not a["announced"]:
                continue
            if _on_screen(a["session"]):               # not told: it still is news when the phone is put away
                continue
            self.told[a["id"]] = a["label"]
            title = f"{a['label']} " + {"question": "has a question", "plan": "has a plan ready"}.get(
                a["kind"], "is waiting for your approval")
            asked = " · ".join(str(q.get("question") or "") for q in a["questions"] or [] if isinstance(q, dict))
            body = " ".join(asked.split())[:300] or a["title"]
            event("prompt", f"{title}: {body}", alert={"title": title, "body": body, "urgent": True,
                                                       "session": a["session"], "ask": a["id"]})
            if self.cfg.telegram:                      # another company's server: that it waits, not what for
                telegram.send_detached(self.cfg, f"❓ Claude Lock · {title}")
        for gone in self.told.keys() - {a["id"] for a in now}:         # wakes the phone: its notification goes away
            event("answered", f"{self.told.pop(gone)}: answered")
        live = {x["id"]: x for x in _live()}
        for sid, at in list(_WROTE.items()):
            x = live.get(sid)
            if not x or time.time() - at > 86400:
                _WROTE.pop(sid, None)
            # idle again since it was written to, and not only for the moment before it takes the next message
            elif x["status"] == "idle" and x["since"] > at and time.time() - x["since"] > 2 and not _queued(sid):
                _WROTE.pop(sid, None)
                if not _on_screen(sid):
                    p = sessions.transcript_path(sid, x["cwd"])
                    text = " ".join(feed.last_words(p).split())[:400] if p else ""
                    label = _label(sid, x["cwd"], x["name"])
                    event("done", f"{label} is done", alert={"title": f"{label} is done", "body": text, "urgent": False,
                                                             "session": sid})
        self.tidy(live)

    @staticmethod
    def tidy(live: dict) -> None:
        """Messages follow their session into its next process (resumed after a drop); those of a session that will
        not come back go, and so do locks nobody holds."""
        pids = {x["pid"] for x in live.values()}
        back = {d.get("id") for d in sessions.interrupted()}
        for p in INBOX.glob("*/*.json"):
            sid, d = p.parent.name, _read(p) or {}
            if sid in live and d and d.get("pid") not in pids:
                _write(p, {**d, "pid": live[sid]["pid"]})
            elif sid not in live and (sid not in back or time.time() - d.get("at", 0) > 86400):
                files.unlink(p)
        for p in FILES.glob("*"):
            try:
                if time.time() - p.stat().st_mtime > KEEP:
                    shutil.rmtree(p) if p.is_dir() else p.unlink()
            except OSError:
                pass
        for p in LISTEN.glob("*.lock"):
            pid = p.stem.rpartition(".")[2]
            if pid.isdigit() and int(pid) not in pids and not _held(p):
                files.unlink(p)


def forget() -> str:
    """Uninstalling: take the hooks out of Claude Code's settings."""
    from . import config
    cfg = config.load()
    if not ON.exists() and HOOK.name not in json.dumps(_settings(Path(cfg.claude_settings)).get("hooks") or {}):
        return ""
    msg = turn_off(cfg.claude_settings)
    shutil.rmtree(FILES, ignore_errors=True)
    if cfg.remote_sessions:
        cfg.remote_sessions = False
        config.save(cfg)
    return msg


if __name__ == "__main__":                              # the uninstaller: python -m claudelock.remote --forget
    if sys.argv[1:] == ["--forget"]:
        try:
            if said := forget():
                print(f"> {said}")
        except OpError as err:
            print(f"x session control: {err}. Remove the hooks that name remote_hook.py yourself")
