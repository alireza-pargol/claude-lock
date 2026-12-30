"""Processes on Windows: finding Claude and Throne, freezing, thawing and ending them."""
from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

import psutil

from . import winapi

HOME = Path.home()
DETACHED = 0x00000008 | 0x00000200            # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
BREAKAWAY = 0x01000000
GONE = (psutil.Error, OSError)

# Where Claude Code's own program lives. The desktop app (WindowsApps\Claude_…\app\claude.exe) is
# Electron, not Claude Code: it never matches, only the Claude Code it runs inside does.
_CLAUDE = re.compile(
    r"\\\.local\\bin\\claude\.exe[^\\]*$"
    r"|\\\.local\\share\\claude\\versions\\"
    r"|\\anthropic\.claude-code-[^\\]*\\resources\\native-binary\\claude\.exe$"
    r"|\\claude-code\\[^\\]+\\(?:[^\\]+\\)?claude\.exe[^\\]*$"
    r"|\\winget\\packages\\anthropic\.claudecode[^\\]*\\(?:.*\\)?claude\.exe[^\\]*$"
    r"|\\@anthropic-ai\\claude-code[^\\]*\\(?:.*\\)?claude\.exe[^\\]*$", re.I)


def is_claude(exe: str) -> bool:
    return bool(_CLAUDE.search(exe)) and "\\windowsapps\\claude_" not in exe.lower()


def filetime(created: float) -> int:
    """A process start time as Claude Code writes it: 100 ns steps since 1601."""
    return int(created * 10_000_000) + 116_444_736_000_000_000


def same_process(pid: int, proc_start: str | None) -> bool:
    """The process is alive and is the one that wrote proc_start (Windows reuses PIDs quickly)."""
    try:
        created = psutil.Process(pid).create_time()
    except GONE:
        return False
    try:
        return abs(filetime(created) - int(proc_start)) < 20_000_000 if proc_start else True
    except ValueError:
        return True


def claude_pids(session_files: list[tuple[int, str | None]]) -> list[int]:
    """Native Claude Code processes, plus the npm ones (node) that have a live session file."""
    me, res = os.getpid(), []
    for p in psutil.process_iter(["name"]):
        if p.pid == me or not (p.info["name"] or "").lower().startswith("claude"):
            continue
        try:
            if is_claude(p.exe()):
                res.append(p.pid)
        except GONE:
            continue
    for pid, start in session_files:
        if pid in res or pid == me or not start or not same_process(pid, start):
            continue
        try:
            if psutil.Process(pid).name().lower() in ("node.exe", "bun.exe"):
                res.append(pid)
        except GONE:
            continue
    return res


# ---------- freeze, thaw, end ----------
def state(pid: int) -> str:
    try:
        return "T" if psutil.Process(pid).status() == psutil.STATUS_STOPPED else "S"
    except GONE:
        return ""


def suspend(pid: int) -> None:
    """Windows stops the threads a moment after it was told to: come back when they stand still."""
    _os(lambda: psutil.Process(pid).suspend())
    end = time.monotonic() + 1
    while state(pid) == "S" and time.monotonic() < end:
        time.sleep(0.01)


def resume(pid: int) -> None:
    """Windows counts suspends: two programs that froze it at the same moment need two resumes."""
    for _ in range(50):
        _os(lambda: psutil.Process(pid).resume())
        if state(pid) != "T":
            return


def _os(fn):
    try:
        return fn()
    except psutil.Error as e:
        raise OSError(str(e)) from e


def _keep(claude: set[int]) -> set[int]:
    """Processes a killed session must not take along: us, other Claude sessions, programs with a window."""
    keep = {os.getpid(), *claude}
    try:
        keep |= {p.pid for p in psutil.Process().parents()}
    except GONE:
        pass
    return keep


