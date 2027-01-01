"""Judging what a task did: take its work into the project, send it back with words, or turn it down.

Nothing here throws work away. A merge is tried without touching a file first, and can be taken back until something
new is committed or it is pushed; a task that was turned down keeps its branch and its copy."""
from __future__ import annotations

import os
import re
import time

from . import changes, projects, remote, sessions, tasks, testruns
from .config import Config
from .system import OpError

NOT_NOW = "Claude is working in it. Wait until it is done, or stop it"
_MARK = re.compile(r"[0-9a-f]{7,64}")


def _task(tid: str) -> dict:
    t = tasks._one(tasks._read(), tid)
    if t["state"] not in tasks.OVER:
        raise OpError("That task is not over yet")
    return t


def _sha(root: str, name: str) -> str:
    r = changes._git(root, "rev-parse", "--verify", "-q", f"{name}^{{commit}}")
    return r.stdout.strip() if r.returncode == 0 else ""


def _inside(root: str, old: str, new: str) -> bool:
    """Everything of `old` is in `new` already."""
    return changes._git(root, "merge-base", "--is-ancestor", old, new).returncode == 0


def _into(root: str) -> str:
    return changes._git(root, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()


def _clash(root: str, head: str) -> list[str]:
    """Files that the project and the task changed differently. Tried in git's own store: no file is touched."""
    r = changes._git(root, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", "HEAD", head, timeout=60)
    if r.returncode == 0:
        return []
    if r.returncode == 1:
        return [p for p in r.stdout.split("\0")[1:] if p]
    if "usage:" in r.stderr or "unknown option" in r.stderr or "not a valid object name" in r.stderr.lower():
        raise OpError("The git on this computer is too old to try a merge first (2.38 or newer is needed). Merge it at the computer")
    raise OpError(f"git: {changes._said(r)}")


def _why_not(t: dict, head: str) -> str:
    """Why its work cannot be taken over right now, or ""."""
    root = t["root"]
    if not os.path.isdir(root):
        return "The project is gone"
    if not head:
        return f"The branch {t['branch']} is gone"
    if os.path.isdir(t["copy"]) and _sha(t["copy"], "HEAD") != head:
        return f"Its copy is not on {t['branch']} any more. Look at the computer: {t['copy']}"
    if os.path.isdir(t["copy"]) and (n := tasks._outcome(t)["loose"]):
        return f"{n} changed file{'s are' if n > 1 else ' is'} not committed yet: commit {'them' if n > 1 else 'it'} first, or send the task back"
    if why := changes._blocked(root):
        return f"In the project: {why}"
    if not _into(root):
        return "No branch is checked out in the project"
    if not _inside(root, head, "HEAD") and (l := _clash(root, head)):
        return (f"It does not fit the project any more. Changed in both: {', '.join(l[:5])}{f' and {len(l) - 5} more' if len(l) > 5 else ''}. "
                "Send it back: Claude can bring the two together in its copy")
    return ""


def _busy(t: dict) -> bool:
    x = remote._find(t["session"]) if t.get("session") else None
    return bool(x) and x["status"] != "idle"


def view(tid: str, cfg: Config) -> dict:
    """Everything needed to judge one finished task."""
    t = _task(tid)
    done = t.get("merged") or {}
    res = {"id": tid, "review": tasks.review(t), "own": bool(t.get("copy")), "head": "", "into": done.get("into", ""), "files": None, "commits": [],
           "why": "", "undo": "", "tests": testruns.last(sessions.transcript_path(t.get("session") or "", t.get("cwd") or t["folder"])) if t.get("session") else None}
    if not t.get("copy"):
        return res
    root = t["root"]
    res["head"] = head = _sha(root, f"refs/heads/{t['branch']}") if os.path.isdir(root) else ""
    if res["review"] == "accepted":
        res["undo"] = _why_stays(t)
    else:
        res["into"] = _into(root) if os.path.isdir(root) else ""
        res["why"] = NOT_NOW if _busy(t) else _why_not(t, head)
    if head and os.path.isdir(t["copy"]):
        d = changes.commit_view({"task": tid}, changes.ALL, cfg)
        res["files"] = {"list": d["files"], "hidden": d["hidden"]}
        res["commits"] = changes._commits(t["copy"], changes._since(t))
    return res


# ---------- taking it over ----------
def accept(tid: str, head: str, into: str, cfg: Config) -> str:
    """Merge the task's branch into the branch that is checked out in the project. head, into: what was looked at."""
    t = _task(tid)
    if tasks.review(t) == "accepted":
        raise OpError("That is accepted already")
    if _busy(t):
        raise OpError(NOT_NOW)
    if not t.get("copy"):                              # it worked in the project itself: its work is there already
        _judge(tid, "accepted", {})
        return "Accepted"
    if not _MARK.fullmatch(head):
        raise ValueError("head")
    with changes._writing:
        root = t["root"]
        now = _sha(root, f"refs/heads/{t['branch']}") if os.path.isdir(root) else ""
        if why := _why_not(t, now):
            raise OpError(why)
        here = _into(root)
        if now != head or here != into:
            tasks.recount(t["copy"])
            raise OpError(f"The project is on {here} now, not on {into}. Look again first" if now == head else "The task's work was changed since you looked at it. Look again first")
        before = _sha(root, "HEAD")
        if _inside(root, now, before):                 # merged by hand, or nothing was committed
            _judge(tid, "accepted", {"into": here})
            return f"Accepted: {here} has all of it already"
        r = changes._git(root, "merge", "--no-ff", "--no-edit", "--no-autostash", "-m", f"{t['title']}\n\nFrom {t['branch']}", now, timeout=120)
        if r.returncode != 0:
            if _sha(root, "MERGE_HEAD"):
                changes._git(root, "merge", "--abort", timeout=60)
            left = " It is half done there: look at the computer" if _sha(root, "MERGE_HEAD") or _sha(root, "HEAD") != before else " The project is as it was"
            raise OpError(f"Not merged.{left}. {_plain(r)}")
        _judge(tid, "accepted", {"into": here, "before": before, "sha": _sha(root, "HEAD")})
    return f"Merged into {here}. Nothing is pushed"


def _plain(r) -> str:
    said = changes._said(r)
    if r.returncode == 124:
        return "It took too long (a hook of the project, or a signature that asks for a password?)"
    if "would be overwritten" in r.stderr:
        files = [ln.strip() for ln in r.stderr.splitlines() if ln.startswith("\t")]
        return f"You have changes in the project that are not committed, in the same file{'s' if len(files) != 1 else ''}: {', '.join(files[:5])}"
    if "user.email" in r.stderr or "tell me who you are" in r.stderr.lower():
        return "git does not know your name yet. At the computer: git config --global user.name … and user.email …"
    return said


def _judge(tid: str, what: str, merged: dict) -> None:
    with tasks._edit() as d:
        tasks._one(d, tid).update(review=what, merged=merged, judged=time.time())


def reject(tid: str) -> str:
    t = _task(tid)
    if tasks.review(t) == "accepted":
        raise OpError("That is accepted already. Take that back first")
    _judge(tid, "rejected", {})
    return f"Rejected. Its work stays on {t['branch']}" if t.get("copy") else "Rejected. What it changed is still in the project"


# ---------- and back ----------
def _why_stays(t: dict) -> str:
    """Why the merge cannot be taken back, or ""."""
    m, root = t.get("merged") or {}, t.get("root", "")
    if not m.get("sha"):
        return ""
    if not os.path.isdir(root):
        return "The project is gone"
    if _into(root) != m["into"] or _sha(root, "HEAD") != m["sha"]:
        return f"Something was committed on {m['into']} since then, or another branch is checked out. Take it back at the computer: git revert -m 1 {m['sha'][:10]}"
    if changes._git(root, "for-each-ref", "--contains", m["sha"], "--count=1", "refs/remotes").stdout.strip():
        return f"It is pushed already. Take it back at the computer: git revert -m 1 {m['sha'][:10]}"
    return changes._blocked(root)


def reopen(tid: str) -> str:
    """The judgement is taken back, and with it the merge."""
    t = _task(tid)
    if tasks.review(t) not in ("accepted", "rejected"):
        raise OpError("There is nothing to take back")
    m = t.get("merged") or {}
    with changes._writing:
        if why := _why_stays(t):
            raise OpError(why)
        if m.get("sha"):
            # --keep: what is not committed stays; where that is impossible git refuses, and nothing has changed
            r = changes._git(t["root"], "reset", "-q", "--keep", m["before"], timeout=60)
            if r.returncode != 0:
                raise OpError(f"Not taken back, the project is as it was. {changes._said(r)}")
        _judge(tid, "open", {})
    return f"Taken back: {m['into']} is as it was before" if m.get("sha") else "It waits for your review again"


def send_back(tid: str, text: str, cfg: Config, nonce: str = "") -> str:
    """The same Claude goes on, in the same copy, with what you say about it."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise OpError("Say what should be different")
    if len(text) > remote.MESSAGE:
        raise OpError(f"That is too long ({len(text)} characters, {remote.MESSAGE} at most)")
    if nonce and not re.fullmatch(r"[0-9A-Za-z]{6,40}", nonce):
        raise ValueError("nonce")
    if nonce and tasks._one(tasks._read(), tid).get("sent") == nonce:      # a second try after a lost answer
        return "Claude goes on with it"
    t = _task(tid)
    projects.need(t["folder"], cfg)
    cwd = t.get("cwd") or t["folder"]
    if not t.get("session"):
        raise OpError("It never started, so there is nothing to go on with. Give it again")
    if not os.path.isdir(cwd):
        raise OpError("The copy of this task is gone. Give it again")
    if _busy(t):
        raise OpError("Claude is working in it already. Write to the session instead")
    x, path = remote._find(t["session"]), sessions.transcript_path(t["session"], cwd)
    if not x and not path:
        raise OpError("Its conversation is gone. Give it again")
    if why := tasks.route(cfg):
        raise OpError("The route is down. Send it back when it is up again" if "route" in why else why)
    with tasks._edit() as d:
        now = tasks._one(d, tid)
        if now["state"] not in tasks.OVER:
            raise OpError("That task is not over yet")
        if not now["own"] and any(o["state"] == "running" and o["folder"] == now["folder"] and not o["own"] for o in d["tasks"]):
            raise OpError("Another task works in this folder. Send it back when that one is done")
        old = dict(now)
        # after: only what Claude says from here on is an answer to this
        now.update(state="running", started=time.time(), ended=None, note="", review="", merged={}, seen=False, sent=nonce,
                   after=path.stat().st_size if path else 0, rounds=now.get("rounds", 0) + 1)
        now.pop("gone", None)
    try:
        if x:
            remote.send(t["session"], text, nonce)
        else:
            more = ["--append-system-prompt", tasks.OWN.format(branch=t["branch"])] if t.get("copy") else []
            sessions.resume(t["session"], cwd, remote._here(cfg), text, t["title"], more)
    except BaseException:
        with tasks._edit() as d:
            now = tasks._one(d, tid)
            now.clear()
            now.update(old)
        raise
    return "Claude goes on with it"


# ---------- in words, for the computer's own UIs ----------
_TESTS = {"ok": "The tests passed", "failed": "The tests failed", "unclear": "Tests ran, but their command does not say how they ended", "running": "Tests were started, and no end is known"}


def lines(d: dict) -> list[str]:
    """What there is to know before judging, a line each."""
    res, f = [], d["files"]
    if f:
        n, c = len(f["list"]) + f["hidden"], len(d["commits"])
        res.append(f"{n} file{'s' if n != 1 else ''} changed, +{sum(x['add'] for x in f['list'])} −{sum(x['del'] for x in f['list'])}, "
                   f"in {c} commit{'s' if c != 1 else ''}" + (f", for {d['into']}" if d["into"] and d["review"] == "open" else ""))
    elif not d["own"]:
        res.append("It worked in the project itself, so its changes are there already")
    t = d["tests"]
    res.append(_TESTS[t["state"]] + ("; files were edited after that" if t["stale"] else "") + f": {t['command'].splitlines()[0][:80]}" if t else "Claude ran no tests")
    if why := d["why"] if d["review"] == "open" else d["undo"]:
        res.append(why)
    return res
