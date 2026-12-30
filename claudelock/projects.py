"""The projects on this computer, for the phone: found below the folders you already trust in Claude Code, and below
those you name here (`claude-lock projects add`). The phone can only ever name a project from this list."""
from __future__ import annotations

import os
import re
import threading
import time
from collections import deque
from pathlib import Path

from . import remote, sessions, system
from .config import Config
from .system import OpError

MARKERS = {".git", "package.json", "pyproject.toml", "requirements.txt", "setup.py", "pubspec.yaml", "Cargo.toml", "go.mod",
           "composer.json", "pom.xml", "build.gradle", "build.gradle.kts", "CMakeLists.txt", "Makefile", "Gemfile", "CLAUDE.md"}
SKIP = {"node_modules", "venv", "env", "vendor", "build", "dist", "target", "out", "bin", "obj", "__pycache__", "site-packages",
        "$RECYCLE.BIN", "System Volume Information", "AppData", "Library", "snap"}
DEPTH, BUDGET, MOST = 3, 2.5, 400                      # folders down, seconds, projects
UNTRUSTED = "Start Claude in that folder once at the computer and trust it. Then it can be used from the phone"
_CACHE: dict = {"key": None, "at": 0.0, "list": []}
_LOCK = threading.Lock()


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def is_trusted(path: str, trusted: set[str]) -> bool:
    """As Claude Code sees it: a folder inherits the trust of one above it, but a repository of its own does not."""
    p = Path(path)
    for q in (p, *p.parents):
        if _norm(str(q)) in trusted:
            return True
        if (q / ".git").exists():
            return False
    return False


def _used(path: str) -> float:
    """When somebody last worked there: Claude, or a commit, checkout or staged change."""
    res = 0.0
    for f in (sessions.PROJECTS_DIR / re.sub(r"[^A-Za-z0-9]", "-", path), Path(path, ".git", "logs", "HEAD"), Path(path, ".git", "index")):
        try:
            res = max(res, f.stat().st_mtime)
        except OSError:
            pass
    if not res:
        try:
            res = os.stat(path).st_mtime
        except OSError:
            pass
    return res


def _branch(path: str) -> str:
    try:
        ref = Path(path, ".git", "HEAD").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""
    return ref.removeprefix("ref: refs/heads/") if ref.startswith("ref:") else ref[:8]


def _scan(roots: list[str], fixed: set[str]) -> list[str]:
    """Projects below the roots, near ones first, within a time that a phone can wait for."""
    end, found, seen = time.monotonic() + BUDGET, [], set()
    todo = deque((r, 0) for r in roots)
    while todo and len(found) < MOST and time.monotonic() < end:
        d, depth = todo.popleft()
        if _norm(d) in seen:
            continue
        seen.add(_norm(d))
        names, below = set(), []
        try:
            with os.scandir(d) as it:
                for n, e in enumerate(it):
                    if n > 3000:                       # a heap of files, not a folder of projects
                        break
                    names.add(e.name)
                    if e.name[0] != "." and e.name not in SKIP and e.is_dir(follow_symlinks=False):
                        below.append(e.path)
        except OSError:
            continue
        mine = bool(names & MARKERS) or any(n.endswith((".sln", ".csproj")) for n in names)
        if mine or d in fixed:
            found.append(d)
        if depth < DEPTH and (not mine or depth == 0 and ".git" not in names):    # what is inside a project belongs to it
            todo.extend((b, depth + 1) for b in sorted(below))
    return found


def found(cfg: Config, fresh: bool = False) -> list[dict]:
    """[{"path", "name", "in", "branch", "git", "used", "trusted"}], those used last first."""
    mine = [f["path"] for f in remote.folders()]
    dirs = [d for d in cfg.project_dirs if os.path.isdir(d)]
    key = (tuple(sorted(mine)), tuple(dirs))
    with _LOCK:
        if not fresh and _CACHE["key"] == key and time.monotonic() - _CACHE["at"] < 45:
            return _CACHE["list"]
        trusted, res, seen = {_norm(p) for p in mine}, [], set()
        for p in [*mine, *_scan([*mine, *dirs], set(mine))]:
            if _norm(p) in seen:
                continue
            seen.add(_norm(p))
            res.append({"path": p, "name": Path(p).name or p, "in": str(Path(p).parent), "branch": _branch(p),
                        "git": os.path.exists(os.path.join(p, ".git")), "used": _used(p), "trusted": is_trusted(p, trusted)})
        res.sort(key=lambda x: (not x["trusted"], -x["used"]))
        _CACHE.update(key=key, at=time.monotonic(), list=res)
        return res


def need(path: str, cfg: Config) -> dict:
    """The project with exactly this path, which may be used from the phone."""
    p = next((x for x in found(cfg) if x["path"] == path), None) or next((x for x in found(cfg, True) if x["path"] == path), None)
    if not p:
        raise OpError("That project is not on the list (any more)")
    if not p["trusted"]:
        raise OpError(UNTRUSTED)
    return p


def git(path: str, *args: str, timeout: float = 15, input: str | None = None, env: dict | None = None):
    # fsmonitor: a repository's own settings could name a program there; asking about it must start nothing
    return system.run(["git", "-c", "core.fsmonitor=false", "--no-optional-locks", "-C", path, *args], timeout, input,
                      {**os.environ, **env} if env else None)


def work(path: str) -> dict:
    """Branch, uncommitted files and the last commit."""
    r = git(path, "status", "--porcelain=v1", "--branch", "--untracked-files=normal")
    if r.returncode != 0:
        return {"git": False}
    head, *files = r.stdout.splitlines() or [""]
    log = git(path, "log", "-1", "--format=%ct%x09%s")
    at, _, subject = log.stdout.strip().partition("\t") if log.returncode == 0 else ("", "", "")
    m = re.match(r"## (?:No commits yet on )?(.+?)(?:\.\.\.\S+)?(?: \[(.+)\])?$", head)
    return {"git": True, "branch": m[1] if m else "", "remote": (m[2] or "") if m else "", "changed": len(files),
            "commit": subject, "commit_at": int(at) if at.isdigit() else 0, "commits": bool(at)}


def detail(path: str, cfg: Config) -> dict:
    p = need(path, cfg)
    here = os.path.join(path, "")
    live = [{"id": x["id"], "status": x["status"], "frozen": sessions.is_frozen(x["pid"]), "cwd": x["cwd"],
             "label": remote._label(x["id"], x["cwd"], x["name"])}
            for x in remote._live() if x["cwd"] == path or (x["cwd"] or "").startswith(here)]
    return {**p, "work": work(path), "sessions": live, "past": remote.past(8, path)}


def add_dir(path: str, cfg: Config) -> str:
    from . import config
    p = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(p):
        raise OpError(f"No such folder: {p}")
    if _norm(p) in map(_norm, cfg.project_dirs):
        return f"{p} is on the list already"
    cfg.project_dirs = [*cfg.project_dirs, p]
    config.save(cfg)
    return f"Projects below {p} are shown on the phone"


def remove_dir(path: str, cfg: Config) -> str:
    from . import config
    p = _norm(os.path.abspath(os.path.expanduser(path)))
    left = [d for d in cfg.project_dirs if _norm(d) != p]
    if len(left) == len(cfg.project_dirs):
        raise OpError(f"{path} is not on the list")
    cfg.project_dirs = left
    config.save(cfg)
    return f"{path} is no longer searched"
