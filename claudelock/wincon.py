"""Resumed Claude sessions on Windows, and the approval prompts they wait at.

Linux keeps them in tmux; Windows has no tmux, but every console window can be read and typed into by a
program of the same user. A resumed session runs under `claude-lock hosted`, in your own terminal. Only
those windows are ever read, never the ones you opened yourself."""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes as W
from pathlib import Path

from . import files, system
from .config import STATE_DIR

DIR = STATE_DIR / "hosted"
NEW_CONSOLE = 0x00000010


# ---------- opening a session ----------
def launch(name: str, argv: list[str], cwd: str, title: str, mode: str) -> str:
    """Open argv in a new terminal window; returns where, for the message."""
    from . import winproc
    DIR.mkdir(parents=True, exist_ok=True)
    spec = DIR / f"{name}.json"
    files.write_text(spec, json.dumps({"argv": argv, "cwd": cwd, "title": title, "at": time.time()}, ensure_ascii=False))
    cmd = [*system.self_cmd(), "hosted", str(spec)]
    wt = _wt() if mode == "wt" else None
    if mode == "wt" and not wt:
        raise system.OpError("Windows Terminal is not installed (set resume_in = \"auto\")")
    if wt:                                             # ; separates commands for wt
        cmd = [wt, "-w", "0", "new-tab", "--title", title.replace(";", ","), "-d", cwd.replace(";", "\\;"),
               *(a.replace(";", "\\;") for a in cmd)]
    if mode == "console":                              # the classic window, whatever the default terminal is
        cmd = [str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / r"System32\conhost.exe"), *cmd]
    try:
        winproc.popen_detached(cmd, flags=NEW_CONSOLE, cwd=cwd, env=system.child_env(), stdin=None, stdout=None,
                               stderr=None)
    except OSError as e:
        files.unlink(spec)
        raise system.OpError(f"Could not open a terminal: {e.strerror or e}")
    return "a Windows Terminal tab" if wt else "a new terminal"


def _wt() -> str | None:
    import shutil
    p = Path(os.environ.get("LOCALAPPDATA", "")) / r"Microsoft\WindowsApps\wt.exe"
    return str(p) if os.path.lexists(p) else shutil.which("wt")


def _shell() -> list[str]:
    import shutil
    return [shutil.which("pwsh") or shutil.which("powershell") or os.environ.get("COMSPEC", "cmd.exe")]


def host(spec: str) -> None:
    """The body of `claude-lock hosted`: Claude in this window, then a shell that stays open."""
    path = Path(spec)
    d = json.loads(files.read_text(path))
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.SetConsoleTitleW(d["title"])
    k.SetConsoleCtrlHandler(None, True)                # Ctrl+C is for Claude and the shell, not for us
    k.SetConsoleOutputCP(65001)
    try:
        # the flag above is inherited; CREATE_NEW_PROCESS_GROUP is not used, so Claude gets Ctrl+C as usual
        k.SetConsoleCtrlHandler(None, False)
        p = subprocess.Popen(d["argv"], cwd=d["cwd"])
        k.SetConsoleCtrlHandler(None, True)
        from . import winproc
        d.update(pid=p.pid, started=winproc.psutil.Process(p.pid).create_time(), host=os.getpid())
        files.write_text(path, json.dumps(d, ensure_ascii=False))
        p.wait()
        _reset_screen()
        print("\n[claude-lock] Claude exited. This shell stays open.\n", flush=True)
    except Exception as e:                             # noqa: BLE001  (the window must stay readable)
        print(f"\n[claude-lock] Claude did not start: {e}\n", flush=True)
    finally:
        files.unlink(path)
    k.SetConsoleCtrlHandler(None, False)
    subprocess.run(_shell(), cwd=d["cwd"])


def _reset_screen() -> None:
    """A killed program leaves its full-screen view, mouse mode and hidden cursor behind."""
    if sys.stdout and sys.stdout.isatty():
        sys.stdout.write("\x1b[?1049l\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?2004l\x1b[?1004l\x1b[?25h\x1b[0m")
        sys.stdout.flush()


# ---------- reading and answering ----------
def _alive() -> dict[str, dict]:
    """Our open sessions: name → its note, with the process checked."""
    from . import winproc
    res = {}
    for f in DIR.glob("claude-*.json"):
        try:
            d = json.loads(files.read_text(f))
            if d.get("pid"):
                if abs(winproc.psutil.Process(d["pid"]).create_time() - d["started"]) < 1:
                    res[f.stem] = d
                    continue
                files.unlink(f)
            elif time.time() - d.get("at", 0) > 120:   # its window never came up
                files.unlink(f)
        except winproc.GONE:
            files.unlink(f)
        except ValueError:
            pass
    return res


