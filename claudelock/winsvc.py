"""Background services on Windows: what systemd user units are on Linux.

Each service is a scheduled task that starts at sign-in, without administrator rights and without a
window. The task runs a small supervisor (this file) that keeps the real program going, writes its output
to a log file and notes its PID, so the UIs can see at once whether it runs."""
from __future__ import annotations

import getpass
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from xml.sax.saxutils import escape

import psutil

if __name__ == "__main__":                 # custom folders of the user who set this up; before config reads them
    for _a, _b in zip(sys.argv, sys.argv[1:]):
        if _a == "--env":
            os.environ.setdefault(*_b.split("=", 1))

from . import files, system, winapi, winproc  # noqa: E402
from .config import STATE_DIR  # noqa: E402

DIR = STATE_DIR / "services"
SCHTASKS = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / r"System32\schtasks.exe")

# name → (task title, command, seconds before a restart, log file, description)
UNITS = {
    "claude-lock.service": ("watchdog", "watch", 2, "watchdog.log",
                            "Claude Lock watchdog: freezes or ends Claude sessions when the locked route is down"),
    "claude-lock-bot.service": ("telegram", "bot", 10, "bot.log", "Claude Lock Telegram bot: answers /cl commands"),
    "claude-lock-api.service": ("phone", "serve", 5, "api.log", "Claude Lock API for the phone app"),
}


def task_name(name: str) -> str:
    user = re.sub(r"[^\w.-]", "_", getpass.getuser())
    return f"Claude Lock {UNITS[name][0]} ({user})"


def log_file(name: str) -> Path:
    return STATE_DIR / UNITS[name][3]


def _args(name: str) -> str:
    env = [x for k in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR") if os.environ.get(k)
           for x in ("--env", f"{k}={os.environ[k]}")]
    return subprocess.list2cmdline(["-I", "-m", "claudelock.winsvc", name, *env])


def _xml(name: str) -> str:
    sid = _sid()
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{escape(UNITS[name][4])}</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{sid}</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{sid}</UserId><LogonType>InteractiveToken</LogonType>
    <RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>Parallel</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand><Enabled>true</Enabled><Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle><WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>5</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(system.python(window=True))}</Command>
    <Arguments>{escape(_args(name))}</Arguments></Exec></Actions>
