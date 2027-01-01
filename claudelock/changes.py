"""What was changed in a project, for the phone: file by file, to commit or to put back.

The phone names a place (a task, a session or a project) and never a folder of its own choice. Each file it shows
carries a mark of its contents, and the phone sends that mark back: what was changed since you looked is neither
committed nor put back. Before a file is put back, a copy of it is kept, so that can be undone."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import files, projects, remote, sessions, system, tasks
from .config import STATE_DIR, Config
from .system import OpError

KEPT, DAYS = STATE_DIR / "put-back", 30                # files as they were before they were put back
MOST, LINES, WIDE = 300, 3000, 2000                    # files in a list; lines of a file; characters of a line
KEEP_MAX, HASH_MAX = 200_000_000, 4_000_000            # bytes: a copy is kept up to here; read for its mark up to here
LOG = 15                                               # commits shown
ALL = "all"                                            # instead of a commit: everything a task did, as one
NO_GIT = "This folder is not a git project"
MOVED = "changed since you looked at it. Look again first"
_COMMIT, _KEPT = re.compile(r"[0-9a-f]{7,64}"), re.compile(r"back-[0-9a-f]{12}")
_writing = threading.Lock()
_QUIET = {"GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true"}      # nobody is there to answer


def _git(root: str, *args: str, timeout: float = 20, input: str | None = None, index: str = ""):
    env = {**_QUIET, **({"GIT_INDEX_FILE": index} if index else {})}
    if args[0] != "commit":                            # a file may be called *.txt; the project's hooks may mean it as a pattern
        env["GIT_LITERAL_PATHSPECS"] = "1"
    return projects.git(root, *args, timeout=timeout, input=input, env=env)


def _need(root: str, *args: str, **kw) -> str:
    r = _git(root, *args, **kw)
    if r.returncode != 0:
        raise OpError(f"git: {_said(r)}")
    return r.stdout


def _said(r) -> str:
    """The end of what git, or a hook, had to say: that is where the reason is."""
    lines = [ln.rstrip() for ln in (r.stderr.strip() or r.stdout.strip()).splitlines() if ln.strip()]
    return "\n".join(lines[-12:])[-1200:] or "it failed without a word"


# ---------- the place ----------
def _place(q: dict, cfg: Config) -> dict:
    """{"cwd", "base", "branch", "title", "session"} of {"task": id} | {"session": id} | {"folder": path}."""
    if q.get("task"):
        t = tasks._one(tasks._read(), q["task"])
        if t.get("copy") and not os.path.isdir(t["copy"]):
            raise OpError("The copy of this task is gone")
        return {"cwd": t.get("copy") or t["folder"], "base": _since(t), "title": t["title"], "session": t.get("session", "")}
    if q.get("session"):
        sid = q["session"]
        p, x = remote._path(sid), remote._find(sid)
        cwd = x["cwd"] if x else remote._origin(p)["cwd"]
        if not cwd or not os.path.isdir(cwd):
            raise OpError("The folder of that conversation is gone")
        return {"cwd": cwd, "base": "", "title": "", "session": sid}
    if q.get("folder"):
        return {"cwd": projects.need(q["folder"], cfg)["path"], "base": "", "title": "", "session": ""}
    raise KeyError("task, session or folder")


def _since(t: dict) -> str:
    """Where a task's own work begins: after what its branch took over from the project in the meantime."""
    if not t.get("copy"):
        return ""
    m = t.get("merged") or {}
    r = _git(t["copy"], "merge-base", m.get("before") or _head(t["root"]) or t["base"], "HEAD")
    at = r.stdout.strip() if r.returncode == 0 else ""
    # all of it is in the project (merged by hand): then from where it began
    return t["base"] if not at or at == _head(t["copy"]) else at


def _root(cwd: str) -> str:
    r = _git(cwd, "rev-parse", "--show-toplevel")
    if r.returncode != 0:
        if "not a git repository" in r.stderr or r.returncode == 127:
            return ""
        raise OpError(f"git: {_said(r)}")
    return str(Path(r.stdout.rstrip("\n")))