def names() -> list[str]:
    return sorted(_alive())


def screens() -> dict[str, str]:
    """The visible text of every session we opened."""
    live = _alive()
    if not live:
        return {}
    r = system.run([*_me(), "read", *(str(d["pid"]) for d in live.values())], 10)
    try:
        got = json.loads(r.stdout)
    except ValueError:
        return {}
    return {n: got[str(d["pid"])] for n, d in live.items() if got.get(str(d["pid"]))}


def press(name: str, key: str) -> None:
    d = _alive().get(name)
    if not d:
        raise system.OpError("No such session waiting for an answer")
    r = system.run([*_me(), "press", str(d["pid"]), key], 10)
    if r.returncode or r.stdout.strip() != "ok":
        raise system.OpError(f"Could not type into the session: {(r.stderr or r.stdout).strip() or 'no answer'}")


def _me() -> list[str]:
    return [system.python(), "-I", "-m", "claudelock.wincon"]


# ---------- the short-lived process that borrows a console ----------
class _Coord(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class _Info(ctypes.Structure):
    _fields_ = [("size", _Coord), ("cursor", _Coord), ("attr", W.WORD), ("left", ctypes.c_short), ("top", ctypes.c_short),
                ("right", ctypes.c_short), ("bottom", ctypes.c_short), ("max", _Coord)]


class _Key(ctypes.Structure):
    _fields_ = [("down", W.BOOL), ("repeat", W.WORD), ("vk", W.WORD), ("scan", W.WORD), ("char", ctypes.c_wchar),
                ("state", W.DWORD)]


class _Input(ctypes.Structure):
    _fields_ = [("type", W.WORD), ("key", _Key)]


def _open(k, name: str):
    k.CreateFileW.restype = W.HANDLE
    k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
    h = k.CreateFileW(name, 0xC0000000, 3, None, 3, 0, None)
    if h in (None, ctypes.c_void_p(-1).value):
        raise OSError(f"{name}: error {ctypes.get_last_error()}")
    return W.HANDLE(h)


def _read(k) -> str:
    h = _open(k, "CONOUT$")
    try:
        i = _Info()
        if not k.GetConsoleScreenBufferInfo(h, ctypes.byref(i)):
            raise OSError(f"no screen: error {ctypes.get_last_error()}")
        k.ReadConsoleOutputCharacterW.argtypes = [W.HANDLE, W.LPWSTR, W.DWORD, _Coord, ctypes.POINTER(W.DWORD)]
        out, n = [], W.DWORD()
        for y in range(max(0, i.bottom - 59), i.bottom + 1):
            buf = ctypes.create_unicode_buffer(i.size.X + 1)
            if k.ReadConsoleOutputCharacterW(h, buf, i.size.X, _Coord(0, y), ctypes.byref(n)):
                out.append(buf.value.rstrip())
        return "\n".join(out)
    finally:
        k.CloseHandle(h)


def _press(k, key: str) -> None:
    vk, scan, ch = {"Enter": (0x0D, 0x1C, "\r"), "Escape": (0x1B, 0x01, "\x1b")}[key]
    h = _open(k, "CONIN$")
    try:
        ev = (_Input * 2)(*(_Input(1, _Key(down, 1, vk, scan, ch, 0)) for down in (True, False)))
        n = W.DWORD()
        if not k.WriteConsoleInputW(h, ev, 2, ctypes.byref(n)) or n.value != 2:
            raise OSError(f"no keyboard: error {ctypes.get_last_error()}")
    finally:
        k.CloseHandle(h)


def main(argv: list[str]) -> int:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")  # the pipe to our caller: attaching must not replace it
    k.SetConsoleCtrlHandler(None, True)
    k.FreeConsole()
    if argv[0] == "press":
        pids, res = [argv[1]], ""
    else:
        pids, res = argv[1:], {}
    for pid in pids:
        try:
            if not k.AttachConsole(int(pid)):
                raise OSError(f"the session's window is gone (error {ctypes.get_last_error()})")
            try:
                if argv[0] == "press":
                    _press(k, argv[2])
                    res = "ok"
                else:
                    res[pid] = _read(k)
            finally:
                k.FreeConsole()
        except OSError as e:
            if argv[0] == "press":
                res = str(e)
    out.write(res if isinstance(res, str) else json.dumps(res))
    out.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
