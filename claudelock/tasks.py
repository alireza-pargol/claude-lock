"""Tasks for projects, given from the phone: they wait in line, start by themselves when it is their turn and the
route is up, and say when they need you or are done. Each task is a Claude session of its own (sessions.start), so
everything remote.py can do with a session works on it: read along, answer, stop.

A task can get a copy of the project for itself (a git worktree on its own branch), so that several do not get in
each other's way, or in yours. Without one, a folder is given to one task at a time.

The line is a file, so the phone API that works it off can be restarted at any time."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import feed, files, projects, remote, sessions, system, testruns
from .config import STATE_DIR, Config
from .system import OpError

FILE, LOCK = STATE_DIR / "tasks.json", STATE_DIR / "tasks.lock"
WAITING, KEEP = 30, 40                                 # how many may wait, and how many finished ones are remembered
START = 60                                             # seconds Claude has to show up
OVER = ("done", "failed", "stopped")
OWN = ("You are working in a git worktree of your own, on the branch {branch}. The main copy of the project is elsewhere: "
       "leave it alone. When the task is finished, commit your work on this branch. Do not push or merge it unless you were asked to.")
_ID = re.compile(r"task-[0-9a-f]{10}")
_thread = threading.RLock()


# in every UI
TITLE = "Projects and tasks"
HELP = "Give Claude work in any project from the phone"
WORDS = {"waiting": "in line", "running": "working", "asks": "asks you", "frozen": "frozen", "done": "done", "failed": "failed", "stopped": "stopped"}
VERDICTS = {"open": "to review", "accepted": "accepted", "rejected": "rejected"}


def badge(t: dict) -> tuple[str, str]:
    """(word, colour) for a task of view(): once it is done, your judgement is what matters."""
    if t.get("review") in VERDICTS and t["state"] == "done" or t.get("review") in ("accepted", "rejected"):
        return VERDICTS[t["review"]], {"open": "blue", "accepted": "green"}.get(t["review"], "")
    return WORDS[t["now"]], {"done": "green", "failed": "red", "asks": "red", "running": "amber", "frozen": "blue"}.get(t["now"], "")


def summary(d: dict) -> str:
    """One line about Controller.tasks_status."""
    if not d["on"]:
        return f"{HELP}. Needs “{remote.TITLE}”"
    run, wait = (sum(t["state"] == s for t in d["tasks"]) for s in ("running", "waiting"))
    look = sum(t.get("review") == "open" for t in d["tasks"])
    return (f"{d['found']} project{'s' if d['found'] != 1 else ''} · " + (f"{run} running, {wait} in line" if run or wait else "no open task")
            + (f" · {look} to review" if look else "")
            + (" · paused" if d["paused"] else ""))


# ---------- the file ----------
def _read() -> dict:
    try:
        d = json.loads(files.read_text(FILE))
        if isinstance(d, dict) and isinstance(d.get("tasks"), list):
            return {"paused": bool(d.get("paused")), "tasks": [t for t in d["tasks"] if isinstance(t, dict) and t.get("id")]}
    except (OSError, ValueError):
        pass
    return {"paused": False, "tasks": []}


@contextmanager
def _edit():
    """The line, locked against the other processes that may change it (the API, a terminal), saved afterwards."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with _thread:
        fd = os.open(LOCK, os.O_RDWR | os.O_CREAT, 0o600)
        end = time.monotonic() + 10
        try:
            while True:
                try:
                    system.lock_fd(fd)
                    break
                except BlockingIOError:
                    if time.monotonic() > end:
                        raise OpError("The list of tasks is busy. Try again")
                    time.sleep(0.05)
            d = _read()
            before = json.dumps(d)
            yield d
            over = sorted((t for t in d["tasks"] if t["state"] in OVER), key=lambda t: -t.get("ended", 0))
            old = {t["id"] for t in over[KEEP:] if not t.get("copy")}      # a copy is never forgotten while it exists
            d["tasks"] = [t for t in d["tasks"] if t["id"] not in old]
            if json.dumps(d) != before:
                tmp = FILE.with_suffix(".tmp")
                files.write_text(tmp, json.dumps(d, ensure_ascii=False, indent=1))
                if not system.WINDOWS:
                    os.chmod(tmp, 0o600)
                files.replace(tmp, FILE)
            system.unlock_fd(fd)
        finally:
            os.close(fd)


