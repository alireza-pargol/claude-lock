"""Throne on Windows: where it is, where its database is, and stopping and starting it cleanly."""
from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import system, winapi, winproc

LOCAL = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
USER_DATA = LOCAL / "Throne"                      # Throne's own fallback folder (and its -appdata one)


@dataclass
class Found:
    exe: Path
    db: Path
    args: list[str] = field(default_factory=list)


_cache: dict[str, tuple[float, Found]] = {}


def _registry() -> list[Path]:
    import winreg
    res = []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(root, r"Software\Throne", 0, winreg.KEY_READ | view) as k:
                    res.append(Path(str(winreg.QueryValueEx(k, "InstallPath")[0])))
            except OSError:
                pass
    return res


def _pinned_to_user_data(exe_dir: Path) -> bool:
    """Throne marks its user folder when it could not write next to its program."""
    try:
        text = (USER_DATA / "config/.install-dir-unwritable").read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return False
    return os.path.normcase(os.path.normpath(text)) == os.path.normcase(os.path.normpath(exe_dir))


def data_dir(exe_dir: Path, args: list[str]) -> Path:
    if "-appdata" in args:
        nxt = args[args.index("-appdata") + 1:][:1]
        return exe_dir / nxt[0] if nxt and not nxt[0].startswith("-") else USER_DATA
    if _pinned_to_user_data(exe_dir):
        return USER_DATA
    if not (exe_dir / "config/throne.db").exists() and (USER_DATA / "config/throne.db").exists():
        return USER_DATA
    return exe_dir


def find(configured: str = "") -> Found:
    """The running Throne first (that is the one in use), then the configured folder, then the installer's."""
    hit = _cache.get(configured)
    if hit and time.monotonic() - hit[0] < 10 and hit[1].db.exists():
        return hit[1]
    options: list[tuple[Path, list[str]]] = []
    if configured:
        options.append((Path(os.path.expandvars(os.path.expanduser(configured))), []))
    for p in winproc.throne():
        try:
            options.append((Path(p.exe()).parent, winproc.throne_args(p)))
        except winproc.GONE:
            pass
    pf = [Path(os.environ[k]) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)") if os.environ.get(k)]
    for d in [*_registry(), USER_DATA, LOCAL / "Programs/Throne", *(p / "Throne" for p in pf),
              Path.home() / "scoop/apps/throne/current"]:
        options.append((d, []))
    res = None
    for d, args in options:
        if not (d / "Throne.exe").exists():
            continue
        f = Found(d / "Throne.exe", data_dir(d, args) / "config/throne.db", args)
        if res is None or (not res.db.exists() and f.db.exists()):
            res = f
    res = res or Found(USER_DATA / "Throne.exe", USER_DATA / "config/throne.db")
    _cache[configured] = (time.monotonic(), res)
    return res


def setting(db: Path, key: str) -> str | None:
    try:
        c = sqlite3.connect(f"{db.absolute().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            r = c.execute("select value from settings where key=?", (key,)).fetchone()
        finally:
            c.close()
        return r[0] if r else None
    except (sqlite3.Error, OSError):
        return None


def proxy_url(db: Path) -> str | None:
    """Throne's mixed inbound as the user set it, for a first config."""
    port = setting(db, "inbound_socks_port")
    if port and port.isdigit() and setting(db, "random_inbound_port") != "true":
        return f"http://127.0.0.1:{port}"
    return None


class WindowsProcess:
    """The process half of throne.Throne; the database half is the same everywhere."""

    def __init__(self, cfg):
        super().__init__(cfg)
        self._stopped: list[tuple[str, list[str]]] = []
        self._by_admin = False
        self._was_live = False

    @staticmethod
    def running() -> bool:
        return bool(winproc.throne())

    @staticmethod
    def core_running() -> bool:
        return bool(winproc.throne("thronecore.exe"))

    @staticmethod
    def _needs_admin() -> bool:
        """Only a program with the same rights may close Throne while it runs as administrator (TUN mode)."""
        return not winapi.elevated() and any(winapi.elevated(p.pid) for p in winproc.throne())

    def can_restart(self) -> None:
        if not self._needs_admin():
            return
        ok, msg = system.admin.call("ping")
        if not ok:
            raise system.OpError(f"Throne runs as administrator, so restarting it needs your permission: {msg}")

    def stop(self) -> None:
        self._was_live = system.port_listening(self.cfg.proxy_port)
        self._by_admin = self._needs_admin()
        if self._by_admin:
            ok, msg = system.admin.call("throne_stop")
            if not ok:
                raise system.OpError(f"Stopping Throne failed: {msg}")
        else:
            self._stopped = winproc.throne_commands()
            winproc.throne_stop()
        if self.running():
            raise system.OpError("Throne did not stop")

    def _remember_profile(self) -> None:
        """Throne reconnects after a start only when it remembers its last profile. The proxy was up before
        we stopped it, so it must be up again: turn that option on."""
        if not self._was_live:
            return
        with self._rw() as c:
            row = dict(c.execute("select key, value from settings where key in ('remember_enable', 'remember_id')"))
            if row.get("remember_enable") != "true" and int(row.get("remember_id") or -1) >= 0:
                c.execute("insert into settings (key, value) values ('remember_enable', 'true') "
                          "on conflict(key) do update set value='true'")

    def start(self) -> None:
        if not self.running():
            try:
                self._remember_profile()
            except (sqlite3.Error, ValueError):
                pass
            if self._by_admin:
                self._by_admin = False
                ok, msg = system.admin.call("throne_start")
                if not ok:
                    raise system.OpError(f"Starting Throne again failed: {msg}. Start it by hand.")
            elif self._stopped:
                exe, args = self._stopped[0]
                self._stopped = []
                winproc.throne_start(exe, args)
            else:
                f = find(self.cfg.throne_dir)
                if not f.exe.exists():
                    raise system.OpError(f"Throne not found at {f.exe}: set throne_dir in the config")
                try:
                    winproc.throne_start(str(f.exe), f.args)
                except OSError as e:
                    raise system.OpError(f"Throne could not start: {e.strerror or e}")
        for _ in range(160):
            if system.port_listening(self.cfg.proxy_port):
                return
            time.sleep(0.25)
        raise system.OpError(f"Throne started but port {self.cfg.proxy_port} did not open within 40 s. "
                             "Is a profile running in it?")