def end_tree(pid: int, claude: set[int]) -> None:
    """End a session with what it started (shells, MCP servers): Windows leaves children running otherwise.
    Other sessions started from it, and programs with their own window, stay."""
    root = _os(lambda: psutil.Process(pid))
    try:
        kids = root.children(recursive=True)
    except GONE:
        kids = []
    by_parent: dict[int, list] = {}
    for k in kids:
        try:
            by_parent.setdefault(k.ppid(), []).append(k)
        except GONE:
            pass
    stay = _keep(claude - {pid}) | {p for _h, p, vis in winapi.windows_of({k.pid for k in kids}) if vis}
    todo, queue = [], [pid]
    while queue:
        for k in by_parent.get(queue.pop(), []):
            if k.pid not in stay:
                todo.append(k)
                queue.append(k.pid)
    _os(root.kill)
    for k in todo:
        try:
            k.kill()
        except GONE:
            pass


# ---------- Throne ----------
def throne(name: str = "throne.exe") -> list[psutil.Process]:
    """This user session's Throne processes (another signed-in user's Throne is not ours)."""
    res = []
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() == name and _session(p.pid) in (_session(os.getpid()), None, 0):
            res.append(p)
    return res


def _session(pid: int) -> int | None:
    import ctypes
    s = ctypes.c_uint32()
    return s.value if winapi.kernel32.ProcessIdToSessionId(pid, ctypes.byref(s)) else None


def throne_args(p: psutil.Process) -> list[str]:
    """Its command line without the leftovers of Throne's own restarts."""
    try:
        args = p.cmdline()[1:]
    except GONE:
        return []
    args = [a for a in args if not a.startswith("-wait_pid") and a != "-tray"]
    i = args.index("-appdata") + 1 if "-appdata" in args else 0
    if 0 < i < len(args) and not args[i].startswith("-") and not os.path.isabs(args[i]):
        try:                                           # relative to where it was started; it works in <that>\config now
            here = Path(p.cwd())
            if (here / "throne.db").exists():
                args[i] = str(here.parent)
        except GONE:
            pass
    return args


def throne_commands() -> list[tuple[str, list[str]]]:
    """[(program, arguments)] that start the running Throne again."""
    found = []
    for p in throne():
        try:
            exe, args = p.exe(), throne_args(p)
        except GONE:
            continue
        if not any(vis for _h, _p, vis in winapi.windows_of({p.pid})):
            args.append("-tray")                       # it sat in the tray: do not pop its window up
        found.append((exe, args))
    return found


def throne_stop() -> None:
    """Ask Throne to quit the way Windows does at sign-out, so it saves its state; force only what is left."""
    main = throne()
    dirs = set()
    for p in main:
        try:
            dirs.add(str(Path(p.exe()).parent).lower())
        except GONE:
            pass
    for hwnd, _pid, _vis in winapi.windows_of({p.pid for p in main}):
        winapi.end_session(hwnd)
        if not any(p.is_running() for p in main):
            break
    _gone, left = psutil.wait_procs(main, timeout=10)
    for p in left:
        _os(p.kill)
    psutil.wait_procs(left, timeout=5)

    def cores():
        res = []
        for p in throne("thronecore.exe"):
            try:
                exe = p.exe().lower()
            except GONE:
                exe = ""
            # the elevated copy of the core lives in Program Files\Throne Core
            if not exe or str(Path(exe).parent) in dirs or "\\throne core\\" in exe:
                res.append(p)
        return res
    _gone, left = psutil.wait_procs(cores(), timeout=10)
    for p in cores():
        try:
            p.kill()
        except GONE:
            pass
    psutil.wait_procs(left, timeout=5)


def throne_start(exe: str, args: list[str]) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_LOCK_")}
    popen_detached([exe, *args], cwd=str(Path(exe).parent), env=env)


def popen_detached(cmd: list[str], flags: int = DETACHED, **kw) -> subprocess.Popen:
    """Start a program that outlives us, also when we run inside a job that ends its children."""
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, **kw}
    try:
        return subprocess.Popen(cmd, creationflags=flags | BREAKAWAY, close_fds=True, **kw)
    except OSError:                                    # the job does not allow leaving it
        return subprocess.Popen(cmd, creationflags=flags, close_fds=True, **kw)


def wait_dead(pids: list[int], seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end and any(psutil.pid_exists(p) for p in pids):
        time.sleep(0.1)