def _one(d: dict, tid: str) -> dict:
    if not isinstance(tid, str) or not _ID.fullmatch(tid):
        raise ValueError("id")
    t = next((t for t in d["tasks"] if t["id"] == tid), None)
    if not t:
        raise OpError("That task is gone")
    return t


# ---------- giving ----------
def add(folder: str, text: str, cfg: Config, own: bool = False, plan: bool = False, first: bool = False, nonce: str = "") -> dict:
    """nonce: the phone's own number for it, so that a second try after a lost answer does not give it twice."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise OpError("Say what Claude should do")
    if len(text) > remote.MESSAGE:
        raise OpError(f"The task is too long ({len(text)} characters, {remote.MESSAGE} at most)")
    if nonce and not re.fullmatch(r"[0-9A-Za-z]{6,40}", nonce):
        raise ValueError("nonce")
    p = projects.need(folder, cfg)
    if own:
        w = projects.work(folder)
        if not w["git"]:
            raise OpError("Only a git project can have a copy for the task")
        if not w["commits"]:
            raise OpError("This project has no commit yet, so there is nothing to copy")
    with _edit() as d:
        if nonce and (t := next((t for t in d["tasks"] if t.get("nonce") == nonce), None)):
            return {"message": "In line", "id": t["id"]}
        if sum(t["state"] == "waiting" for t in d["tasks"]) >= WAITING:
            raise OpError(f"{WAITING} tasks are waiting already")
        t = {"id": f"task-{secrets.token_hex(5)}", "nonce": nonce, "folder": folder, "name": p["name"], "text": text,
             "title": " ".join(text.split())[:80], "own": bool(own), "plan": bool(plan), "state": "waiting", "note": "",
             "created": time.time()}
        i = next((i for i, x in enumerate(d["tasks"]) if x["state"] == "waiting"), len(d["tasks"])) if first else len(d["tasks"])
        d["tasks"].insert(i, t)
        why = _why(t, d, cfg)
        return {"message": why or "Starting", "id": t["id"]}


# ---------- when it may start ----------
_ROUTE = {"at": 0.0, "says": ""}


def route(cfg: Config) -> str:
    """Why nothing may start right now, or "". The watchdog knows; without one the proxy is asked."""
    from .core import WATCHDOG_STATE
    try:
        w = json.loads(files.read_text(WATCHDOG_STATE))
        if time.time() - w["at"] < max(30, 6 * cfg.interval):
            return ("" if w.get("ok") and not w.get("down") and not w.get("paused")
                    else "Waits until the route is back")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if time.monotonic() - _ROUTE["at"] > 20:
        _ROUTE.update(says="" if system.proxy_check(cfg.proxy, cfg.check_url).ok else "Waits until the route is back",
                      at=time.monotonic())
    return _ROUTE["says"]


def _why(t: dict, d: dict, cfg: Config) -> str:
    """Why a waiting task does not start now, or ""."""
    if d["paused"]:
        return "The line is paused"
    run = [x for x in d["tasks"] if x["state"] == "running"]
    if len(run) >= max(1, cfg.tasks_at_once):
        return f"In line: {len(run)} running"
    if not t["own"] and any(x["folder"] == t["folder"] and not x["own"] for x in run):
        return "In line: another task works in this folder"
    return route(cfg)


# ---------- a copy of its own ----------
def _copy(t: dict) -> dict:
    """A worktree inside the project, where Claude Code extends the project's trust to it."""
    top = projects.git(t["folder"], "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise OpError("The project is no git repository any more")
    root = Path(top.stdout.strip())
    slug = "-".join(re.findall(r"[a-z0-9]+", t["title"].lower()))[:30].strip("-") or "task"
    name = f"{slug}-{t['id'][-4:]}"
    copy, branch = root / ".claude" / "worktrees" / name, f"task/{name}"
    if projects.git(str(root), "check-ignore", "-q", str(copy)).returncode != 0:     # not a change of the project's own
        ex = projects.git(str(root), "rev-parse", "--git-path", "info/exclude").stdout.strip()
        ex = Path(ex) if os.path.isabs(ex) else root / ex
        ex.parent.mkdir(parents=True, exist_ok=True)
        old = files.read_text(ex) if ex.exists() else ""
        files.write_text(ex, old + ("" if not old or old.endswith("\n") else "\n") + "/.claude/worktrees/\n")
    base = projects.git(str(root), "rev-parse", "HEAD").stdout.strip()
    r = projects.git(str(root), "worktree", "add", "-b", branch, str(copy), "HEAD", timeout=180)
    if r.returncode != 0:
        raise OpError(f"git could not make the copy: {(r.stderr.strip().splitlines() or ['failed'])[-1]}")
    inside = os.path.relpath(os.path.realpath(t["folder"]), os.path.realpath(root))
    cwd = copy if inside == "." else copy / inside
    return {"copy": str(copy), "branch": branch, "base": base, "root": str(root), "cwd": str(cwd if cwd.is_dir() else copy)}


def _outcome(t: dict) -> dict:
    """What a task with a copy left there."""
    if not t.get("copy") or not os.path.isdir(t["copy"]):
        return {}
    n = projects.git(t["copy"], "rev-list", "--count", f"{t['base']}..HEAD").stdout.strip()
    st = projects.git(t["copy"], "status", "--porcelain")
    return {"commits": int(n) if n.isdigit() else 0, "loose": len(st.stdout.splitlines()),
            "head": projects.git(t["copy"], "rev-parse", "HEAD").stdout.strip()}


def review(t: dict) -> str:
    """"open" while a finished task waits for your judgement, then "accepted" or "rejected"; "" when there is nothing to judge."""
    if t["state"] not in OVER:
        return ""
    if t.get("review"):
        return t["review"]
    return "open" if t.get("copy") and (t.get("commits") or t.get("loose")) else ""


def recount(copy: str) -> None:
    """Something was committed or put back in this folder: a finished task that worked there says the new numbers."""
    if any(t.get("copy") and Path(t["copy"]) == Path(copy) for t in _read()["tasks"]):
        with _edit() as d:
            for t in d["tasks"]:
                if t["state"] in OVER and t.get("copy") and Path(t["copy"]) == Path(copy):
                    t.update(_outcome(t))


# ---------- following ----------
def _end(path: Path | None, after: int = 0) -> tuple[str, str]:
    """How a conversation stands: ("done" | "stopped" | "error" | "", the last words). after: what was said before that
    byte does not count."""
    if not path:
        return "", ""
    last = None
    try:
        with path.open("rb") as f:
            f.seek(max(after, path.stat().st_size - 400_000))
            for ln in f:
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("type") in ("user", "assistant") and not d.get("isSidechain") and not d.get("isMeta"):
                    last = d
    except OSError:
        return "", ""
    if not last:
        return "", ""
    words = feed.last_words(path).strip()
    words = words if len(words) <= 3000 else words[:3000] + "…"
    if last.get("isApiErrorMessage"):
        return "error", words
    if last["type"] == "user":
        return ("stopped" if "[Request interrupted" in json.dumps(last.get("message")) else ""), words
    return ("" if sessions._unfinished(last) else "done"), words


def _finish(t: dict, state: str, note: str) -> None:
    t.update(state=state, note=note, ended=time.time(), **_outcome(t))
    t.pop("after", None)
    if state == "done":
        t["review"] = "open"
    if t.get("session"):
        run = testruns.last(sessions.transcript_path(t["session"], t.get("cwd") or t["folder"]))
        t["tests"] = {k: run[k] for k in ("state", "stale")} if run else None


def _follow(t: dict, x: dict | None, back: set) -> bool:
    """Brings a running task up to date; True when it is over."""
    now, sid = time.time(), t["session"]
    if x:
        t.pop("gone", None)
        if x["status"] != "idle":
            t["seen"] = True
            return False
        if sessions.is_frozen(x["pid"]) or now - x["since"] < 3 or remote._queued(sid):
            return False
        how, words = _end(sessions.transcript_path(sid, x["cwd"] or t["cwd"]), t.get("after", 0))
        if how == "done":
            _finish(t, "done", words)
        elif how == "error":
            _finish(t, "failed", words or "Claude could not be reached")
        elif how == "stopped":
            _finish(t, "stopped", "Stopped before it was finished")
        elif now - max(x["since"], t["started"]) > START:
            _finish(t, "failed", "Claude stands still without having finished. Open it to see why")
        else:
            return False
        return True
    if sid in back:                                    # ended by the watchdog: it is resumed with the route
        return False
    if not t.get("seen") and now - t["started"] < START:
        return False
    if now - t.setdefault("gone", now) < 8:
        return False
    how, words = _end(sessions.transcript_path(sid, t["cwd"]), t.get("after", 0))
    if how == "done":
        _finish(t, "done", words)
    else:
        _finish(t, "failed", "Its session was closed before it was finished" if t.get("seen") or how else
                "Claude did not start. Try it once at the computer")
    return True


def look(cfg: Config) -> None:
    """One round: what runs is followed, and what may start starts."""
    if not remote.ON.exists() or not FILE.exists():
        return
    if not any(t["state"] in ("waiting", "running") for t in _read()["tasks"]):
        return
    live = {x["id"]: x for x in remote._live()}
    back = {s.get("id") for s in sessions.interrupted() if s.get("auto")}
    over, go = [], []
    with _edit() as d:
        for t in d["tasks"]:
            if t["state"] == "running" and _follow(t, live.get(t["session"]), back):
                over.append(dict(t))
        for t in [t for t in d["tasks"] if t["state"] == "waiting"]:
            if not _why(t, d, cfg):
                t.update(state="running", session=str(uuid.uuid4()), started=time.time(), cwd=t["folder"])
                go.append(dict(t))
    for t in over:
        _tell(t)
    for t in go:                                       # outside the lock: a copy of a large project takes a while
        _start(t, cfg)


def _start(t: dict, cfg: Config) -> None:
    new: dict = {}
    try:
        projects.need(t["folder"], cfg)
        more = ["--permission-mode", "plan"] if t["plan"] else []
        if t["own"]:
            new = _copy(t)
            with _edit() as d:                         # before Claude starts: whatever happens, the copy is on record
                _one(d, t["id"]).update(new)
            more += ["--append-system-prompt", OWN.format(branch=new["branch"])]
        with _edit() as d:                             # stopped while the copy was made
            if _one(d, t["id"])["state"] != "running":
                return
        sessions.start(new.get("cwd") or t["folder"], remote._here(cfg), t["text"], t["session"], more)
        with _edit() as d:
            _one(d, t["id"])["started"] = time.time()
    except (OpError, OSError) as e:
        with _edit() as d:
            x = next((x for x in d["tasks"] if x["id"] == t["id"]), None)
            if x and x["state"] == "running":
                _finish(x, "failed", str(e))
                t = dict(x)
        if t["state"] == "failed":
            _tell(t)


def _tell(t: dict) -> None:
    if t["state"] == "stopped" or remote._on_screen(t.get("session", "")):
        return
    from .core import event
    ok = t["state"] == "done"
    title = f"{t['name']}: task {'done' if ok else 'failed'}"
    event("done" if ok else "failed", f"{title}: {t['title']}",
          alert={"title": title, "body": (t["title"] + "\n" + " ".join(t["note"].split()))[:500], "urgent": not ok, "session": t.get("session", "")})


class Runner(threading.Thread):
    """Works the line off, in the phone API."""

    def __init__(self, cfg: Config):
        super().__init__(name="tasks", daemon=True)
        self.cfg = cfg

    def run(self) -> None:
        while True:
            try:
                if self.cfg.remote_sessions:
                    look(self.cfg)
            except Exception as e:                     # noqa: BLE001  (one odd task must not end the line)
                print(f"[claude-lock api] tasks: {e}", flush=True)
            time.sleep(2)


# ---------- what the UIs show ----------
def view(cfg: Config) -> dict:
    """{"paused", "at_once", "tasks": [... "now": waiting|running|asks|frozen|done|failed|stopped, "why"]}: open ones in
    their order, then the finished ones, newest first."""
    d = _read()
    asking = {a["session"] for a in remote._raw_asks()} if remote.ON.exists() else set()
    live = {x["id"]: x for x in remote._live()} if any(t.get("session") for t in d["tasks"]) else {}
    res = []
    for t in d["tasks"]:
        x = live.get(t.get("session"))
        now = t["state"]
        if now == "running" and x:
            now = "frozen" if sessions.is_frozen(x["pid"]) else "asks" if t["session"] in asking or x["status"] == "waiting" else now
        res.append({**{k: t.get(k) for k in ("id", "folder", "name", "text", "title", "own", "plan", "state", "note", "created", "started",
                                             "ended", "session", "branch", "commits", "loose", "head", "tests", "rounds")},
                    "review": review(t), "into": (t.get("merged") or {}).get("into", ""),
                    "now": now, "open": bool(x), "copy": bool(t.get("copy")), "why": _why(t, d, cfg) if now == "waiting" else ""})
    over = sorted((t for t in res if t["state"] in OVER), key=lambda t: -(t["ended"] or 0))
    rank = {"asks": 0, "frozen": 1, "running": 1, "waiting": 2}
    return {"paused": d["paused"], "at_once": cfg.tasks_at_once,
            "tasks": sorted((t for t in res if t["state"] not in OVER), key=lambda t: rank[t["now"]]) + over}


def brief(cfg: Config) -> dict:
    """How many run and wait: cheap, for every status."""
    d = _read()
    n = lambda s: sum(t["state"] == s for t in d["tasks"])     # noqa: E731
    return {"running": n("running"), "waiting": n("waiting"), "paused": d["paused"], "review": sum(review(t) == "open" for t in d["tasks"])}


# ---------- changing ----------
def cancel(tid: str) -> str:
    with _edit() as d:
        t = _one(d, tid)
        was = t["state"]
        if was in OVER:
            raise OpError("That task is over already")
        _finish(t, "stopped", "Taken out of the line" if was == "waiting" else "Stopped by you")
    if was == "waiting":
        return "Taken out of the line"
    try:
        return remote.stop(t["session"])
    except OpError:                                    # it does nothing right now, or has not started
        return "Stopped"


def stop_all() -> str:
    """Nothing new starts, and what runs stops. What waits keeps its place."""
    pause(True)
    run = [t["id"] for t in _read()["tasks"] if t["state"] == "running"]
    for tid in run:
        try:
            cancel(tid)
        except OpError:
            pass
    return f"{len(run)} stopped, and the line is paused" if run else "The line is paused"


def pause(on: bool) -> str:
    with _edit() as d:
        d["paused"] = bool(on)
    return "Paused: nothing new starts" if on else "The line goes on"


def first(tid: str) -> str:
    with _edit() as d:
        t = _one(d, tid)
        if t["state"] != "waiting":
            raise OpError("Only a waiting task can be moved")
        d["tasks"].remove(t)
        d["tasks"].insert(next((i for i, x in enumerate(d["tasks"]) if x["state"] == "waiting"), len(d["tasks"])), t)
    return "It is next"


def again(tid: str, cfg: Config) -> dict:
    t = _one(_read(), tid)
    if t["state"] not in OVER:
        raise OpError("That task is not over yet")
    return add(t["folder"], t["text"], cfg, t["own"], t["plan"])


def clear(tid: str) -> str:
    """Take a finished task off the list: its session closes (the conversation stays), and its copy goes. A copy with
    work that is not committed stays, and so does a branch with commits."""
    t = _one(_read(), tid)
    if t["state"] not in OVER:
        raise OpError("Stop the task first")
    x = remote._find(t["session"]) if t.get("session") else None
    if x and x["status"] != "idle":
        raise OpError("Claude is working in it. Stop it first")
    has = bool(t.get("copy")) and os.path.isdir(t["copy"])
    if has and (n := _outcome(t)["loose"]):
        raise OpError(f"{n} changed file{'s are' if n > 1 else ' is'} not committed in its copy. Open the task and ask Claude to commit, "
                      f"or look at the computer: {t['copy']}")
    if x:
        _close(x["pid"])
    msg = "Removed"
    if has:
        r = projects.git(t["root"], "worktree", "remove", t["copy"], timeout=60)      # git refuses when work would be lost
        if r.returncode != 0:
            raise OpError(f"git kept the copy: {(r.stderr.strip().splitlines() or ['failed'])[-1]}")
        ahead = projects.git(t["root"], "rev-list", "--count", f"{t['base']}..{t['branch']}").stdout.strip()
        # nothing in it that is not in the project
        if ahead == "0" or projects.git(t["root"], "merge-base", "--is-ancestor", t["branch"], "HEAD").returncode == 0:
            projects.git(t["root"], "branch", "-D", t["branch"])
        else:
            msg = f"Removed. Its work is on the branch {t['branch']}"
    with _edit() as d:
        d["tasks"] = [x for x in d["tasks"] if x["id"] != tid]
    return msg


def _close(pid: int) -> None:
    target = remote.pane(pid)
    name = system.out(["tmux", "display-message", "-p", "-t", target, "#{session_name}"], 5) if target else ""
    sessions.kill([pid])
    if name.startswith("claude-") and shutil.which("tmux"):       # ours, with nothing but its empty shell left
        system.run(["tmux", "kill-session", "-t", f"={name}"], 5)