</Task>
"""


def _sid() -> str:
    import ctypes
    from ctypes import wintypes as W
    tok, n = W.HANDLE(), W.DWORD()
    if not winapi._OpenProcessToken(W.HANDLE(-1), 0x0008, ctypes.byref(tok)):
        raise system.OpError("Cannot read the Windows user")
    try:
        winapi._GetTokenInformation(tok, 1, None, 0, ctypes.byref(n))              # TokenUser
        buf = ctypes.create_string_buffer(n.value)
        if not winapi._GetTokenInformation(tok, 1, buf, n, ctypes.byref(n)):
            raise system.OpError("Cannot read the Windows user")
        s = W.LPWSTR()
        conv = winapi._sig(winapi.advapi32.ConvertSidToStringSidW, W.BOOL, ctypes.c_void_p, ctypes.POINTER(W.LPWSTR))
        conv(ctypes.c_void_p.from_buffer(buf), ctypes.byref(s))
        sid = s.value
        winapi._sig(winapi.kernel32.LocalFree, ctypes.c_void_p, ctypes.c_void_p)(ctypes.cast(s, ctypes.c_void_p))
        return sid
    finally:
        winapi.CloseHandle(tok)


# ---------- systemctl's verbs ----------
def _done(ok: bool = True, err: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["svc"], 0 if ok else 1, "", err)


def svc(*args: str) -> subprocess.CompletedProcess:
    opts = {a for a in args if a.startswith("-")}
    verb, *names = [a for a in args if not a.startswith("-")]
    if verb == "daemon-reload":
        return _done()
    res = _done()
    for n in names:
        if n not in UNITS:
            return _done(False, f"unknown service {n}")
        if verb == "is-active":
            res = _done(active(n))
        elif verb == "is-enabled":
            res = _done(enabled(n))
        elif verb == "enable":
            res = _register(n)
            if res.returncode == 0 and "--now" in opts:
                res = _start(n)
        elif verb == "disable":
            if "--now" in opts:
                _stop(n)
            res = _unregister(n)
        elif verb == "start":
            res = _start(n)
        elif verb == "stop":
            res = _done(_stop(n), "it did not stop")
        elif verb == "restart":
            _stop(n)
            res = _start(n)
        else:
            return _done(False, f"unknown verb {verb}")
        if res.returncode:
            if verb in ("enable", "start", "restart"):     # silent failure would look like protection
                raise system.OpError(f"Could not start the {UNITS[n][0]} service: {res.stderr.strip()}")
            return res
    return res


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    r = subprocess.run([SCHTASKS, *args], capture_output=True, text=True, encoding="oem", errors="replace", timeout=30,
                       stdin=subprocess.DEVNULL, creationflags=0x08000000)
    r.stderr = (r.stderr or r.stdout).strip() if r.returncode else ""
    return r


_enabled: dict[str, tuple[float, bool]] = {}


def enabled(name: str) -> bool:
    hit = _enabled.get(name)
    if not hit or time.monotonic() - hit[0] > 30:
        hit = _enabled[name] = (time.monotonic(), _schtasks("/Query", "/TN", task_name(name)).returncode == 0)
    return hit[1]


def _command(name: str) -> str:
    return f"{system.python(window=True)} {_args(name)}"


def _register(name: str) -> subprocess.CompletedProcess:
    DIR.mkdir(parents=True, exist_ok=True)
    _enabled.pop(name, None)
    x = DIR / f"{name}.xml"
    x.write_text(_xml(name), encoding="utf-16")
    try:
        r = _schtasks("/Create", "/TN", task_name(name), "/XML", str(x), "/F")
    finally:
        files.unlink(x)
    if r.returncode == 0:
        files.write_text(DIR / f"{name}.cmd", _command(name))
    return r


def _unregister(name: str) -> subprocess.CompletedProcess:
    _enabled.pop(name, None)
    files.unlink(DIR / f"{name}.cmd")
    if _schtasks("/Query", "/TN", task_name(name)).returncode:
        return _done()
    return _schtasks("/Delete", "/TN", task_name(name), "/F")


def refresh(name: str) -> bool:
    """After an update: point an enabled task at the current install. True when it had to change."""
    if not enabled(name):
        return False
    try:
        same = files.read_text(DIR / f"{name}.cmd") == _command(name)
    except OSError:
        same = False
    if not same:
        r = _register(name)
        if r.returncode:
            raise system.OpError(f"Could not update the {UNITS[name][0]} task: {r.stderr}")
    return not same


# ---------- running state ----------
def _state(name: str) -> dict:
    try:
        return json.loads(files.read_text(DIR / f"{name}.json"))
    except (OSError, ValueError):
        return {}


def _ours(d: dict, key: str) -> psutil.Process | None:
    """The process we noted, unless its PID now belongs to something else."""
    try:
        p = psutil.Process(d[key])
        return p if abs(p.create_time() - d[key + "_t"]) < 1 else None
    except (KeyError, TypeError, *winproc.GONE):
        return None


def active(name: str) -> bool:
    d = _state(name)
    return bool(_ours(d, "pid") and _ours(d, "child"))


def _start(name: str) -> subprocess.CompletedProcess:
    if active(name):
        return _done()
    r = _schtasks("/Run", "/TN", task_name(name))
    if r.returncode:
        return r
    for _ in range(100):
        if active(name):
            return _done()
        time.sleep(0.1)
    return _done(False, f"it did not come up; see {log_file(name)}")


def _stop(name: str) -> bool:
    for _ in range(3):                                 # once more if it was just restarting its child
        d = _state(name)
        ps = [p for p in (_ours(d, "pid"), _ours(d, "child")) if p]     # the supervisor first
        if not ps:
            return True
        for p in ps:
            try:
                p.kill()
            except winproc.GONE:
                pass
        psutil.wait_procs(ps, timeout=5)
    return not active(name)


# ---------- the supervisor (what the task runs) ----------
def _note(name: str, child: subprocess.Popen | None) -> None:
    me = psutil.Process()
    d = {"pid": me.pid, "pid_t": me.create_time()}
    if child:
        try:
            d.update(child=child.pid, child_t=psutil.Process(child.pid).create_time())
        except winproc.GONE:
            pass
    tmp = DIR / f"{name}.{me.pid}.tmp"
    files.write_text(tmp, json.dumps(d))
    files.replace(tmp, DIR / f"{name}.json")


def supervise(name: str) -> None:
    _title, verb, pause, _log, _d = UNITS[name]
    DIR.mkdir(parents=True, exist_ok=True)
    fd = os.open(DIR / f"{name}.lock", os.O_RDWR | os.O_CREAT)
    for i in range(50):                                # the one being replaced may take a moment to go
        try:
            system.lock_fd(fd)
            break
        except BlockingIOError:
            if i == 49:
                return
            time.sleep(0.1)
    log = log_file(name)
    env = dict(os.environ, CLAUDE_LOCK_NOPROMPT="1", CLAUDE_LOCK_SUPERVISOR=str(os.getpid()), PYTHONUNBUFFERED="1")
    while True:
        try:
            if log.exists() and log.stat().st_size > 2_000_000:
                files.replace(log, log.with_suffix(".old.log"))
        except OSError:
            pass
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} starting {verb}\n")
            f.flush()
            p = subprocess.Popen([system.python(), "-I", "-u", "-m", "claudelock.cli", verb], stdin=subprocess.DEVNULL,
                                 stdout=f, stderr=f, env=env, creationflags=0x08000000)
        _note(name, p)
        p.wait()
        _note(name, None)
        time.sleep(pause)


def follow_supervisor() -> None:
    """In the service itself: end when the supervisor is gone, so a stopped service never runs on."""
    pid = int(os.environ.pop("CLAUDE_LOCK_SUPERVISOR", 0) or 0)
    if not pid:
        return
    h = winapi.OpenProcess(0x00100000, False, pid)     # SYNCHRONIZE
    if not h:
        os._exit(0)

    def wait():
        winapi.WaitForSingleObject(h, 0xFFFFFFFF)
        os._exit(0)
    threading.Thread(target=wait, daemon=True).start()


# ---------- for install.ps1 ----------
def updated() -> int:
    """New code is in place: point the tasks at it, and restart what is running."""
    from . import config
    cfg = config.load() if config.CONFIG_FILE.exists() else None
    for name, (title, *_x) in UNITS.items():
        on = active(name)
        if refresh(name):
            print(f"> {title} task now runs this install")
        if not on:
            continue
        if title == "watchdog":
            check = system.proxy_check(cfg.proxy, cfg.check_url, 8) if cfg else None
            if not check or not check.ok:
                print("> the proxy is not answering right now: watchdog NOT restarted. "
                      "Sign out and in once it is live, or switch the lock off and on")
                continue
        svc("restart", name)
        print(f"> {title} restarted on the new code")
    return 0


def uninstall() -> int:
    from . import winadmin
    if active("claude-lock.service") or system.hosts_blocked() or winadmin.rule_text(winadmin.KS_RULE):
        print("x the lock is still on: run 'claude-lock off' first")
        return 1
    svc("disable", "--now", *UNITS)
    from . import config, learn, tokens
    for name, mod, drop in (("token saver", tokens, tokens.forget), ("learning", learn, learn.cleanup)):
        try:
            if msg := drop(config.load().claude_settings):
                print(f"> {msg}")
        except system.OpError as e:
            print(f"x {name}: {e} (run 'claude plugin uninstall {mod.ID}' yourself)")
    try:
        from . import remote
        if msg := remote.forget():
            print(f"> {msg}")
    except system.OpError as e:
        print(f"x session control: {e}. Remove the hooks that name remote_hook.py yourself")
    if note := system.phone_port(0, False):
        print(f"> note{note}")
    return 0


def tag_shortcut(path: str) -> int:
    """Write our app id into the Start menu shortcut (what the taskbar and notifications go by)."""
    import ctypes
    from ctypes import wintypes as W
    from uuid import UUID

    from .winsys import AUMID
    ole, shell = ctypes.OleDLL("ole32"), ctypes.OleDLL("shell32")

    class Key(ctypes.Structure):
        _fields_ = [("fmt", ctypes.c_byte * 16), ("pid", W.DWORD)]

    class Variant(ctypes.Structure):
        _fields_ = [("vt", W.USHORT), ("r", W.USHORT * 3), ("text", ctypes.c_wchar_p), ("pad", ctypes.c_void_p)]
    iid = (ctypes.c_byte * 16).from_buffer_copy(UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le)       # IPropertyStore
    key = Key((ctypes.c_byte * 16).from_buffer_copy(UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le), 5)     # AppUserModel.ID
    ole.CoInitialize(None)
    store = ctypes.c_void_p()
    shell.SHGetPropertyStoreFromParsingName(ctypes.c_wchar_p(path), None, 2, iid, ctypes.byref(store))        # read and write
    table = ctypes.cast(ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))

    def call(i, *types):
        return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[i])
    call(6, ctypes.POINTER(Key), ctypes.POINTER(Variant))(store, key, Variant(vt=31, text=AUMID))      # SetValue, VT_LPWSTR
    call(7)(store)                                     # Commit
    ctypes.WINFUNCTYPE(W.ULONG, ctypes.c_void_p)(table[2])(store)
    return 0


if __name__ == "__main__":
    if sys.argv[1] in ("--updated", "--uninstall", "--shortcut"):
        sys.exit({"--updated": updated, "--uninstall": uninstall,
                  "--shortcut": lambda: tag_shortcut(sys.argv[2])}[sys.argv[1]]())
    supervise(sys.argv[1])
