"""Everything the UIs can do, in one place. GUI, TUI and CLI all call this."""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config, system
from .config import STATE_DIR, Config
from .system import Link, OpError, ProxyCheck
from .throne import Profile, Throne

WIFI_STATE = STATE_DIR / "wifi-iface"          # exists = Wi-Fi lock on; holds the interface
MAINTENANCE = STATE_DIR / "maintenance"        # watchdog holds fire while this is fresh
OP_STATE = STATE_DIR / "op.json"               # the action running right now, for every UI
OP_LOCK = STATE_DIR / "op.lock"
EVENTS = STATE_DIR / "events.jsonl"
WATCHDOG_STATE = STATE_DIR / "watchdog.json"
SERVICE_FILE = Path.home() / ".config/systemd/user/claude-lock.service"

Progress = Callable[[str], None]


def _noop(_: str) -> None:
    pass


# ---------- events ----------
def event(kind: str, msg: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with EVENTS.open("a") as f:
        f.write(json.dumps({"t": time.time(), "kind": kind, "msg": msg}, ensure_ascii=False) + "\n")
    try:
        if EVENTS.stat().st_size > 200_000:
            lines = EVENTS.read_text().splitlines()[-500:]
            EVENTS.write_text("\n".join(lines) + "\n")
    except OSError:
        pass


def events(n: int = 50) -> list[dict]:
    try:
        lines = EVENTS.read_text().splitlines()[-n:]
    except OSError:
        return []
    res = []
    for ln in lines:
        try:
            res.append(json.loads(ln))
        except ValueError:
            pass
    return res[::-1]


# ---------- snapshot ----------
@dataclass
class Snapshot:
    at: float = field(default_factory=time.time)
    throne_installed: bool = False
    throne_running: bool = False
    route_profile: str = ""
    profile: Profile | None = None
    rule: bool = False
    hosts: bool = False
    env: bool = False
    watchdog_active: bool = False
    watchdog_enabled: bool = False
    wifi_lock: str | None = None            # interface, when the Wi-Fi lock is on
    wifi_bound_ok: bool = False             # the profile really carries the binding
    links: list[Link] = field(default_factory=list)
    default_iface: str | None = None
    claude_conns: dict[str, int] = field(default_factory=dict)
    sessions: list[dict] = field(default_factory=list)
    proxy: ProxyCheck | None = None
    busy: dict | None = None
    watchdog: dict | None = None            # the watchdog's last heartbeat

    def watchdog_view(self, interval: int) -> tuple[str, str]:
        """(level, text) for the watchdog line, from its heartbeat file."""
        if not self.watchdog_active:
            return ("off" if self.lock_state == "off" else "warn"), "not running"
        hb = self.watchdog or {}
        age = time.time() - hb.get("at", 0)
        if hb.get("paused") and age < interval * 4 + 10:
            return "busy", "holding fire while Throne restarts"
        if age > interval * 4 + 10:
            return "warn", "running, but no heartbeat for %ds" % int(age) if hb else "running (old version, no heartbeat)"
        if hb.get("down"):
            return "bad", "proxy down: killing Claude sessions"
        if not hb.get("ok"):
            return "warn", f"last check failed ({hb.get('fails', 0)}x)"
        return "ok", f"armed · checked {int(age)}s ago · every {interval}s"

    @property
    def lock_state(self) -> str:
        parts = [self.rule, self.hosts, self.env, self.watchdog_active]
        return "on" if all(parts) else "off" if not any(parts) else "partial"

    @property
    def wifi(self) -> Link | None:
        if self.wifi_lock:
            return next((l for l in self.links if l.iface == self.wifi_lock), None)
        return next((l for l in self.links if l.kind == "wifi"), None)

    def link(self, iface: str | None) -> Link | None:
        return next((l for l in self.links if l.iface == iface), None)

    @property
    def health(self) -> tuple[str, str, str]:
        """(level, title, detail) for the big status line. level: ok|warn|bad|off|busy"""
        if self.busy:
            return "busy", "Working…", self.busy.get("msg", "")
        if not self.throne_installed:
            return "off", "Throne not found", "Install Throne or set throne_db in the config"
        if self.lock_state == "off":
            if self.proxy and self.proxy.ok:
                return "off", "Unlocked", "Claude uses any route. Turn the lock on to pin it."
            return "off", "Unlocked", "Claude is not pinned to a profile"
        if self.lock_state == "partial":
            missing = [n for n, v in (("route rule", self.rule), ("hosts block", self.hosts),
                                      ("proxy env", self.env), ("watchdog", self.watchdog_active)) if not v]
            return "warn", "Partly locked", "Missing: " + ", ".join(missing) + ". Turn the lock off and on again."
        if self.wifi_lock:
            w = self.wifi
            if not w or not w.connected:
                return "bad", "Wi-Fi down", "Claude is locked to Wi-Fi, so it stays blocked until one connects"
        if not self.proxy:
            return "busy", "Checking…", ""
        if not self.proxy.ok:
            return "bad", "Proxy down", f"{self.proxy.error}. The watchdog kills Claude sessions."
        return "ok", "Locked & live", ""


def _op_busy() -> dict | None:
    try:
        d = json.loads(OP_STATE.read_text())
    except (OSError, ValueError):
        return None
    if not os.path.exists(f"/proc/{d.get('pid', 0)}") or time.time() - d.get("started", 0) > 600:
        return None
    return d


class Controller:
    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg or config.load()
        self.throne = Throne(self.cfg)
        STATE_DIR.mkdir(parents=True, exist_ok=True)

    # ---------- reading ----------
    def wifi_lock(self) -> str | None:
        try:
            return WIFI_STATE.read_text().strip() or None
        except OSError:
            return None

    def pinned_id(self) -> int:
        return self.throne.rule_profile_id() or self.cfg.profile_id

    def snapshot(self, check_proxy: bool = True) -> Snapshot:
        s = Snapshot()
        cfg, th = self.cfg, self.throne
        s.busy = _op_busy()
        s.throne_installed = th.installed
        s.throne_running = th.running()
        if th.installed:
            rid = th.rule_profile_id()
            s.rule = rid is not None
            s.profile = th.profile(rid or cfg.profile_id)
            try:
                s.route_profile = th.route_profile_name()
            except Exception:
                pass
        s.hosts = system.hosts_blocked()
        s.env = system.settings_proxy(Path(cfg.claude_settings)) == cfg.proxy
        s.watchdog_active = system.svc_active(cfg.service)
        s.watchdog_enabled = system.svc_enabled(cfg.service)
        s.wifi_lock = self.wifi_lock()
        s.wifi_bound_ok = bool(s.wifi_lock and s.profile and s.profile.bound == s.wifi_lock)
        s.links = system.links()
        s.default_iface = system.default_iface()
        if s.profile and s.profile.server:
            s.claude_conns = system.sockets_to(system.resolve(s.profile.server, cfg.proxy))
        s.sessions = system.claude_sessions()
        try:
            s.watchdog = json.loads(WATCHDOG_STATE.read_text())
        except (OSError, ValueError):
            s.watchdog = None
        if check_proxy:
            s.proxy = system.proxy_check(cfg.proxy, cfg.check_url)
        return s

    # ---------- action plumbing ----------
    @contextmanager
    def _op(self, name: str, progress: Progress):
        OP_LOCK.touch()
        fd = os.open(OP_LOCK, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            b = _op_busy()
            raise OpError(f"Another action is running: {b['msg'] if b else 'please wait'}")

        def report(msg: str) -> None:
            OP_STATE.write_text(json.dumps({"op": name, "msg": msg, "pid": os.getpid(), "started": time.time()}))
            progress(msg)

        try:
            report(name)
            yield report
        finally:
            OP_STATE.unlink(missing_ok=True)
            MAINTENANCE.unlink(missing_ok=True)
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _throne_cycle(self, report: Progress, tag: str, change: Callable[[], None]) -> None:
        """Stop Throne, change its database, start it again; the watchdog holds fire meanwhile."""
        if not self.throne.installed:
            raise OpError("Throne is not installed")
        MAINTENANCE.write_text(str(time.time()))
        self.throne.backup(tag, STATE_DIR)
        if self.throne.running():
            report("Stopping Throne…")
            self.throne.stop()
        report("Updating Throne's settings…")
        change()
        report("Starting Throne…")
        self.throne.start()
        report("Waiting for the proxy…")
        self._wait_proxy(30)

    def _wait_proxy(self, seconds: int) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            if system.proxy_check(self.cfg.proxy, self.cfg.check_url, 5).ok:
                return True
            time.sleep(1)
        return False

    def install_service(self) -> bool:
        """Write the watchdog unit for this install; True when it changed."""
        before = SERVICE_FILE.read_text() if SERVICE_FILE.exists() else ""
        self._install_service()
        return SERVICE_FILE.read_text() != before

    def _install_service(self) -> None:
        mine = Path(sys.executable).with_name("claude-lock")     # the venv's entry point: no PATH needed
        exe = str(mine) if mine.exists() else (shutil.which("claude-lock") or str(Path.home() / ".local/bin/claude-lock"))
        SERVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
        unit = ("[Unit]\nDescription=Claude Lock watchdog: kill Claude sessions when the locked proxy is down\n"
                "After=default.target\n\n[Service]\nType=simple\n"
                f"ExecStart={exe} watch\nRestart=always\nRestartSec=2\n\n"
                "[Install]\nWantedBy=default.target\n")
        if not SERVICE_FILE.exists() or SERVICE_FILE.read_text() != unit:
            SERVICE_FILE.write_text(unit)
            system.svc("daemon-reload")

    # ---------- actions ----------
    def lock_on(self, progress: Progress = _noop) -> str:
        cfg = self.cfg
        with self._op("Turning the lock on", progress) as report:
            if not self.throne.installed:
                raise OpError("Throne is not installed")
            settings = Path(cfg.claude_settings)
            if settings.exists() and not (STATE_DIR / "settings.json.before-lock").exists():
                shutil.copy(settings, STATE_DIR / "settings.json.before-lock")
            if self.throne.rule_profile_id() is None:
                wifi = self.wifi_lock()

                def change():
                    self.throne.rule_add(cfg.profile_id)
                    if wifi:
                        self.throne.bind(cfg.profile_id, wifi)
                self._throne_cycle(report, "lock", change)
            report("Pointing Claude at the proxy…")
            system.settings_env(settings, True, cfg.proxy, cfg.no_proxy)
            report("Blocking direct access in /etc/hosts…")
            system.hosts_block(cfg.hosts_names, STATE_DIR)
            report("Checking the proxy…")
            if not self._wait_proxy(30):
                raise OpError("The proxy does not work yet, so the watchdog was not started. "
                              "Fix the profile in Throne, then turn the lock on again.")
            report("Starting the watchdog…")
            self._install_service()
            system.svc("enable", "--now", cfg.service)
            p = self.throne.profile(self.pinned_id())
            msg = f"Locked to {p.name if p else self.pinned_id()}"
            event("lock", msg)
            return msg

    def lock_off(self, progress: Progress = _noop) -> str:
        with self._op("Turning the lock off", progress) as report:
            report("Stopping the watchdog…")
            system.svc("disable", "--now", self.cfg.service)
            report("Removing the /etc/hosts block…")
            system.hosts_unblock()
            report("Removing the proxy from Claude's settings…")
            system.settings_env(Path(self.cfg.claude_settings), False)
            if self.throne.installed and (self.throne.rule_profile_id() is not None or
                                          any(p.bound for p in self.throne.profiles())):
                def change():
                    self.throne.rule_remove()
                    self.throne.bind(None)
                if self.throne.running():
                    self._throne_cycle(report, "unlock", change)
                else:
                    change()
            WIFI_STATE.unlink(missing_ok=True)
            event("unlock", "Lock turned off")
            return "Unlocked: everything is back to normal"

    def wifi_on(self, progress: Progress = _noop) -> str:
        with self._op("Locking Claude to Wi-Fi", progress) as report:
            if self.throne.rule_profile_id() is None:
                raise OpError("Turn the Claude lock on first")
            iface = system.wifi_iface()
            if not iface:
                raise OpError("No Wi-Fi card found")
            pid = self.pinned_id()
            self._throne_cycle(report, "wifi", lambda: self.throne.bind(pid, iface))
            WIFI_STATE.write_text(iface)
            note = "" if system.iface_up(iface) else " (no Wi-Fi connected right now, so Claude stays blocked)"
            event("wifi", f"Claude locked to Wi-Fi {iface}{note}")
            return f"Claude only goes out over Wi-Fi {iface}{note}"

    def wifi_off(self, progress: Progress = _noop) -> str:
        with self._op("Releasing the Wi-Fi lock", progress) as report:
            self._throne_cycle(report, "wifi-off", lambda: self.throne.bind(None))
            WIFI_STATE.unlink(missing_ok=True)
            event("wifi", "Wi-Fi lock released")
            return "Claude uses the default connection again"

    def set_profile(self, pid: int, progress: Progress = _noop) -> str:
        p = self.throne.profile(pid)
        if not p:
            raise OpError(f"Profile {pid} does not exist in Throne")
        with self._op(f"Switching to {p.name}", progress) as report:
            old = self.pinned_id()
            self.cfg.profile_id = pid
            config.save(self.cfg)
            if self.throne.rule_profile_id() is not None:
                wifi = self.wifi_lock()

                def change():
                    self.throne.rule_add(pid)          # updates the existing rule
                    if wifi:
                        self.throne.bind(pid, wifi)
                self._throne_cycle(report, "profile", change)
                if self.cfg.service and system.svc_active(self.cfg.service):
                    system.svc("restart", self.cfg.service)
            event("profile", f"Profile {old} → {pid} ({p.name})")
            return f"Claude now uses {p.name}"

    def sync(self, progress: Progress = _noop) -> str:
        """Adopt the profile set in Throne's own window, and move the Wi-Fi binding with it."""
        rid = self.throne.rule_profile_id()
        if rid is None:
            raise OpError("The Claude rule is not in Throne (the lock is off)")
        p = self.throne.profile(rid)
        if not p:
            raise OpError(f"Throne's rule points to profile {rid}, which does not exist")
        changed = rid != self.cfg.profile_id
        self.cfg.profile_id = rid
        config.save(self.cfg)
        wifi = self.wifi_lock()
        if wifi and p.bound != wifi:
            with self._op("Moving the Wi-Fi lock", progress) as report:
                self._throne_cycle(report, "sync", lambda: self.throne.bind(rid, wifi))
            changed = True
        if changed:
            event("sync", f"Synced with Throne: {p.name}")
        return f"In sync: {p.name}" + ("" if changed else " (nothing to change)")

    def restart_throne(self, progress: Progress = _noop) -> str:
        with self._op("Restarting Throne", progress) as report:
            self._throne_cycle(report, "restart", lambda: None)
            event("throne", "Throne restarted")
            return "Throne restarted"

    def kill_sessions(self) -> str:
        n = system.kill_claude()
        if n:
            event("kill", f"Killed {n} Claude process(es) by hand")
        return f"Killed {n} Claude process(es)" if n else "No Claude sessions running"

    # ---------- watchdog ----------
    def watch(self, dry_run: bool = False) -> None:
        """dry_run: check and report, never kill (safe for testing)."""
        cfg = self.cfg
        fails, down = 0, False

        def label() -> str:
            p = self.throne.profile(self.pinned_id())
            return f"{p.id} ({p.name})" if p else str(self.pinned_id())

        print(f"[claude-lock] watchdog started{' (DRY RUN, never kills)' if dry_run else ''}: profile {label()} "
              f"via {cfg.proxy}, every {cfg.interval}s, kill after {cfg.fails_to_kill} fails", flush=True)
        hb = STATE_DIR / "watchdog-dry.json" if dry_run else WATCHDOG_STATE
        while True:
            try:
                m = MAINTENANCE.stat().st_mtime
                if time.time() - m < 180:
                    fails = 0
                    try:
                        hb.write_text(json.dumps({"at": time.time(), "ok": True, "paused": True,
                                                  "fails": 0, "down": False}))
                    except OSError:
                        pass
                    time.sleep(1)
                    continue
            except OSError:
                pass
            chk = system.proxy_check(cfg.proxy, cfg.check_url)
            if chk.ok:
                if down:
                    msg = f"Proxy is back ({label()}). Claude may be started again."
                    print(f"[claude-lock] {msg}", flush=True)
                    if not dry_run:
                        system.notify("Claude proxy is back", msg, urgent=False)
                        event("up", msg)
                elif dry_run:
                    print(f"[claude-lock] ok {chk.ms:.0f} ms", flush=True)
                fails, down = 0, False
            else:
                fails += 1
                if fails >= cfg.fails_to_kill:
                    if not down:
                        down = True
                        why = f"Throne profile {label()} or the internet is down ({chk.error})"
                        wifi = self.wifi_lock()
                        if wifi and not system.iface_up(wifi):
                            why = f"Wi-Fi {wifi} is down (Claude is locked to Wi-Fi)"
                        print(f"[claude-lock] proxy failed {fails}x: {why}: killing Claude", flush=True)
                        if not dry_run:
                            system.notify("Claude sessions killed", f"{why}. Claude stays blocked until it is back.")
                            event("down", why)
                    n = 0 if dry_run else system.kill_claude()
                    if n:
                        print(f"[claude-lock] killed {n} Claude process(es)", flush=True)
                        event("kill", f"Watchdog killed {n} Claude process(es)")
            try:
                hb.write_text(json.dumps({"at": time.time(), "ok": chk.ok, "ms": chk.ms,
                                                      "fails": fails, "down": down}))
            except OSError:
                pass
            time.sleep(cfg.interval)


def die(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(1)