def _head(root: str) -> str:
    r = _git(root, "rev-parse", "--verify", "-q", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def _empty(root: str) -> str:
    """The tree without files: what a first commit is compared with."""
    return _need(root, "hash-object", "-t", "tree", "--stdin", input="").strip()


def _blocked(root: str) -> str:
    """Something half done that only makes sense as a whole, or ""."""
    names = {"MERGE_HEAD": "merge", "CHERRY_PICK_HEAD": "cherry-pick", "REVERT_HEAD": "revert", "rebase-merge": "rebase", "rebase-apply": "rebase"}
    out = _need(root, "rev-parse", *(a for n in names for a in ("--git-path", n))).splitlines()
    for path, what in zip(out, names.values()):
        if os.path.exists(os.path.join(root, path)):
            return f"A {what} is half done here. Ask Claude to finish it, or do it at the computer"
    return ""


# ---------- what is changed ----------
def _full(root: str, path: str) -> str:
    """The file on the disk. A link instead of one of its folders leads somewhere else: for git, too, the file is gone then."""
    full = os.path.join(root, *path.split("/"))
    top, folder = (os.path.normcase(os.path.realpath(x)) for x in (root, os.path.dirname(full)))
    if folder != os.path.normpath(os.path.join(top, os.path.normcase(os.path.dirname(path)))):
        raise OpError(f"{path}: one of its folders is a link now. Do it at the computer")
    return full


def _there(root: str, path: str) -> bool:
    try:
        return os.path.lexists(_full(root, path))
    except OpError:
        return False


def _mark(root: str, path: str) -> str:
    """Another one as soon as the file is another one."""
    try:
        full = _full(root, path)
        st = os.lstat(full)
    except (OSError, OpError):
        return "gone"
    h = hashlib.sha1(f"{stat.S_IFMT(st.st_mode)} {bool(st.st_mode & 0o100) and not system.WINDOWS} {st.st_size} ".encode())
    try:
        if stat.S_ISLNK(st.st_mode):
            h.update(os.fsencode(os.readlink(full)))
        elif stat.S_ISREG(st.st_mode) and st.st_size <= HASH_MAX:
            h.update(files._bytes(Path(full)))
        else:
            h.update(str(st.st_mtime_ns).encode())
    except OSError:
        h.update(str(st.st_mtime_ns).encode())
    return h.hexdigest()[:12]


def _changed(root: str) -> list[dict]:
    """[{"path", "kind", "loose", "fixed"}] of everything that is not committed. loose: git does not know it yet;
    fixed: why nothing can be done with it from here."""
    out = _need(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", timeout=40)
    seen: dict[str, str] = {}
    for e in out.split("\0"):
        if len(e) > 3:                                 # taken out of git but still there: two entries, the first one counts
            seen.setdefault(e[3:], e[:2])
    res = []
    for path, xy in seen.items():
        there, fixed = _there(root, path), ""
        if path.endswith("/"):
            kind, fixed = "new", "A git project of its own"
        elif "U" in xy or xy in ("AA", "DD"):
            kind, fixed = "conflict", "Two versions that git could not join. Ask Claude to resolve it"
        elif xy == "??" or xy[0] == "A":
            if not there:                              # added, then deleted again: nothing left to see
                continue
            kind = "new"
        else:
            kind = "deleted" if xy[0] == "D" or not there else "changed"
            if there and os.path.isdir(os.path.join(root, *path.split("/"))) and not os.path.islink(os.path.join(root, *path.split("/"))):
                fixed = "A git project of its own"     # a submodule
        res.append({"path": path, "kind": kind, "loose": xy == "??", "fixed": fixed, "untracked": xy[0] == "D" and there})
    return sorted(res, key=lambda f: f["path"].lower())


@contextmanager
def _index(root: str):
    """A copy of the index to work with: git's own stays as it is, whatever happens."""
    d = tempfile.mkdtemp(prefix="claude-lock-")
    try:
        mine = os.path.join(root, _need(root, "rev-parse", "--git-path", "index").rstrip("\n"))
        copy = os.path.join(d, "index")
        if os.path.exists(mine):
            shutil.copyfile(mine, copy)
        yield copy
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _paths(l) -> str:
    return "\0".join(l) + "\0"


_DIFF = ("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames")
_FROM = ("--pathspec-from-file=-", "--pathspec-file-nul")


def _show(root: str, index: str, new: list[str]) -> None:
    """New files count as added, in the copy of the index."""
    if new:
        _need(root, "add", "-N", "-f", *_FROM, input=_paths(new), index=index, timeout=60)


def _counts(out: str) -> dict:
    """--numstat -z: {path: (added, removed)}, None for a file that is not text."""
    res = {}
    for ln in out.split("\0"):
        a, _, rest = ln.partition("\t")
        d, _, path = rest.partition("\t")
        if path:
            res[path] = (int(a), int(d)) if a.isdigit() and d.isdigit() else None
    return res


def _touched(sid: str, root: str) -> set[str]:
    """The files this session itself edited, from its conversation. What its commands changed is not in there."""
    try:
        p = remote._path(sid) if sid else None
    except (OpError, ValueError):
        return set()
    res, top = set(), os.path.normcase(os.path.realpath(root))
    if not p:
        return res
    try:
        with p.open("rb") as f:
            for ln in f:
                if b'"tool_use"' not in ln or b'_path"' not in ln:
                    continue
                try:
                    c = json.loads(ln)["message"]["content"]
                except (ValueError, KeyError, TypeError):
                    continue
                for x in c if isinstance(c, list) else ():
                    if isinstance(x, dict) and x.get("name") in ("Edit", "MultiEdit", "Write", "NotebookEdit") and isinstance(x.get("input"), dict):
                        res.add(str(x["input"].get("file_path") or x["input"].get("notebook_path") or ""))
    except OSError:
        pass
    inside = set()
    for f in res:
        full = os.path.normcase(os.path.join(os.path.realpath(os.path.dirname(f)), os.path.basename(f))) if f else ""
        if full.startswith(os.path.join(top, "")):
            inside.add(os.path.relpath(full, top).replace(os.sep, "/"))
    return inside


def _commits(root: str, base: str) -> list[dict]:
    """The latest ones; "new": not in the project yet (a task's branch), or not pushed. None: that is not known."""
    fmt = "--format=%H%x1f%ct%x1f%s"
    r = _git(root, "log", f"-{MOST if base else LOG}", fmt, *([f"{base}..HEAD"] if base else ["HEAD"]), "--")
    if r.returncode != 0:
        return []
    up = None if base else _git(root, "rev-list", f"-{LOG}", "@{upstream}..HEAD")
    fresh = None if base or up.returncode != 0 else set(up.stdout.split())
    res = []
    for ln in r.stdout.splitlines():
        sha, at, subject = (ln.split("\x1f") + ["", ""])[:3]
        res.append({"id": sha, "at": int(at or 0), "subject": subject, "new": True if base else None if fresh is None else sha in fresh})
    return res


def view(q: dict, cfg: Config) -> dict:
    """Everything that is not committed at this place, and the latest commits."""
    p = _place(q, cfg)
    root = _root(p["cwd"])
    if not root:
        return {"git": False, "folder": p["cwd"], "name": Path(p["cwd"]).name, "why": NO_GIT}
    all_ = _changed(root)
    l, head = all_[:MOST], _head(root)
    with _index(root) as ix:
        _show(root, ix, [f["path"] for f in l if f["loose"] and not f["fixed"]])
        n = _counts(_need(root, *_DIFF, "--numstat", "-z", head or _empty(root), "--", index=ix, timeout=40))
    mine = {os.path.normcase(x) for x in _touched(p["session"], root)}
    res = []
    for f in l:
        c = n.get(f["path"], (0, 0))
        res.append({"path": f["path"], "kind": f["kind"], "fixed": f["fixed"], "binary": c is None, "add": c[0] if c else 0, "del": c[1] if c else 0,
                    "mark": "" if f["fixed"] else _mark(root, f["path"]), "mine": os.path.normcase(f["path"]) in mine})
    branch = _git(root, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    half = _blocked(root)
    here = os.path.normcase(os.path.join(os.path.realpath(root), ""))
    busy = [x for x in remote._live() if x["status"] in ("busy", "waiting")
            and os.path.normcase(os.path.join(os.path.realpath(x["cwd"] or "/"), "")).startswith(here)
            and not (f"{os.sep}.claude{os.sep}worktrees{os.sep}" in x["cwd"][len(root):])]      # a copy inside is another place
    return {"git": True, "folder": root, "name": Path(root).name, "branch": branch, "files": res, "hidden": len(all_) - len(l),
            "commits": _commits(root, p["base"]), "kept": _kept(root), "working": bool(busy), "title": p["title"], "own": bool(p["base"]),
            "why": {"commit": half or ("" if branch else "No branch is checked out here"), "back": half or ("" if head else "The project has no commit yet")}}


def _hunks(text: str) -> tuple[list[dict], bool]:
    """A unified diff in parts: [{"old", "new", "head", "lines"}], and whether it was cut."""
    res, n = [], 0
    for ln in text.split("\n"):
        m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)", ln)
        if m:
            res.append({"old": int(m[1]), "new": int(m[2]), "head": m[3][:200], "lines": []})
        elif res and ln:
            if n >= LINES:
                return res, True
            n += 1
            res[-1]["lines"].append(ln if len(ln) <= WIDE else ln[:WIDE] + "…")
    return res, False


def _range(root: str, commit: str, base: str = "") -> tuple[str, str]:
    """What a commit is compared with: the one before it; of a merge, the branch it was merged into."""
    if commit == ALL and base:
        return base, _head(root)
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise ValueError("commit")
    r = _git(root, "rev-parse", "--verify", "-q", f"{commit}^{{commit}}")
    if r.returncode != 0:
        raise OpError("That commit is gone")
    before = _git(root, "rev-parse", "--verify", "-q", f"{commit}^1")
    return (before.stdout.strip() if before.returncode == 0 else _empty(root)), r.stdout.strip()


def commit_view(q: dict, commit: str, cfg: Config) -> dict:
    p = _place(q, cfg)
    root = _root(p["cwd"])
    if not root:
        raise OpError(NO_GIT)
    a, b = _range(root, commit, p["base"])
    at, who, text = (_need(root, "log", "-1", "--format=%ct%x1f%an%x1f%B", b, "--").split("\x1f") + ["", ""])[:3]
    n = _counts(_need(root, *_DIFF, "--numstat", "-z", a, b, "--", timeout=40))
    kinds = _need(root, *_DIFF, "--name-status", "-z", a, b, "--", timeout=40).split("\0")
    kind = {p: {"A": "new", "D": "deleted"}.get(k[:1], "changed") for k, p in zip(kinds[::2], kinds[1::2])}
    l = [{"path": p, "kind": kind.get(p, "changed"), "binary": c is None, "add": c[0] if c else 0, "del": c[1] if c else 0} for p, c in n.items()]
    return {"id": b, "at": int(at or 0), "by": who, "text": text.strip()[:5000], "files": l[:MOST], "hidden": max(0, len(l) - MOST)}


def one(q: dict, path: str, commit: str, cfg: Config) -> dict:
    """One file: what was removed and added."""
    p = _place(q, cfg)
    root = _root(p["cwd"])
    if not root:
        raise OpError(NO_GIT)
    if commit:
        a, b = _range(root, commit, p["base"])
        out = _need(root, *_DIFF, a, b, "--", path, timeout=40)
        f = {"path": path, "mark": ""}
    else:
        f = _find(root, path)
        if f["fixed"]:
            return {"path": path, "kind": f["kind"], "fixed": f["fixed"], "hunks": [], "cut": False, "binary": False, "mark": "", "note": ""}
        f["mark"] = _mark(root, path)                  # before the diff: if it changes in between, the mark is the old one
        with _index(root) as ix:
            _show(root, ix, [path] if f["loose"] else [])
            out = _need(root, *_DIFF, _head(root) or _empty(root), "--", path, index=ix, timeout=40)
    hunks, cut = _hunks(out)
    mode = re.search(r"^old mode (\d+)\nnew mode (\d+)$", out, re.M)
    binary = not hunks and "\nBinary files " in f"\n{out}"
    return {"path": path, "kind": f.get("kind", "changed"), "fixed": "", "hunks": hunks, "cut": cut, "binary": binary, "mark": f["mark"],
            "note": "Git no longer keeps this file. It stays on the computer" if f.get("untracked") else
            ("It can be run now" if mode[2] == "100755" else "It cannot be run any more") if mode else ""}


def _find(root: str, path: str) -> dict:
    f = next((f for f in _changed(root) if f["path"] == path), None)
    if not f:
        raise OpError(f"{path} has no change (any more)")
    return f


# ---------- committing ----------
def commit(q: dict, message: str, chosen: dict, cfg: Config) -> dict:
    """Commits these files, {path: mark}, as they were seen, and nothing else: what is staged stays staged."""
    message = message.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not message:
        raise OpError("Say in a few words what was changed")
    if len(message) > 5000:
        raise OpError("The message is too long")
    if not isinstance(chosen, dict) or not all(isinstance(m, str) for m in chosen.values()):
        raise ValueError("files")
    if not chosen:
        raise OpError("Choose at least one file")
    root = _root(_place(q, cfg)["cwd"])
    if not root:
        raise OpError(NO_GIT)
    with _writing:
        if why := _blocked(root):
            raise OpError(why)
        branch = _git(root, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
        if not branch:
            raise OpError("No branch is checked out here")
        now = {f["path"]: f for f in _changed(root)}
        for path in chosen:
            if path not in now:
                raise OpError(f"{path} has no change (any more)")
            if now[path]["fixed"]:
                raise OpError(f"{path}: {now[path]['fixed']}")
        head = _head(root)
        with _index(root) as ix:
            # as `git commit --only` does it: the last commit and these files, in an index of its own
            _need(root, "read-tree", *(["--reset", head] if head else ["--empty"]), index=ix, timeout=60)
            out = [p for p in chosen if now[p]["kind"] == "deleted"]
            put = [p for p in chosen if now[p]["kind"] != "deleted"]
            if put:
                _need(root, "add", "-f", *_FROM, input=_paths(put), index=ix, timeout=60)
            if out:
                _need(root, "rm", "-q", "--cached", "--ignore-unmatch", *_FROM, input=_paths(out), index=ix, timeout=60)
            for path, mark in chosen.items():          # after they were taken: these are the contents you saw
                if _mark(root, path) != mark:
                    raise OpError(f"{path} was {MOVED}")
            if _head(root) != head:
                raise OpError("Somebody committed at this moment. Look again first")
            r = _git(root, "commit", "-q", "--cleanup=whitespace", "-m", message, index=ix, timeout=100)
            if r.returncode == 124:
                raise OpError("The commit took too long (a hook of the project?). Try it at the computer")
            if r.returncode != 0:
                said = _said(r)
                if "tell me who you are" in r.stderr.lower() or "user.email" in r.stderr:
                    said = "git does not know your name yet. At the computer: git config --global user.name … and user.email …"
                raise OpError(f"Not committed. {said}")
        # the project's own index learns about these files only
        after = _git(root, "reset", "-q", *_FROM, input=_paths(chosen), timeout=60)
        left = len(_changed(root))
        n = len(chosen)
        tasks.recount(root)
        return {"message": f"Committed {n} file{'s' if n != 1 else ''} on {branch}" + (f". {left} still open" if left else "")
                + ("" if after.returncode == 0 else ". git still shows them as staged: another git was busy"), "id": _head(root)}


# ---------- putting back ----------
def _meta(d: Path) -> dict | None:
    try:
        m = json.loads(files.read_text(d / "meta.json"))
        return m if isinstance(m, dict) and {"root", "path", "at", "after"} <= m.keys() else None
    except (OSError, ValueError):
        return None


def _kept(root: str) -> list[dict]:
    """What was put back here and can be undone, newest first."""
    l = [(d.name, m) for d in KEPT.glob("back-*") if (m := _meta(d)) and m["root"] == root] if KEPT.is_dir() else []
    return [{"id": i, "path": m["path"], "at": m["at"]} for i, m in sorted(l, key=lambda x: -x[1]["at"])[:20]]


def _tidy() -> None:
    for d in KEPT.glob("back-*"):
        try:
            if time.time() - d.stat().st_mtime > DAYS * 86400:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def back(q: dict, path: str, mark: str, cfg: Config) -> dict:
    """One file as in the last commit; a new one goes. What it was is kept for a month."""
    root = _root(_place(q, cfg)["cwd"])
    if not root:
        raise OpError(NO_GIT)
    with _writing:
        if why := _blocked(root):
            raise OpError(why)
        if not _head(root):
            raise OpError("The project has no commit yet")
        f = _find(root, path)
        if f["fixed"]:
            raise OpError(f"{path}: {f['fixed']}")
        full = _full(root, path)
        there = os.path.lexists(full)
        if there and os.lstat(full).st_size > KEEP_MAX:
            raise OpError("The file is too large to keep a copy of it. Do it at the computer")
        KEPT.mkdir(parents=True, exist_ok=True)
        if not system.WINDOWS:
            os.chmod(KEPT, 0o700)
        _tidy()
        d = KEPT / f"back-{secrets.token_hex(6)}"
        d.mkdir()
        began = False
        try:
            if there:
                shutil.copy2(full, d / "file", follow_symlinks=False)
            staged = _need(root, "ls-files", "-s", "-z", "--", path)
            meta = {"root": root, "path": path, "at": time.time(), "there": there, "index": staged, "after": ""}
            files.write_text(d / "meta.json", json.dumps(meta))
            if _mark(root, path) != mark:              # after the copy: this is what you saw, and what is kept
                raise OpError(f"{path} was {MOVED}")
            began = True
            if f["kind"] == "new":
                _need(root, "rm", "-q", "-f", "--cached", "--ignore-unmatch", "--", path)
                files.unlink(Path(full))
            else:
                _need(root, "checkout", "-q", "HEAD", "--", path, timeout=60)
            meta["after"] = _mark(root, path)
            files.write_text(d / "meta.json", json.dumps(meta))
        except (OSError, OpError) as e:
            if not began or _mark(root, path) == mark:      # nothing happened to it
                shutil.rmtree(d, ignore_errors=True)
            raise e if isinstance(e, OpError) else OpError(f"{path} could not be put back: {e.strerror or e}")
        tasks.recount(root)
    return {"message": f"{Path(path).name} is gone" if f["kind"] == "new" else f"{Path(path).name} is as in the last commit", "id": d.name}


def undo(kid: str) -> str:
    """The file as it was before it was put back."""
    if not isinstance(kid, str) or not _KEPT.fullmatch(kid):
        raise ValueError("id")
    d = KEPT / kid
    with _writing:
        m = _meta(d)
        if not m:
            raise OpError("That is undone already, or longer ago than a month")
        root, path = m["root"], m["path"]
        if not os.path.isdir(root):
            raise OpError("That project is gone")
        full = _full(root, path)
        if _mark(root, path) != m["after"]:
            raise OpError(f"{path} was changed again since then. What it was before is kept at the computer: {d / 'file'}")
        try:
            if m["there"]:
                os.makedirs(os.path.dirname(full), exist_ok=True)
                tmp = f"{full}.claude-lock-{secrets.token_hex(3)}"
                shutil.copy2(d / "file", tmp, follow_symlinks=False)
                files.replace(Path(tmp), Path(full))
            else:
                files.unlink(Path(full))
        except OSError as e:
            raise OpError(f"{path} could not be brought back: {e.strerror or e}. It is kept at the computer: {d / 'file'}")
        if m["index"]:
            _git(root, "update-index", "-z", "--index-info", input=m["index"])
        else:
            _git(root, "update-index", "--force-remove", "--", path)
        shutil.rmtree(d, ignore_errors=True)
        tasks.recount(root)
    return f"{Path(path).name} is as it was before"
