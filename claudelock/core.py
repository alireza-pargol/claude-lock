"""Everything the UIs can do, in one place. GUI, TUI and CLI all call this."""
from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import config, files, learn, remote, projects, review, routes, sessions, system, tailnet, tasks, telegram, tokens, usage
from .config import STATE_DIR, Config
from .sessions import Session
from .system import Link, OpError, ProxyCheck
from .throne import Profile, Throne

WIFI_STATE = STATE_DIR / "wifi-iface"          # legacy (Wi-Fi only); migrated to LINK_STATE
LINK_STATE = STATE_DIR / "link-lock.json"      # {"iface": ..., "kind": "wifi"|"ethernet"}: link lock on
REROUTE = STATE_DIR / "reroute.json"           # route metrics we changed, to restore them
REPORT_STATE = STATE_DIR / "report.json"       # the day the daily report was last sent
EXIT_STATE = STATE_DIR / "exit.json"           # last exit check (IP / country Claude comes out of)
HISTORY = STATE_DIR / "history.jsonl"          # one line per minute of watchdog checks
KIND_NAME = {"wifi": "Wi-Fi", "ethernet": "LAN"}
MAINTENANCE = STATE_DIR / "maintenance"        # watchdog holds fire while this is fresh
OP_STATE = STATE_DIR / "op.json"               # the action running right now, for every UI
OP_LOCK = STATE_DIR / "op.lock"
TAILSCALE_STATE = STATE_DIR / "tailscale.json"  # setting it up right now: what it is doing
OPS_DIR = STATE_DIR / "ops"                     # one result file per background action
# actions the UIs may start in the background (claude-lock op …)
OPS = {"lock_on", "lock_off", "link_on", "link_off", "killswitch_on", "killswitch_off", "set_profile", "sync",
       "restart_throne", "set_option", "telegram_setup", "telegram_test", "telegram_forget", "phone_enable",
       "phone_unpair", "kill_sessions", "kill_session", "freeze_sessions", "thaw_sessions", "resume_session",
       "resume_all", "dismiss_session", "dismiss_all", "check_exit_msg", "freeze_session", "thaw_session", "answer_prompt", "tokens_on",
       "tokens_off", "tokens_mode", "learn_on", "learn_off", "learn_mode", "learn_reset", "learn_forget",
       "backups_auto", "send_report", "phone_control", "tailscale_on", "tailscale_off",
       "projects_add", "projects_remove", "tasks_pause", "tasks_stop",
       "task_accept", "task_reject", "task_reopen", "task_back", "route_measure", "route_best"}


THRONE_OPS = {"lock_on", "lock_off", "link_on", "link_off", "set_profile", "route_best", "sync", "restart_throne",
              "killswitch_on", "killswitch_off"}


class Cancelled(OpError):
    """The action was cancelled (Cancel button, or a newer action replaced it)."""


def _on_term(*_a):
    sys.unraisablehook = _swallowed
    raise Cancelled("Cancelled")


def _swallowed(u) -> None:
    """Python drops an exception that lands while an object is being cleaned up. A cancel must not get lost: again."""
    if isinstance(u.exc_value, Cancelled):
        import threading
        threading.Timer(0.05, system.interrupt, (os.getpid(),)).start()
    else:
        sys.__unraisablehook__(u)


EVENTS = STATE_DIR / "events.jsonl"
WATCHDOG_STATE = STATE_DIR / "watchdog.json"
SERVICE_FILE = Path.home() / ".config/systemd/user/claude-lock.service"
BOT_SERVICE_FILE = Path.home() / ".config/systemd/user" / "claude-lock-bot.service"
PHONE_SERVICE_FILE = Path.home() / ".config/systemd/user" / "claude-lock-api.service"

Progress = Callable[[str], None]


def _noop(_: str) -> None:
    pass


# ---------- events ----------
def event(kind: str, msg: str, **more) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    files.append_text(EVENTS, json.dumps({"t": time.time(), "kind": kind, "msg": msg, **more}, ensure_ascii=False) + "\n")
    try:
        if EVENTS.stat().st_size > 200_000:
            lines = files.read_text(EVENTS).splitlines()[-500:]
            files.write_text(EVENTS, "\n".join(lines) + "\n")
    except OSError:
        pass


def alert(cfg: Config, kind: str, title: str, body: str, urgent: bool = True) -> None:
    """An event, a desktop notification and (when enabled) a Telegram message."""
    event(kind, f"{title}: {body}" if body else title, alert={"title": title, "body": body, "urgent": urgent})
    system.notify(title, body, urgent)
    if cfg.telegram:
        icon = {"down": "🔴", "kill": "☠️", "freeze": "🧊", "up": "🟢", "resume": "▶️", "failover": "🔀",
                "exit": "🌍", "leak": "🚨", "link": "📶", "prompt": "❓",
                "report": "📊"}.get(kind, "ℹ️")
        telegram.send_detached(cfg, f"{icon} Claude Lock · {title}\n{body}".strip())


def events(n: int = 50) -> list[dict]:
    try:
        lines = files.read_text(EVENTS).splitlines()[-n:]
    except OSError:
        return []
    res = []
    for ln in lines:
        try:
            res.append(json.loads(ln))
        except ValueError:
            pass
    return res[::-1]


def wait_event(since: float, seconds: float) -> dict:
    """For a phone that watches in the background: answers as soon as something newer than `since` happened, or after
    `seconds`. {"now": the time to ask from next, "alerts": [{"t", "kind", "title", "body", "urgent"}…]}, oldest first."""
    end, seen = time.monotonic() + seconds, None
    while True:
        try:
            at = EVENTS.stat().st_mtime_ns
        except OSError:
            at = 0
        if at != seen:
            seen = at
            new = [e for e in events(100)[::-1] if e["t"] > since]
            if new:
                return {"now": new[-1]["t"], "alerts": [{"t": e["t"], "kind": e["kind"], **e["alert"]} for e in new if e.get("alert")]}
        if time.monotonic() >= end:
            return {"now": since, "alerts": []}
        time.sleep(1)


# ---------- snapshot ----------
@dataclass
class Snapshot:
    at: float = field(default_factory=time.time)
    throne_installed: bool = False
    throne_running: bool = False
    port_open: bool = True                  # Throne's proxy port answers (a profile is started in it)
    route_profile: str = ""
    profile: Profile | None = None
    choices: list[Profile] = field(default_factory=list)    # it, the backups and the fastest others: a short list to pick from
    rule: bool = False
    hosts: bool = False
    env: bool = False
    watchdog_active: bool = False
    watchdog_enabled: bool = False
    wifi_lock: str | None = None            # the locked interface (Wi-Fi or LAN), when the link lock is on
    link_kind: str = ""                     # "wifi" | "ethernet" for the locked interface
    wifi_bound_ok: bool = False             # the profile really carries the binding
    links: list[Link] = field(default_factory=list)
    default_iface: str | None = None
    claude_conns: dict[str, int] = field(default_factory=dict)
    sessions: list[Session] = field(default_factory=list)
    interrupted: list[dict] = field(default_factory=list)   # killed by us, can be resumed
    orphans: list[Session] = field(default_factory=list)    # died busy without us
    frozen: dict = field(default_factory=dict)
    prompts: list[dict] = field(default_factory=list)       # sessions waiting for an approval
    asks: list[dict] = field(default_factory=list)          # the same and questions, in full (remote.asks)
    remote: dict = field(default_factory=dict)              # controlling sessions from the phone (remote.status)
    killswitch: bool | None = None          # the firewall rejects direct packets to Anthropic (live probe)
    ks_wanted: bool = False                 # kill_switch is on in the config
    telegram: dict = field(default_factory=dict)
    tokens: dict = field(default_factory=dict)       # the token saver mod (tokens.status)
    learn: dict = field(default_factory=dict)        # the learning mod (learn.status)
    direct: int = 0                         # sockets straight to Anthropic, bypassing the proxy
    exit: dict | None = None                # last exit check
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
            if hb.get("frozen"):
                return "bad", f"route down: {hb['frozen']} Claude session(s) frozen, they continue when it is back"
            return "bad", "route down: Claude is blocked"
        if not hb.get("ok"):
            return "warn", f"last check failed ({hb.get('fails', 0)}x)"
        return "ok", f"armed · {hb.get('mode', 'kill')} on drop · checked {int(age)}s ago"

    @property
    def lock_state(self) -> str:
        parts = [self.rule, self.hosts, self.env, self.watchdog_active]
        return "on" if all(parts) else "off" if not any(parts) else "partial"

    @property
    def connect_label(self) -> str:
        """What the big button says; "" when there is nothing to do."""
        if not self.throne_installed:
            return ""
        if self.lock_state == "off":
            return "Connect" if self.profile else "Choose a profile"
        if not self.throne_running or self.proxy and not self.proxy.ok:
            return "Connect"
        return "Repair" if self.lock_state == "partial" else ""

    @property
    def auto_connect_due(self) -> bool:
        """The user wants the lock on, and connecting is safe without asking: nothing works right now, so no
        connection can be cut, and no administrator rights are needed. A lock that was turned off stays off,
        and one slow answer from a running proxy is no reason to restart Throne."""
        return (self.throne_installed and self.rule and self.hosts and not self.busy
                and not (self.proxy and self.proxy.ok and self.lock_state == "on")
                and (not self.throne_running or not self.port_open or self.lock_state == "partial"))

    @property
    def link_name(self) -> str:
        return KIND_NAME.get(self.link_kind, "Wi-Fi")

    @property
    def wifi(self) -> Link | None:
        """The locked link, or (no lock) the Wi-Fi card."""
        if self.wifi_lock:
            return next((l for l in self.links if l.iface == self.wifi_lock), None)
        return next((l for l in self.links if l.kind == "wifi"), None)

    def first(self, kind: str) -> Link | None:
        return next((l for l in self.links if l.kind == kind), None)

    def link(self, iface: str | None) -> Link | None:
        return next((l for l in self.links if l.iface == iface), None)

    @property
    def exit_bad(self) -> bool:
        return bool(self.exit and self.exit.get("bad"))

    @property
    def health(self) -> tuple[str, str, str]:
        """(level, title, detail) for the big status line. level: ok|warn|bad|off|busy"""
        if not self.throne_installed:
            return "off", "Throne not found", "Install Throne (github.com/throneproj/Throne), open it once and add your profile"
        if self.lock_state == "off":
            return "off", "Not connected", (f"Connect, and Claude only goes through {self.profile.name}" if self.profile else
                                            "Choose the Throne profile Claude should use")
        if self.lock_state == "partial":
            missing = [n for n, v in (("route rule", self.rule), ("hosts block", self.hosts),
                                      ("proxy env", self.env), ("watchdog", self.watchdog_active)) if not v]
            return "warn", "Partly locked", "Missing: " + ", ".join(missing) + ". Repair puts it back."
        fz = len(self.frozen.get("pids", []))
        paused = f" {fz} session(s) frozen; they carry on when it is back." if fz else ""
        if not self.throne_running:
            return "bad", "Not connected", "Throne is not running. Connect starts it." + paused
        if not self.port_open:
            return "bad", "Not connected", "Throne runs, but no profile is started in it. Connect starts it." + paused
        if self.wifi_lock:
            w = self.wifi
            if not w or not w.connected:
                return "bad", f"{self.link_name} down", \
                    f"Claude is locked to {self.link_name}, so it stays paused until it connects again"
        if self.exit_bad:
            return "bad", "Wrong country", f"Claude comes out in {self.exit.get('country')} ({self.exit.get('ip')}), " \
                                           "a blocked region. Sessions are held until it changes."
        if not self.proxy:
            return "busy", "Checking…", ""
        if not self.proxy.ok:
            return "bad", "Proxy down", f"{self.proxy.error}." + (paused or " Claude is blocked until it is back.")
        if self.killswitch is False and self.ks_wanted:
            return "warn", "Kill-switch missing", f"The {system.KS_LABEL.lower()} is not loaded. Turn it on again to repair it."
        if self.direct:
            return "warn", "Direct traffic", f"{self.direct} connection(s) reach Anthropic without the proxy"
        return "ok", "Locked & live", ""


def snapshot_json(s: Snapshot) -> dict:
    """The snapshot as plain JSON: CLI --json, the API and the phone app."""
    level, title, detail = s.health
    pr = s.profile
    return {
        "health": {"level": level, "title": title, "detail": detail},
        "lock": s.lock_state, "rule": s.rule, "hosts": s.hosts, "env": s.env,
        "watchdog": {"active": s.watchdog_active, "enabled": s.watchdog_enabled},
        "profile": pr and {"id": pr.id, "name": pr.name, "type": pr.type, "server": pr.server, "bound": pr.bound},
        "link_lock": s.wifi_lock and {"iface": s.wifi_lock, "kind": s.link_kind}, "wifi_lock": s.wifi_lock,
        "wifi_bound_ok": s.wifi_bound_ok, "killswitch": s.killswitch, "direct": s.direct, "exit": s.exit,
        "frozen": s.frozen, "prompts": s.prompts, "interrupted": s.interrupted, "orphans": [o.to_dict() for o in s.orphans],
        "connect": s.connect_label, "port_open": s.port_open, "throne_running": s.throne_running, "throne_installed": s.throne_installed, "ks_label": system.KS_LABEL,
        "default_iface": s.default_iface,
        "links": [l.__dict__ for l in s.links], "claude_conns": s.claude_conns,
        "sessions": [x.to_dict() for x in s.sessions], "proxy": s.proxy and s.proxy.__dict__,
        "link_name": s.link_name if s.wifi_lock else "", "busy": s.busy, "at": s.at,
        "watchdog_view": dict(zip(("level", "text"), s.watchdog_view(config.load().interval))),
        "telegram": {k: s.telegram.get(k) for k in ("bot", "alerts", "listen", "listening", "error", "has_token", "chats")}
        if s.telegram else None,
        "tokens": s.tokens or None,
        "remote": {**s.remote, "asks": s.asks},
        "learn": {**s.learn, "rules": s.learn.get("rules", [])[:80]} if s.learn else None,
    }


def _main_thread() -> bool:
    import threading
    return threading.current_thread() is threading.main_thread()


def _tailscale_busy() -> dict | None:
    try:
        d = json.loads(files.read_text(TAILSCALE_STATE))
        return d if system.pid_alive(d["pid"]) and time.time() - d["at"] < 1200 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _op_busy() -> dict | None:
    try:
        d = json.loads(files.read_text(OP_STATE))
    except (OSError, ValueError):
        return None
    if not system.pid_alive(d.get("pid", 0)) or time.time() - d.get("started", 0) > 600:
        return None
    return d


class Controller:
    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg or config.load()
        self.throne = Throne(self.cfg)
        self.wait_lock = False
        self.is_watchdog = False           # its own actions are waited for: a cancel would stop the watchdog
        STATE_DIR.mkdir(parents=True, exist_ok=True)

    # ---------- reading ----------
    def link_lock(self) -> dict | None:
        """{"iface", "kind"} while Claude is locked to one link."""
        try:
            d = json.loads(files.read_text(LINK_STATE))
            if d.get("iface"):
                return d
        except (OSError, ValueError):
            pass
        try:                                   # the Wi-Fi-only lock of older versions
            iface = files.read_text(WIFI_STATE).strip()
        except OSError:
            return None
        if not iface:
            return None
        d = {"iface": iface, "kind": "wifi"}
        files.write_text(LINK_STATE, json.dumps(d))
        files.unlink(WIFI_STATE)
        return d

    def wifi_lock(self) -> str | None:
        """The locked interface (Wi-Fi or LAN), or None."""
        d = self.link_lock()
        return d["iface"] if d else None

    def exit_state(self) -> dict | None:
        try:
            return json.loads(files.read_text(EXIT_STATE))
        except (OSError, ValueError):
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
            s.profile = th.profile(rid or cfg.profile_id) or (th.suggested() if rid is None else None)
            s.choices = self.choices(s.profile)
            try:
                s.route_profile = th.route_profile_name()
            except Exception:
                pass
        s.hosts = system.hosts_blocked()
        s.env = system.settings_proxy(Path(cfg.claude_settings)) == cfg.proxy
        s.watchdog_active = system.svc_active(cfg.service)
        s.watchdog_enabled = system.svc_enabled(cfg.service)
        ll = self.link_lock()
        s.wifi_lock, s.link_kind = (ll["iface"], ll.get("kind", "wifi")) if ll else (None, "")
        s.wifi_bound_ok = bool(s.wifi_lock and s.profile and s.profile.bound == s.wifi_lock)
        s.links = system.links()
        s.default_iface = system.default_iface()
        if s.profile and s.profile.server:
            s.claude_conns = system.sockets_to(system.resolve(s.profile.server, cfg.proxy))
        s.sessions = sessions.live()
        s.interrupted = sessions.interrupted()
        live_ids = {x.id for x in s.sessions}
        s.orphans = [o for o in sessions.orphans() if o.id not in live_ids
                     and o.id not in {d.get("id") for d in s.interrupted}]
        s.frozen = sessions.frozen_state()
        s.asks = remote.asks(cfg)
        s.prompts = remote.prompts(cfg, s.asks)
        s.remote = remote.status(cfg)
        s.direct = system.direct_sockets(cfg.block_ranges)      # before the probe, which opens one itself
        if s.rule or s.hosts:
            s.killswitch = system.killswitch_active(cfg.block_ranges)
        s.exit = self.exit_state()
        s.ks_wanted = cfg.kill_switch
        s.telegram = self.telegram_status()
        s.tokens = self.tokens_status()
        s.learn = self.learn_status()
        try:
            s.watchdog = json.loads(files.read_text(WATCHDOG_STATE))
        except (OSError, ValueError):
            s.watchdog = None
        if check_proxy:
            s.proxy = system.proxy_check(cfg.proxy, cfg.check_url)
        s.port_open = bool(s.proxy and s.proxy.ok) or system.port_listening(cfg.proxy_port)
        return s

    # ---------- action plumbing ----------
    @contextmanager
    def _op(self, name: str, progress: Progress):
        OP_LOCK.touch()
        fd = os.open(OP_LOCK, os.O_RDWR)
        deadline = time.time() + (40 if self.wait_lock else 0)
        while True:
            try:
                system.lock_fd(fd)
                break
            except BlockingIOError:
                if time.time() >= deadline:
                    os.close(fd)
                    b = _op_busy()
                    raise OpError(f"Another action is running: {b['msg'] if b else 'please wait'}")
                progress("Waiting for the previous action to stop…")
                time.sleep(0.3)

        def report(msg: str) -> None:
            files.write_text(OP_STATE, json.dumps({"op": name, "msg": msg, "pid": os.getpid(), "started": time.time(),
                                                  "keep": self.is_watchdog}))
            progress(msg)

        try:
            report(name)
            yield report
        finally:
            files.unlink(OP_STATE)
            files.unlink(MAINTENANCE)
            system.unlock_fd(fd)
            os.close(fd)

    def _throne_cycle(self, report: Progress, tag: str, change: Callable[[], None]) -> None:
        """Stop Throne, change its database, start it again; the watchdog holds fire meanwhile.
        Whatever happens (error, Cancel), Throne is running again afterwards."""
        if not self.throne.installed:
            raise OpError("Throne is not installed")
        files.write_text(MAINTENANCE, str(time.time()))
        self.throne.backup(tag, STATE_DIR)
        stopped = False
        try:
            if self.throne.running():
                self.throne.can_restart()             # refused here, nothing has changed yet
                report("Stopping Throne…")
                stopped = True
                self.throne.stop()
            report("Updating Throne's settings…")
            change()
            report("Starting Throne…")
            self.throne.start()
            stopped = False
        finally:
            if stopped:
                old = signal.signal(signal.SIGTERM, signal.SIG_IGN) if _main_thread() else None
                try:
                    report("Starting Throne again…")
                    for _ in range(40):               # cancelled while it was still on its way out
                        if not self.throne.running():
                            self.throne.start()
                            break
                        time.sleep(0.25)
                except Exception:
                    pass
                finally:
                    if old is not None:
                        signal.signal(signal.SIGTERM, old)

    def _wait_proxy(self, seconds: int) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            if system.proxy_check(self.cfg.proxy, self.cfg.check_url, 5).ok:
                return True
            time.sleep(1)
        return False

    def install_service(self) -> bool:
        """Write the watchdog unit for this install; True when it changed."""
        if system.WINDOWS:
            return system.svc_register(self.cfg.service)
        before = SERVICE_FILE.read_text() if SERVICE_FILE.exists() else ""
        self._install_service()
        return SERVICE_FILE.read_text() != before

    def _install_service(self) -> None:
        if system.WINDOWS:                            # a scheduled task instead: svc("enable") registers it
            return
        exe = system.self_cmd()[0]                    # the venv's entry point: no PATH needed
        SERVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
        unit = ("[Unit]\nDescription=Claude Lock watchdog: freeze or kill Claude sessions when the locked route is down, resume them after\n"
                "After=default.target\n\n[Service]\nType=simple\n"
                f"ExecStart={exe} watch\nRestart=always\nRestartSec=2\n\n"
                "[Install]\nWantedBy=default.target\n")
        if not SERVICE_FILE.exists() or SERVICE_FILE.read_text() != unit:
            SERVICE_FILE.write_text(unit)
            system.svc("daemon-reload")

    # ---------- actions ----------
    def lock_on(self, progress: Progress = _noop, pid: int | None = None, ask: bool = True) -> str:
        """The Connect button: whatever is missing between here and a locked, working route. It picks up
        Throne's own profile when none was chosen, starts Throne, adds the rule and the blocks, tries the
        backup profiles when the pinned one does not answer, and starts the watchdog.
        pid: use this profile. ask=False: started by the app itself, so never ask for a password."""
        cfg = self.cfg
        if not ask:
            os.environ["CLAUDE_LOCK_NOPROMPT"] = "1"
        with self._op("Connecting", progress) as report:
            if not self.throne.installed:
                raise OpError("Throne is not installed")
            rule = self.throne.rule_profile_id()
            p = self.throne.profile(pid or rule or cfg.profile_id) or self.throne.suggested()
            if not p:
                raise OpError("Choose a Throne profile for Claude first")
            if cfg.profile_id != p.id:
                cfg.profile_id = p.id
                config.save(cfg)
            settings = Path(cfg.claude_settings)
            if settings.exists() and not (STATE_DIR / "settings.json.before-lock").exists():
                shutil.copy(settings, STATE_DIR / "settings.json.before-lock")
            live = system.proxy_check(cfg.proxy, cfg.check_url).ok or \
                system.port_listening(cfg.proxy_port) and self._wait_proxy(6)       # one slow answer is not a dead proxy
            link = self.link_lock()
            if not live and link and cfg.auto_reconnect and not system.iface_up(link["iface"]):
                report(f"Connecting {KIND_NAME.get(link.get('kind'), 'Wi-Fi')}…")
                system.link_up(link["iface"])
            if rule != p.id or not live and (system.default_iface() or not self.throne.running()):
                self._throne_cycle(report, "lock", lambda: self._route_to(p.id))
            report("Pointing Claude at the proxy…")
            system.settings_env(settings, True, cfg.proxy, cfg.no_proxy)
            report(f"Blocking direct access in {system.HOSTS_NAME}…")
            system.hosts_block(cfg.hosts_names, STATE_DIR)
            if cfg.kill_switch and not system.killswitch_ready(cfg.block_ranges):
                report(f"Adding the {system.KS_LABEL.lower()} ({system.KS_TOOL})…")
                system.killswitch_apply(cfg.block_ranges, interactive=ask)
            report("Checking the proxy…")
            if not self._wait_proxy(20):
                p = self._try_backups(p, report)
            report("Starting the watchdog…")
            self._install_service()
            system.svc("enable", "--now", cfg.service)
            msg = f"Locked to {p.name}"
            event("lock", msg)
            return msg

    def _route_to(self, pid: int) -> None:
        """Claude's rule and link binding on this profile, and Throne connecting by itself when it starts."""
        self.throne.rule_add(pid)
        iface = self.wifi_lock()
        if iface:
            self.throne.bind(pid, iface)
        self.throne.autoconnect(pid)

    def _try_backups(self, p: Profile, report: Progress) -> Profile:
        """The pinned profile does not answer: the first backup that does, or OpError with the reason."""
        why = self._why_down(p)
        link = self.link_lock()
        nets = system.default_iface() and (not link or system.iface_up(link["iface"]))
        ids = self.cfg.failover_profiles
        if self.cfg.smart_route and nets:
            report("Looking for the healthiest profile…")
            ids = [x["id"] for x in routes.rank(self, routes.measure(self)["r"]) if x["answers"] is not False][:4]
        spare = [q for q in map(self.throne.profile, ids) if q and q.id != p.id] if nets else []
        for q in spare:
            report(f"{p.name} does not answer, trying {q.name}…")
            try:
                self._throne_cycle(report, "backup", lambda i=q.id: self._route_to(i))
                works = self._wait_proxy(12)
            except Cancelled:
                raise
            except OpError:
                works = False
            if works:
                self.cfg.profile_id = q.id
                config.save(self.cfg)
                event("failover", f"{p.name} did not answer: Claude now uses {q.name}")
                return q
        if spare:
            self._throne_cycle(report, "backup", lambda: self._route_to(p.id))
            why += f" {len(spare)} backup profile(s) did not answer either."
        raise OpError(why)

    def _why_down(self, p: Profile) -> str:
        link = self.link_lock()
        if link and not system.iface_up(link["iface"]):
            name = KIND_NAME.get(link.get("kind"), "Wi-Fi")
            return f"{name} is not connected, and Claude is locked to it. Connect {name}, or switch \"{name} only\" off."
        if not system.default_iface():
            return "This computer has no network connection. Claude stays blocked until it is back."
        chk = system.proxy_check(self.cfg.proxy, self.cfg.check_url)
        return f"Throne runs, but {p.name} does not answer ({chk.error or 'no answer'}). Choose another profile."

    def start_throne(self, progress: Progress = _noop) -> str:
        """Throne is not running: start it, connected."""
        with self._op("Starting Throne", progress) as report:
            if self.throne.running():
                return "Throne is already running"
            self.throne.autoconnect(self.pinned_id())
            report("Starting Throne…")
            self.throne.start()
            event("throne", "Throne was not running: started it")
            return "Throne started"

    # ---------- backup profiles ----------
    def suggest_backups(self, n: int = 3) -> list[int]:
        """The fastest profiles in Throne's own last test: another server than the pinned one, none that tested in a blocked
        country, and the pinned profile's country first, so a switch does not move Claude abroad."""
        ps = self.throne.profiles()
        cur = next((p for p in ps if p.id == self.pinned_id()), None)
        home = ((self.exit_state() or {}).get("country") or (cur.country if cur else "")).upper()
        blocked = {c.upper() for c in self.cfg.blocked_countries}
        seen = {cur.server} if cur else set()
        res = []
        for p in sorted(ps, key=lambda p: (p.country.upper() != home, p.latency)):
            if p.latency > 0 and p.server and p.server not in seen and p.country.upper() not in blocked:
                seen.add(p.server)
                res.append(p.id)
        return [i for i in res if not cur or i != cur.id][:n]

    def choices(self, cur: Profile | None) -> list[Profile]:
        ps = {p.id: p for p in self.throne.profiles()}
        ids = [*([cur.id] if cur else []), *self.cfg.failover_profiles, *self.suggest_backups(5)]
        return [ps[i] for i in dict.fromkeys(ids) if i in ps][:8]

    def backups_auto(self, progress: Progress = _noop) -> str:
        ids = self.suggest_backups()
        if not ids:
            raise OpError("Throne has no good test results to choose from: test your profiles in Throne, then try again")
        self.set_option(failover_profiles=ids)
        return "Backup profiles: " + ", ".join(self.throne.profile(i).name for i in ids)

    # ---------- smart route ----------
    def routes_status(self) -> dict:
        return routes.status(self)

    def route_measure(self, progress: Progress = _noop) -> str:
        r = routes.measure(self)["r"].values()
        said = [v for v in r if v["ok"] is not None]
        if not said:
            raise OpError("No profile could be measured" if system.default_iface() else "This computer has no network connection")
        return f"{sum(bool(v['ok']) for v in said)} of {len(said)} servers answer" + (f"; {len(r) - len(said)} cannot be measured" if len(r) > len(said) else "")

    def route_best(self, progress: Progress = _noop) -> str:
        progress("Measuring the profiles…")
        x = routes.best(self, routes.measure(self))
        if not x:
            raise OpError("No profile's server answers")
        if x["current"]:
            return f"{x['name']} is the best one already"
        return self.set_profile(x["id"], progress)

    # ---------- daily report ----------
    def report_text(self) -> str:
        """The last 24 hours in a few words."""
        h = self.history(24)
        ok, bad = sum(d["ok"] for d in h), sum(d["fail"] for d in h)
        if not ok + bad:
            return "No checks in the last 24 hours"
        ms = sorted(d["ms"] for d in h if d.get("ms"))
        since = time.time() - 86400
        kinds = [e["kind"] for e in events(500) if e["t"] >= since]
        out = [f"{100 * ok / (ok + bad):.2f}% up", f"{kinds.count('down')} drop(s)"]
        if ms:
            out.append(f"median {ms[len(ms) // 2]} ms")
        if kinds.count("failover"):
            out.append(f"{kinds.count('failover')} profile switch(es)")
        ex = self.exit_state() or {}
        if ex.get("country"):
            out.append(f"exit {ex['country']}")
        return " · ".join(out)

    def send_report(self, progress: Progress = _noop) -> str:
        text = self.report_text()
        alert(self.cfg, "report", "Last 24 hours", text, urgent=False)
        return text

    def _daily_report(self, now: float) -> None:
        t = datetime.fromtimestamp(now)
        day = t.strftime("%Y-%m-%d")
        if t.hour < self.cfg.daily_report_hour:
            return
        try:
            if json.loads(files.read_text(REPORT_STATE)).get("day") == day:
                return
        except (OSError, ValueError):
            pass
        files.write_text(REPORT_STATE, json.dumps({"day": day}))
        self.send_report()

    def lock_off(self, progress: Progress = _noop) -> str:
        with self._op("Turning the lock off", progress) as report:
            report("Stopping the watchdog…")
            system.svc("disable", "--now", self.cfg.service)
            n = sessions.thaw()
            if n:
                report(f"Unfreezing {n} Claude session(s)…")
            report(f"Removing the block from {system.HOSTS_NAME}…")
            system.hosts_unblock()
            report(f"Removing the {system.KS_LABEL.lower()}…")
            system.killswitch_remove()
            self._restore_routes(report)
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
            files.unlink(WIFI_STATE)
            files.unlink(LINK_STATE)
            event("unlock", "Lock turned off")
            return "Unlocked: everything is back to normal"

    # ---------- link lock: Claude over one link only ----------
    def link_on(self, kind: str, progress: Progress = _noop) -> str:
        name = KIND_NAME[kind]
        with self._op(f"Locking Claude to {name}", progress) as report:
            if self.throne.rule_profile_id() is None:
                raise OpError("Turn the Claude lock on first")
            iface = system.wifi_iface() if kind == "wifi" else system.ethernet_iface()
            if not iface:
                raise OpError(f"No {name} card found")
            pid = self.pinned_id()
            self._restore_routes(report)
            p = self.throne.profile(pid)
            if not p or p.bound != iface or any(x.bound for x in self.throne.profiles() if x.id != pid):
                self._throne_cycle(report, kind, lambda: self.throne.bind(pid, iface))
            files.write_text(LINK_STATE, json.dumps({"iface": iface, "kind": kind}))
            files.unlink(WIFI_STATE)
            rest = self._reroute(iface, report) if self.cfg.reroute_rest else ""
            note = "" if system.iface_up(iface) else f" (no {name} connected right now, so Claude stays paused)"
            event("link", f"Claude locked to {name} {iface}{note}{rest}")
            return f"Claude only goes out over {name} {iface}{note}{rest}"

    def link_off(self, progress: Progress = _noop) -> str:
        with self._op("Releasing the link lock", progress) as report:
            if any(p.bound for p in self.throne.profiles()):
                self._throne_cycle(report, "link-off", lambda: self.throne.bind(None))
            files.unlink(LINK_STATE)
            files.unlink(WIFI_STATE)
            self._restore_routes(report)
            event("link", "Link lock released")
            return "Claude uses the default connection again"

    def wifi_on(self, progress: Progress = _noop) -> str:
        return self.link_on("wifi", progress)

    def lan_on(self, progress: Progress = _noop) -> str:
        return self.link_on("ethernet", progress)

    def wifi_off(self, progress: Progress = _noop) -> str:
        return self.link_off(progress)

    def _reroute(self, iface: str, report: Progress) -> str:
        """Claude's link should not also be the default route when the other link is up:
        raise its metric so everything else leaves over the other one."""
        other = next((l for l in system.links() if l.iface != iface and l.connected), None)
        if not other or system.default_iface() != iface:
            return ""
        conn = system.nm_connection(iface)
        if not conn:
            return ""
        report(f"Moving everything else to {KIND_NAME[other.kind]}…")
        v4, v6 = system.nm_metrics(conn)
        try:
            system.nm_set_metric(conn, iface, "900", "900")
        except OpError as e:
            event("link", f"Could not move the default route: {e}")
            return f" · could not move the rest to {KIND_NAME[other.kind]}"
        files.write_text(REROUTE, json.dumps({"conn": conn, "iface": iface, "v4": v4, "v6": v6}))
        return f" · everything else now uses {KIND_NAME[other.kind]} ({other.name})"

    def _restore_routes(self, report: Progress = _noop) -> None:
        try:
            d = json.loads(files.read_text(REROUTE))
        except (OSError, ValueError):
            return
        report("Restoring the default route…")
        try:
            system.nm_set_metric(d["conn"], d["iface"], d.get("v4", "-1"), d.get("v6", "-1"))
        except OpError as e:
            event("link", f"Could not restore the route metric: {e}")
            return
        files.unlink(REROUTE)

    # ---------- background actions (the UIs never wait) ----------
    def start_op(self, name: str, args: list | tuple = (), kwargs: dict | None = None,
                 new_session: bool = True) -> str:
        """Run an action as its own process and return its id at once. A newer Throne action
        cancels the running one (the latest wish wins). The process outlives the window."""
        if name not in OPS:
            raise OpError(f"Unknown action {name}")
        OPS_DIR.mkdir(parents=True, exist_ok=True)
        for f in OPS_DIR.glob("*.json"):              # tidy: results older than a day
            try:
                if time.time() - f.stat().st_mtime > 86400:
                    f.unlink()
            except OSError:
                pass
        oid = f"{int(time.time() * 1000)}-{secrets.token_hex(3)}"
        files.write_text(OPS_DIR / f"{oid}.json", json.dumps({"state": "running", "name": name, "at": time.time()}))
        spec = json.dumps({"name": name, "args": list(args), "kwargs": kwargs or {}})
        log = open(STATE_DIR / "ops.log", "a", encoding="utf-8")
        system.spawn([*system.self_cmd(), "op", oid, spec], log, new_session)
        log.close()
        return oid

    @staticmethod
    def op_result(oid: str) -> dict | None:
        try:
            return json.loads(files.read_text(OPS_DIR / f"{oid}.json"))
        except (OSError, ValueError):
            return None

    @staticmethod
    def cancel_op() -> bool:
        """Stop the running Throne action; it puts Throne back up before it exits."""
        b = _op_busy()
        if not b or b.get("keep"):
            return False
        return system.interrupt(b["pid"])

    def run_op(self, oid: str, spec: dict) -> None:
        """The body of `claude-lock op`: run one action, write its result for the UI."""
        system.arm_cancel(_on_term)
        self.wait_lock = True
        out = OPS_DIR / f"{oid}.json"
        name = spec["name"]
        if name in THRONE_OPS and _op_busy():
            self.cancel_op()                                  # a newer wish replaces the running one
        res = {"state": "done", "name": name, "ok": False, "msg": ""}
        try:
            if name not in OPS:
                raise OpError(f"Unknown action {name}")
            res["msg"] = str(getattr(self, name)(*spec.get("args", []), **spec.get("kwargs", {})))
            res["ok"] = True
        except Cancelled:
            res["msg"] = "Cancelled"
            res["cancelled"] = True
        except OpError as e:
            res["msg"] = str(e)
        except Exception as e:
            res["msg"] = f"Unexpected error: {e}"
        res["at"] = time.time()
        files.write_text(out, json.dumps(res))

    def check_exit_msg(self, progress: Progress = _noop) -> str:
        d = self.check_exit()
        if not d.get("ok"):
            raise OpError(f"Exit check failed: {d.get('error')}")
        return f"Claude comes out in {d['country']} ({d['ip']})" + (" — a blocked region!" if d.get("bad") else "")

    # ---------- settings the watchdog uses ----------
    def set_option(self, progress: Progress = _noop, **kw) -> str:
        """Change settings and restart the watchdog so it uses them (frozen sessions stay frozen)."""
        for k, v in kw.items():
            if not hasattr(self.cfg, k):
                raise OpError(f"Unknown setting {k}")
            setattr(self.cfg, k, v)
        config.save(self.cfg)
        if self.cfg.service and system.svc_active(self.cfg.service):
            system.svc("restart", self.cfg.service)
        return "Saved"

    # ---------- phone ----------
    def phone_status(self) -> dict:
        from . import api
        return {"enabled": self.cfg.api_enabled, "running": api.service_running(), "port": self.cfg.api_port,
                "control": remote.status(self.cfg),
                "addresses": api.addresses(), "devices": [{k: d.get(k) for k in ("id", "name", "created", "last_seen",
                                                                                 "last_ip")} for d in api.devices()]}

    def phone_enable(self, on: bool = True, progress: Progress = _noop) -> str:
        from . import api
        unit = PHONE_SERVICE_FILE
        if on:
            api.ensure_cert()
            if not system.WINDOWS:
                text = api.service_file(system.self_cmd()[0])
                unit.parent.mkdir(parents=True, exist_ok=True)
                if not unit.exists() or unit.read_text() != text:
                    unit.write_text(text)
                    system.svc("daemon-reload")
            note = system.phone_port(self.cfg.api_port, True)
            system.svc("enable", api.SERVICE)
            system.svc("restart", api.SERVICE)
        else:
            if system.WINDOWS or unit.exists():
                system.svc("disable", "--now", api.SERVICE)
            note = system.phone_port(self.cfg.api_port, False)
        if self.cfg.api_enabled != on:
            self.cfg.api_enabled = on
            config.save(self.cfg)
        event("phone", f"Phone access {'on' if on else 'off'}")
        return f"Phone access {'on, port ' + str(self.cfg.api_port) if on else 'off'}{note}"

    def phone_control(self, on: bool = True, progress: Progress = _noop) -> str:
        """Let paired phones control the sessions, or not. Never offered to the phone itself."""
        with remote.switching():
            return self._phone_control(on, progress)

    def _phone_control(self, on: bool, progress: Progress) -> str:
        if not on:
            self.cfg.remote_sessions = False           # first, so that nothing is accepted while the hooks go
            config.save(self.cfg)
            msg = remote.turn_off(self.cfg.claude_settings)
        else:
            msg = remote.turn_on(self.cfg.claude_settings, progress)
            self.cfg.remote_sessions = True
            config.save(self.cfg)
            if self.cfg.api_enabled:                   # an API from before an update knows nothing of this
                from . import api
                system.svc("restart", api.SERVICE)
            else:
                msg += ". Now turn on Phone access and pair a phone"
        event("phone", msg)
        return msg

    def phone_pair(self, name: str = "Phone") -> dict:
        from . import api
        if not self.cfg.api_enabled or not api.service_running():
            self.phone_enable(True)
        d = api.pair(self.cfg, name)
        event("phone", f"Paired {d['device']['name']}")
        return d

    def phone_unpair(self, dev_id: str, progress: Progress = _noop) -> str:
        from . import api
        if not api.unpair(dev_id):
            raise OpError(f"No paired device {dev_id}")
        event("phone", f"Removed device {dev_id}")
        return "Device removed: its token no longer works"

    # ---------- Tailscale ----------
    def tailscale_status(self) -> dict:
        b = _tailscale_busy()
        return {**tailnet.status(self.cfg), "busy": b["msg"] if b else ""}

    def tailscale_on(self, progress: Progress = _noop) -> str:
        """Install, sign in, offer the route: whatever is still missing. Signing in can take minutes, so this does
        not hold the lock of the other actions: the watchdog has to be able to switch profiles meanwhile."""
        if _tailscale_busy():
            raise OpError("Tailscale is being set up already")

        def report(msg: str) -> None:
            files.write_text(TAILSCALE_STATE, json.dumps({"msg": msg, "pid": os.getpid(), "at": time.time()}))
            progress(msg)

        try:
            msg = tailnet.turn_on(self.cfg, report, system.open_url)
        finally:
            files.unlink(TAILSCALE_STATE)
        event("phone", msg)
        return msg

    def tailscale_off(self, progress: Progress = _noop) -> str:
        msg = tailnet.turn_off(self.cfg)
        event("phone", msg)
        return msg

    @staticmethod
    def tailscale_cancel() -> bool:
        b = _tailscale_busy()
        return bool(b) and system.interrupt(b["pid"])

    # ---------- projects and tasks ----------
    def tasks_status(self) -> dict:
        """What the dialog of the desktop apps shows."""
        on = bool(self.cfg.remote_sessions)
        return {"on": on, "dirs": list(self.cfg.project_dirs), "found": len(projects.found(self.cfg)),
                **(tasks.view(self.cfg) if on else {"paused": False, "at_once": self.cfg.tasks_at_once, "tasks": []})}

    def projects_add(self, path: str, progress: Progress = _noop) -> str:
        return projects.add_dir(path, self.cfg)

    def projects_remove(self, path: str, progress: Progress = _noop) -> str:
        return projects.remove_dir(path, self.cfg)

    def tasks_pause(self, on: bool = True, progress: Progress = _noop) -> str:
        return tasks.pause(on)

    def tasks_stop(self, progress: Progress = _noop) -> str:
        return tasks.stop_all()

    def task_review(self, tid: str) -> dict:
        return review.view(tid, self.cfg)

    def task_accept(self, tid: str, head: str = "", into: str = "", progress: Progress = _noop) -> str:
        """head, into: what was looked at; without them, what is there now."""
        d = {} if head else review.view(tid, self.cfg)
        return review.accept(tid, head or d["head"], into or d.get("into", ""), self.cfg)

    def task_reject(self, tid: str, progress: Progress = _noop) -> str:
        return review.reject(tid)

    def task_reopen(self, tid: str, progress: Progress = _noop) -> str:
        return review.reopen(tid)

    def task_back(self, tid: str, text: str, progress: Progress = _noop) -> str:
        return review.send_back(tid, text, self.cfg)

    # ---------- Telegram ----------
    def telegram_status(self, check: bool = False) -> dict:
        """What the UIs show: token (masked), chats, bot name, listener state."""
        tok, chats = telegram.creds(self.cfg)
        d = {"token": telegram.mask(tok), "has_token": bool(tok), "chats": chats, "alerts": self.cfg.telegram,
             "listen": self.cfg.telegram_listen, "forward": self.cfg.telegram_forward, "proxy": self.cfg.telegram_proxy,
             "env": self.cfg.telegram_env, "listening": system.svc_active(telegram.SERVICE), "bot": "", "error": ""}
        hb = telegram.heartbeat()
        if hb:
            d["bot"] = hb.get("bot", "")
            if d["listening"] and not hb.get("ok") and time.time() - hb.get("at", 0) < 300:
                d["error"] = hb.get("error", "")
        if check and tok:
            try:
                d["bot"] = telegram.bot_info(self.cfg)["username"]
            except OpError as e:
                d["error"] = str(e)
        return d

    def telegram_check(self, token: str) -> str:
        """Validate a token; returns the bot's @username."""
        return telegram.bot_info(self.cfg, token.strip())["username"]

    def telegram_detect(self, token: str | None = None) -> list[dict]:
        tok = (token or "").strip() or telegram.creds(self.cfg)[0]
        if not tok:
            raise OpError("Enter the bot token first")
        if self.cfg.telegram_listen and system.svc_active(telegram.SERVICE):
            system.svc("stop", telegram.SERVICE)          # it would hold the updates; started again on save
        return telegram.detect_chats(self.cfg, tok)

    def telegram_setup(self, token: str | None = None, chats: list[str] | None = None, alerts: bool | None = None,
                       listen: bool | None = None, forward: str | None = None, proxy: str | None = None,
                       progress: Progress = _noop) -> str:
        """Save your own bot. Anything left None keeps its current value."""
        cur_tok, cur_chats = telegram.creds(self.cfg)
        tok = cur_tok if token is None or not token.strip() else token.strip()
        ids = cur_chats if chats is None else [c.strip() for c in chats if c.strip()]
        if proxy is not None:
            self.cfg.telegram_proxy = proxy.strip()
        name = ""
        if tok and (tok != cur_tok or token):
            progress("Checking the token…")
            name = telegram.bot_info(self.cfg, tok)["username"]
        if tok != cur_tok or ids != cur_chats or Path(os.path.expanduser(self.cfg.telegram_env)) != telegram.DEFAULT_ENV:
            telegram.save_creds(str(telegram.DEFAULT_ENV), tok, ids)
            self.cfg.telegram_env = str(telegram.DEFAULT_ENV)
        if alerts is not None:
            self.cfg.telegram = alerts
        if listen is not None:
            self.cfg.telegram_listen = listen
        if forward is not None:
            self.cfg.telegram_forward = forward.strip()
        if (self.cfg.telegram or self.cfg.telegram_listen) and not (tok and ids):
            raise OpError("Alerts and commands need a bot token and at least one chat ID")
        config.save(self.cfg)
        progress("Applying…")
        self._bot_service()
        if self.cfg.service and system.svc_active(self.cfg.service):
            system.svc("restart", self.cfg.service)          # the watchdog sends the alerts
        if self.cfg.telegram_listen and tok:
            try:
                telegram.api(tok, "setMyCommands", {"commands": [{"command": c, "description": d}
                                                                 for c, d in telegram.COMMANDS]},
                             proxy=self.cfg.telegram_proxy)
            except OpError:
                pass
        event("telegram", f"Telegram bot saved{' (@' + name + ')' if name else ''}: {len(ids)} chat(s), "
                          f"alerts {'on' if self.cfg.telegram else 'off'}, commands {'on' if self.cfg.telegram_listen else 'off'}")
        return f"Saved{' @' + name if name else ''} · {len(ids)} chat(s)"

    def telegram_test(self, progress: Progress = _noop) -> str:
        n = telegram.send(self.cfg, "✅ Claude Lock is connected to this chat.\nSend /cl for the status.")
        return f"Test message sent to {n} chat(s)"

    def telegram_forget(self, progress: Progress = _noop) -> str:
        files.unlink(Path(os.path.expanduser(telegram.DEFAULT_ENV)))
        self.cfg.telegram = self.cfg.telegram_listen = False
        self.cfg.telegram_env = str(telegram.DEFAULT_ENV)
        config.save(self.cfg)
        self._bot_service()
        event("telegram", "Telegram bot removed")
        return "Bot removed"

    # ---------- token saver ----------
    def tokens_status(self) -> dict:
        try:
            return tokens.status(self.cfg.claude_settings)
        except Exception:
            return {}

    def tokens_on(self, mode: str | None = None, progress: Progress = _noop) -> str:
        with self._op("Turning the token saver on", progress) as report:
            msg = tokens.turn_on(self.cfg.claude_settings, mode, report)
        event("tokens", msg)
        return msg

    def tokens_off(self, remove: bool = False, progress: Progress = _noop) -> str:
        with self._op("Turning the token saver off", progress) as report:
            msg = tokens.turn_off(self.cfg.claude_settings, remove, report)
        event("tokens", msg)
        return msg

    def tokens_mode(self, mode: str, progress: Progress = _noop) -> str:
        msg = tokens.set_mode(mode)
        event("tokens", msg)
        return msg

    # ---------- learning ----------
    def learn_status(self) -> dict:
        try:
            return learn.status(self.cfg.claude_settings)
        except Exception:
            return {}

    def learn_on(self, mode: str | None = None, progress: Progress = _noop) -> str:
        with self._op("Turning learning on", progress) as report:
            msg = learn.turn_on(self.cfg.claude_settings, mode, report)
        event("learn", msg)
        return msg

    def learn_off(self, remove: bool = False, progress: Progress = _noop) -> str:
        with self._op("Turning learning off", progress) as report:
            msg = learn.turn_off(self.cfg.claude_settings, remove, report)
        event("learn", msg)
        return msg

    def learn_mode(self, mode: str, progress: Progress = _noop) -> str:
        msg = learn.set_mode(mode)
        event("learn", msg)
        return msg

    def learn_reset(self, progress: Progress = _noop) -> str:
        msg = learn.reset()
        event("learn", msg)
        return msg

    def learn_forget(self, n: int, progress: Progress = _noop) -> str:
        msg = learn.forget(int(n))
        event("learn", msg)
        return msg

    def _bot_service(self) -> None:
        unit = BOT_SERVICE_FILE
        if self.cfg.telegram_listen:
            if not system.WINDOWS:
                exe = system.self_cmd()[0]
                text = ("[Unit]\nDescription=Claude Lock Telegram bot: answers /cl commands\nAfter=network-online.target\n\n"
                        f"[Service]\nType=simple\nExecStart={exe} bot\nRestart=always\nRestartSec=10\n\n"
                        "[Install]\nWantedBy=default.target\n")
                unit.parent.mkdir(parents=True, exist_ok=True)
                if not unit.exists() or unit.read_text() != text:
                    unit.write_text(text)
                    system.svc("daemon-reload")
            system.svc("enable", telegram.SERVICE)
            system.svc("restart", telegram.SERVICE)
        elif system.WINDOWS or unit.exists():
            system.svc("disable", "--now", telegram.SERVICE)

    def answer(self, words: list[str]) -> str:
        """Plain-text answers for a chat: /cl, /cl sessions, /cl resume [id], /cl dismiss ID|all, /cl freeze|thaw|kill|exit."""
        cmd = (words[0] if words else "status").lstrip("/").lower()
        try:
            if cmd in ("status", "s", ""):
                s = self.snapshot()
                lv, title, detail = s.health
                ex = s.exit or {}
                out = [f"{dict(ok='🟢', bad='🔴', warn='🟡', off='⚪', busy='🔵')[lv]} {title}" + (f": {detail}" if detail else "")]
                if s.profile:
                    out.append(f"Profile: {s.profile.name}")
                if s.proxy and s.proxy.ok:
                    out.append(f"Proxy: {s.proxy.ms:.0f} ms")
                if s.wifi_lock:
                    out.append(f"Link: {s.link_name} only ({s.wifi_lock})")
                if ex.get("ip"):
                    out.append(f"Exit: {ex.get('country')} {ex.get('ip')}")
                out.append(f"Sessions: {len(s.sessions)} running"
                           + (f", {len(s.interrupted) + len(s.orphans)} interrupted" if s.interrupted or s.orphans else ""))
                return "\n".join(out)
            if cmd == "sessions":
                s = self.snapshot(check_proxy=False)
                out = []
                for x in s.sessions:
                    st = "❄ frozen" if x.frozen else "⚙ working" if x.status == "busy" else "· idle"
                    out.append(f"{st} — {x.label}\n   {x.short_cwd} · {x.where}"
                               + (f"\n   › {x.last_prompt[:120]}" if x.last_prompt else ""))
                for d in s.interrupted:
                    out.append(f"⏸ {d['id'][:8]} {d.get('label', '')} — {d.get('why', '')}  (/cl resume {d['id'][:8]})")
                return "\n".join(out) or "No sessions"
            if cmd == "resume":
                return self.resume_session(words[1]) if len(words) > 1 else self.resume_all()
            if cmd == "dismiss":
                if len(words) < 2:
                    return "Which one? /cl dismiss ID, or /cl dismiss all"
                return self.dismiss_all() if words[1].lower() == "all" else self.dismiss_session(words[1])
            if cmd in ("prompts", "approve", "deny", "yes", "no"):
                ps = remote.prompts(self.cfg)
                if cmd == "prompts" or len(words) < 2 and len(ps) != 1:
                    if not ps:
                        return "No session is waiting for an approval"
                    return "\n\n".join(f"#{i + 1} {p['label']}\n{p['question']}\n→ /cl approve {i + 1} · /cl deny {i + 1}"
                                       for i, p in enumerate(ps))
                n = int(words[1]) - 1 if len(words) > 1 and words[1].isdigit() else 0
                if not 0 <= n < len(ps):
                    return "No such prompt: /cl prompts lists them"
                return self.answer_prompt(ps[n]["id"], cmd in ("approve", "yes"))
            if cmd == "freeze":
                return self.freeze_sessions()
            if cmd == "thaw":
                return self.thaw_sessions()
            if cmd == "kill":
                return self.kill_sessions()
            if cmd == "usage":
                return usage.text(usage.report())
            if cmd == "exit":
                d = self.check_exit()
                return f"Exit: {d.get('country')} {d.get('ip')} via {d.get('colo')}" if d.get("ok") \
                    else f"Exit check failed: {d['error']}"
            if cmd == "tokens":
                sub = [w.lower() for w in words[1:]]
                if sub[:1] == ["on"]:
                    return self.tokens_on()
                if sub[:1] == ["off"]:
                    return self.tokens_off()
                if sub[:1] == ["mode"] or sub[:1] and sub[0] in tokens.MODES:
                    mode = sub[-1] if sub else ""
                    return self.tokens_mode(mode) if mode in tokens.MODES else \
                        "Modes: " + " · ".join(tokens.MODES)
                return tokens.summary(self.tokens_status())
            if cmd == "learn":
                sub = [w.lower() for w in words[1:]]
                if sub[:1] == ["on"]:
                    return self.learn_on()
                if sub[:1] == ["off"]:
                    return self.learn_off()
                if sub[:1] == ["reset"]:
                    return self.learn_reset() if sub[1:2] == ["yes"] else \
                        "This forgets everything Claude learned and cannot be undone. Send /cl learn reset yes"
                if sub[:1] == ["forget"]:
                    return self.learn_forget(int(sub[1])) if len(sub) > 1 and sub[1].isdigit() else \
                        "Which one? /cl learn lists them: /cl learn forget <n>"
                if sub[:1] == ["mode"] or sub[:1] and sub[0] in learn.MODES:
                    mode = sub[-1] if sub else ""
                    return self.learn_mode(mode) if mode in learn.MODES else "Modes: " + " · ".join(learn.MODES)
                return learn.summary(self.learn_status())
            if cmd == "report":
                return self.report_text()
            if cmd in ("connect", "on"):
                return self.lock_on()
            if cmd == "history":
                h = self.history(24)
                ok_ = sum(d["ok"] for d in h)
                fail = sum(d["fail"] for d in h)
                return f"Last 24 h: {100 * ok_ / max(1, ok_ + fail):.2f}% up" if h else "No history yet"
            return ("Claude Lock commands:\n/cl — status\n/cl connect\n/cl report — the last 24 hours\n/cl sessions\n/cl resume [id]\n/cl dismiss ID · /cl dismiss all\n/cl freeze · /cl thaw\n"
                    "/cl kill\n/cl exit — exit IP and country\n/cl history\n/cl usage — tokens per day and project\n/cl prompts — approvals waiting\n"
                    "/cl approve [n] · /cl deny [n]\n/cl tokens — token saver · /cl tokens on|off|<mode>\n"
                    "/cl learn — what Claude learned · /cl learn on|off|frozen|reset · /cl learn forget <n>")
        except OpError as e:
            return f"✗ {e}"

    # ---------- kill-switch ----------
    def killswitch_on(self, progress: Progress = _noop) -> str:
        with self._op("Adding the kill-switch", progress):
            system.killswitch_apply(self.cfg.block_ranges)
            if not self.cfg.kill_switch:
                self.cfg.kill_switch = True
                config.save(self.cfg)
            event("lock", f"{system.KS_LABEL} on")
            return f"Direct packets to Anthropic are now rejected by {system.KS_BY}"

    def killswitch_off(self, progress: Progress = _noop) -> str:
        with self._op("Removing the kill-switch", progress):
            system.killswitch_remove()
            self.cfg.kill_switch = False
            config.save(self.cfg)
            event("unlock", f"{system.KS_LABEL} off")
            return f"{system.KS_LABEL} removed"

    # ---------- exit check ----------
    def check_exit(self) -> dict:
        e = system.exit_check(self.cfg.proxy, self.cfg.exit_check_url)
        old = self.exit_state() or {}
        d = {"at": e.at, "ok": e.ok, "ip": e.ip or old.get("ip", ""), "country": e.country or old.get("country", ""),
             "colo": e.colo, "error": e.error, "bad": e.ok and e.country.upper() in
             {c.upper() for c in self.cfg.blocked_countries}, "since": old.get("since", e.at)}
        if e.ok and old.get("ip") and old.get("ip") != e.ip:
            d["since"] = e.at
            d["prev"] = f"{old.get('ip')} ({old.get('country')})"
        if not e.ok:
            d["bad"] = old.get("bad", False)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        files.write_text(EXIT_STATE, json.dumps(d))
        return d

    def set_profile(self, pid: int, progress: Progress = _noop, restart_watchdog: bool = True) -> str:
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
                if restart_watchdog and self.cfg.service and system.svc_active(self.cfg.service):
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
            with self._op("Moving the link lock", progress) as report:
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

    # ---------- sessions ----------
    def kill_sessions(self, progress: Progress = _noop) -> str:
        live = sessions.live()
        sessions.remember(live, "killed by hand", auto=False)
        n = sessions.kill()
        if n:
            event("kill", f"Killed {n} Claude process(es) by hand")
        return f"Killed {n} Claude process(es); they can be resumed from the list" if n else "No Claude sessions running"

    def kill_session(self, pid: int, progress: Progress = _noop) -> str:
        s = next((x for x in sessions.live() if x.pid == pid), None)
        if not s:
            raise OpError(f"No Claude session with PID {pid}")
        sessions.remember([s], "killed by hand", auto=False)
        sessions.kill([pid])
        event("kill", f"Killed session {s.label} (PID {pid})")
        return f"Killed {s.label}"

    def freeze_session(self, pid: int, progress: Progress = _noop) -> str:
        s = next((x for x in sessions.live() if x.pid == pid), None)
        if not s:
            raise OpError(f"No Claude session with PID {pid}")
        if not sessions.freeze([pid]):
            return f"{s.label} is already frozen"
        event("freeze", f"Froze {s.label} (PID {pid}) by hand")
        return f"Froze {s.label}"

    def thaw_session(self, pid: int, progress: Progress = _noop) -> str:
        s = next((x for x in sessions.live() if x.pid == pid), None)
        if not s:
            raise OpError(f"No Claude session with PID {pid}")
        if not sessions.thaw([pid]):
            return f"{s.label} was not frozen"
        event("up", f"Unfroze {s.label} (PID {pid}) by hand")
        return f"Unfroze {s.label}"

    def answer_prompt(self, tmux_id: str, yes: bool, progress: Progress = _noop) -> str:
        p = next((x for x in remote.prompts(self.cfg) if x["id"] == tmux_id or x["key"] == tmux_id), None)
        if not p:
            raise OpError("That session is no longer waiting for an answer")
        msg = remote.answer(p["id"], yes) if p.get("ask") else sessions.answer(p["id"], yes)
        event("resume", f"{p['label']}: {msg.lower()} — {p['question'].splitlines()[0 if p.get('ask') else -1][:120]}")
        return msg

    def freeze_sessions(self, progress: Progress = _noop) -> str:
        n = len(sessions.freeze())
        if n:
            event("freeze", f"Froze {n} Claude process(es) by hand")
        return f"Froze {n} Claude process(es)" if n else "Nothing to freeze"

    def thaw_sessions(self, progress: Progress = _noop) -> str:
        if not system.proxy_check(self.cfg.proxy, self.cfg.check_url).ok and self.throne.rule_profile_id():
            raise OpError("The proxy is down: unfreezing now would only make Claude fail")
        n = sessions.thaw()
        if n:
            event("up", f"Unfroze {n} Claude process(es) by hand")
        return f"Unfroze {n} Claude process(es)" if n else "Nothing is frozen"

    def resume_session(self, sid: str, progress: Progress = _noop, prompt: str | None = "default") -> str:
        known = {d["id"]: d for d in sessions.interrupted()}
        known.update({o.id: {"id": o.id, "cwd": o.cwd, "label": o.label} for o in sessions.orphans()})
        hits = [k for k in known if k.startswith(sid)]
        if len(hits) != 1:
            raise OpError(f"{'No' if not hits else 'More than one'} interrupted session matches '{sid}'")
        d = known[hits[0]]
        if any(x.id == d["id"] for x in sessions.live()):
            sessions.forget(d["id"])
            raise OpError("That session is already running again")
        msg = sessions.resume(d["id"], d["cwd"], self.cfg,
                              self.cfg.resume_prompt if prompt == "default" else prompt, d.get("label", ""))
        event("resume", msg)
        return msg

    def resume_all(self, progress: Progress = _noop, only_auto: bool = False) -> str:
        """Resume every interrupted session (only_auto: those the watchdog killed mid-task)."""
        live_ids = {x.id for x in sessions.live()}
        done, skipped = [], []
        for d in sessions.interrupted():
            if d["id"] in live_ids:
                sessions.forget(d["id"])
                continue
            if only_auto and not d.get("auto"):
                continue
            if only_auto and time.time() - d.get("killed", 0) > 7200:
                continue
            if only_auto and sessions.recent_resumes(d["id"]) >= self.cfg.resume_max:
                skipped.append(d.get("label") or d["id"][:8])
                sessions.forget(d["id"])
                continue
            try:
                done.append(sessions.resume(d["id"], d["cwd"], self.cfg, self.cfg.resume_prompt, d.get("label", "")))
            except OpError as e:
                skipped.append(f"{d.get('label') or d['id'][:8]} ({e})")
        if done:
            alert(self.cfg, "resume", f"Resumed {len(done)} session(s)", "\n".join(done), urgent=False)
        if skipped:
            alert(self.cfg, "resume", "Not resumed automatically",
                  "Interrupted again and again, or failed: " + ", ".join(skipped) + ". Resume them by hand.")
        return f"Resumed {len(done)} session(s)" + (f", skipped {len(skipped)}" if skipped else "")

    def _stopped(self) -> dict[str, str]:
        """{id: label} of everything on the Interrupted list."""
        live = {x.id for x in sessions.live()}
        res = {o.id: o.label for o in sessions.orphans() if o.id not in live}
        return res | {d["id"]: d.get("label") or d["id"][:8] for d in sessions.interrupted()}

    def dismiss_session(self, sid: str, progress: Progress = _noop) -> str:
        """Take one session off the Interrupted list; its conversation stays."""
        known = self._stopped()
        hits = [k for k in known if sid and k.startswith(sid)]
        if len(hits) != 1:
            raise OpError(f"{'No' if not hits else 'More than one'} interrupted session matches '{sid}'")
        sessions.dismiss(hits)
        event("resume", f"Dismissed {known[hits[0]]}")
        return f"Dismissed {known[hits[0]]}"

    def dismiss_all(self, progress: Progress = _noop) -> str:
        known = self._stopped()
        if not known:
            return "Nothing is interrupted"
        sessions.dismiss(list(known))
        msg = f"Dismissed {len(known)} interrupted session{'s' if len(known) != 1 else ''}"
        event("resume", msg)
        return msg

    # ---------- history ----------
    @staticmethod
    def history(hours: int = 24) -> list[dict]:
        cut = time.time() - hours * 3600
        res = []
        try:
            with HISTORY.open(encoding="utf-8") as f:
                for ln in f:
                    try:
                        d = json.loads(ln)
                    except ValueError:
                        continue
                    if d.get("t", 0) >= cut:
                        res.append(d)
        except OSError:
            pass
        return res

    @staticmethod
    def hourly(hist: list[dict], hours: int = 24) -> list[dict]:
        """[{t, up (0..1 or None), ms}] per hour, oldest first."""
        now = int(time.time() // 3600 * 3600)
        buckets = {now - i * 3600: [0, 0, 0.0, 0] for i in range(hours)}
        for d in hist:
            b = buckets.get(int(d["t"] // 3600 * 3600))
            if b is None:
                continue
            b[0] += d.get("ok", 0)
            b[1] += d.get("fail", 0)
            if d.get("ms"):
                b[2] += d["ms"] * d.get("ok", 0)
                b[3] += d.get("ok", 0)
        return [{"t": t, "up": (b[0] / (b[0] + b[1])) if b[0] + b[1] else None,
                 "ms": (b[2] / b[3]) if b[3] else None} for t, b in sorted(buckets.items())]

    def per_profile(self, hist: list[dict]) -> list[dict]:
        agg: dict = {}
        for d in hist:
            a = agg.setdefault(d.get("p"), [0, 0, 0.0])
            a[0] += d.get("ok", 0)
            a[1] += d.get("fail", 0)
            a[2] += (d.get("ms") or 0) * d.get("ok", 0)
        names = {p.id: p.name for p in self.throne.profiles()}
        return sorted(({"id": k, "name": names.get(k, str(k)), "up": a[0] / max(1, a[0] + a[1]),
                        "ms": a[2] / a[0] if a[0] else None, "checks": a[0] + a[1]} for k, a in agg.items()),
                      key=lambda x: -x["checks"])

    @staticmethod
    def _record(bucket: dict) -> None:
        if not bucket.get("ok") and not bucket.get("fail"):
            return
        d = {"t": bucket["t"], "ok": bucket["ok"], "fail": bucket["fail"], "p": bucket.get("p"),
             "if": bucket.get("if"), "ms": round(bucket["ms"] / bucket["ok"]) if bucket["ok"] else None}
        d.update({k: bucket[k] for k in ("cc", "off") if bucket.get(k)})       # the country it came out in; no network: not the profile's fault
        try:
            files.append_text(HISTORY, json.dumps(d) + "\n")
            if HISTORY.stat().st_size > 1_500_000:          # ~ two weeks of minutes
                files.write_text(HISTORY, "\n".join(files.read_text(HISTORY).splitlines()[-14 * 1440:]) + "\n")
        except OSError:
            pass

    def _to_the_healthiest(self, tried: set[int], was: str, say: Callable[[str], None]) -> set[int]:
        """The route is down: on to the best profile that was not tried yet. Returns those that were."""
        d = routes.measure(self)
        if routes.offline(d):
            say("no server answers at all: it is the internet, not the profile")
            return tried
        tried = tried | {self.pinned_id()}
        x = routes.best(self, d, tried)
        if not x and len(tried) > 1:               # all of them once: from the start, the first one may be back
            tried = {self.pinned_id()}
            x = routes.best(self, d, tried)
        if not x:
            say("no other profile to go to")
            return tried
        say(f"smart route: {was} → {x['id']} ({x['name']}): {routes.says(x)}")
        tried.add(x["id"])
        try:
            self.set_profile(x["id"], restart_watchdog=False)
        except OpError as e:
            say(f"failover failed: {e}")
            event("failover", f"Switching to {x['name']} failed: {e}")
            return tried
        alert(self.cfg, "failover", "Switched profile", f"Profile {was} stayed down, Claude now tries {x['name']}: {routes.says(x)}")
        return tried

    # ---------- watchdog ----------
    def watch(self, dry_run: bool = False) -> None:
        """Check the route every few seconds. When it drops: freeze (or kill) Claude; when it is back:
        thaw, or resume what was killed mid-task. Also: reconnect the locked link, fail over to backup
        profiles, check the exit country. dry_run: report only, never touch a process or Throne."""
        cfg = self.cfg
        self.is_watchdog = True
        mode = "kill" if cfg.on_drop == "kill" else "freeze"
        fz = sessions.frozen_state()
        fails, oks = 0, 0
        down = bool(fz.get("pids"))                  # a previous watchdog left sessions frozen
        down_since = fz.get("since", time.time())
        killed_at = 0.0
        starts, last_start = 0, 0.0                # Throne started by us in this outage
        last_exit, last_reconnect, last_failover, last_ks = 0.0, 0.0, 0.0, 0.0
        told: set[str] = set()                    # approval prompts already announced
        ring: list[int] = []
        tried: set[int] = set()                   # smart route: profiles of this outage that did not help
        came_out = (0, "")                        # (profile, country) of the last exit check
        bucket = {"t": int(time.time() // 60 * 60), "ok": 0, "fail": 0, "ms": 0.0}

        def label() -> str:
            p = self.throne.profile(self.pinned_id())
            return f"{p.id} ({p.name})" if p else str(self.pinned_id())

        def say(msg: str) -> None:
            print(f"[claude-lock] {msg}", flush=True)

        say(f"watchdog started{' (DRY RUN, never acts)' if dry_run else ''}: profile {label()} via {cfg.proxy}, "
            f"every {cfg.interval}s, {mode} after {cfg.fails_to_kill} fails"
            + (f" (kill after {cfg.freeze_max}s frozen)" if mode == "freeze" else "")
            + (f", failover {cfg.failover_profiles}" if cfg.failover_profiles else ""))
        hb = STATE_DIR / "watchdog-dry.json" if dry_run else WATCHDOG_STATE
        if cfg.smart_route and not dry_run:
            routes.Measurer(self).start()
        while True:
            try:
                if time.time() - MAINTENANCE.stat().st_mtime < 180:
                    fails = 0
                    try:
                        files.write_text(hb, json.dumps({"at": time.time(), "ok": True, "paused": True, "fails": 0,
                                                  "down": down, "mode": mode}))
                    except OSError:
                        pass
                    time.sleep(1)
                    continue
            except OSError:
                pass

            now = time.time()
            chk = system.proxy_check(cfg.proxy, cfg.check_url)
            ex = self.exit_state() or {}
            if chk.ok and now - last_exit > (cfg.exit_check_every if not ex.get("bad") else 30):
                last_exit = now
                old = ex
                ex = self.check_exit()
                if ex.get("ok"):
                    came_out = (self.pinned_id(), ex.get("country", ""))
                    if ex.get("bad") and not old.get("bad"):
                        msg = f"Claude comes out in {ex['country']} ({ex['ip']}), which is a blocked region"
                        say(msg)
                        if not dry_run:
                            alert(cfg, "exit", "Wrong exit country", msg)
                    elif ex.get("prev") and ex.get("since") == ex.get("at"):
                        msg = f"Exit IP changed: {ex['prev']} → {ex['ip']} ({ex['country']})"
                        say(msg)
                        if not dry_run:
                            event("exit", msg)
            if cfg.kill_switch and not dry_run and now - last_ks > 60:
                last_ks = now
                gone = system.killswitch_active(cfg.block_ranges) is False
                if gone or not system.killswitch_current(cfg.block_ranges):      # or an older version wrote it
                    if system.killswitch_apply(cfg.block_ranges, interactive=False) and \
                            system.killswitch_active(cfg.block_ranges) is not False:
                        event("lock", f"{system.KS_LABEL} " + ("was missing: loaded it again" if gone else "updated"))
                        say("kill-switch " + ("reloaded" if gone else "updated"))
                    else:                          # no cached sudo, or it does not take: retry hourly
                        last_ks = now + 3540
                        say(f"kill-switch {'missing' if gone else 'from an older version'} and could not be reloaded without administrator rights")
            if not dry_run:
                try:
                    ps = [p for p in remote.prompts(cfg) if not p.get("ask")]     # those the phone API announces
                except Exception:
                    ps = []
                for i, pr in enumerate(ps):
                    if pr["key"] not in told:
                        told.add(pr["key"])
                        alert(cfg, "prompt", f"{pr['label']} is waiting for your approval",
                              pr["question"][-600:] + f"\n\nApprove in the app or phone, or /cl approve {i + 1}")
                told &= {pr["key"] for pr in ps}
            if cfg.daily_report and not dry_run:
                try:
                    self._daily_report(now)
                except Exception as e:             # a report must never stop the watchdog
                    say(f"daily report failed: {e}")
            bad_exit = cfg.freeze_on_bad_exit and bool(ex.get("bad"))
            healthy = chk.ok and not bad_exit

            mk = int(now // 60 * 60)
            if mk != bucket["t"]:
                if not dry_run:
                    self._record(bucket)
                ll = self.link_lock()
                bucket = {"t": mk, "ok": 0, "fail": 0, "ms": 0.0, "p": self.pinned_id(), "if": ll and ll["iface"]}
            bucket.setdefault("p", self.pinned_id())
            if came_out[0] == bucket["p"]:
                bucket["cc"] = came_out[1]
            elif came_out[0]:                      # another profile since then: ask again, once
                last_exit, came_out = 0.0, (0, "")
            if chk.ok:
                bucket["ok"] += 1
                bucket["ms"] += chk.ms or 0
            else:
                bucket["fail"] += 1
                ll = self.link_lock()
                if not (system.iface_up(ll["iface"]) if ll else system.default_iface()):
                    bucket["off"] = True

            if healthy:
                fails, oks, starts = 0, oks + 1, 0
            else:
                fails, oks = fails + 1, 0

            if not down and fails >= cfg.fails_to_kill:
                down, down_since, ring, tried = True, now, [], set()
                ll = self.link_lock()
                if bad_exit:
                    why = f"exit in a blocked country ({ex.get('country')}, {ex.get('ip')})"
                elif ll and not system.iface_up(ll["iface"]):
                    why = f"{KIND_NAME.get(ll.get('kind'), 'Wi-Fi')} {ll['iface']} is down (Claude is locked to it)"
                else:
                    why = f"Throne profile {label()} or the internet is down ({chk.error})"
                n = len(sessions.live())
                act = "freezing" if mode == "freeze" else "killing"
                say(f"route failed {fails}x: {why}: {act} {n} Claude session(s)")
                if not dry_run:
                    alert(cfg, "down", "Claude route down",
                          f"{why}. " + (f"{n} session(s) frozen, they continue by themselves when it is back."
                                        if mode == "freeze" else f"{n} session(s) killed, they are reopened when it is back."))

            if down and not healthy:
                if not dry_run:
                    if mode == "freeze" and now - down_since < cfg.freeze_max:
                        new = sessions.freeze()
                        if new:
                            say(f"froze {len(new)} Claude process(es): PID {', '.join(map(str, new))}")
                            event("freeze", f"Watchdog froze {len(new)} Claude process(es)")
                    else:
                        live = sessions.live()
                        if live:
                            sessions.remember(live, "route down", auto=cfg.auto_resume)
                            n = sessions.kill([x.pid for x in live if x.pid])
                            killed_at = now
                            say(f"killed {n} Claude process(es)")
                            if mode == "freeze":
                                alert(cfg, "kill", "Frozen too long",
                                      f"The route has been down {int((now - down_since) // 60)} min, so {n} session(s) were "
                                      "closed. The ones in the middle of a task reopen by themselves when it is back.")
                            else:
                                event("kill", f"Watchdog killed {n} Claude process(es)")
                # Throne itself is gone (closed, crashed, or not started after a login): the 10 s let an autostart win
                if (cfg.auto_connect and not dry_run and starts < 5 and now - down_since >= 10 and now - last_start > 30 and not _op_busy()
                        and not self.throne.running() and self.throne.rule_profile_id() is not None):
                    starts, last_start = starts + 1, now
                    try:
                        say(self.start_throne())
                    except Exception as e:         # busy, or no desktop to start it on yet: try again
                        say(f"could not start Throne: {e}")
                        if starts == 5:
                            event("throne", f"Throne could not be started: {e}")
                # the locked link dropped: try to bring it back
                ll = self.link_lock()
                if ll and cfg.auto_reconnect and not system.iface_up(ll["iface"]) and now - last_reconnect > 30:
                    last_reconnect = now
                    say(f"reconnecting {ll['iface']}…")
                    if not dry_run and system.link_up(ll["iface"]):
                        event("link", f"Reconnected {ll['iface']}")
                # the profile stays down while the link is fine: try the next one
                elif cfg.smart_route:
                    wait = min(routes.NEXT, cfg.failover_after) if tried else cfg.failover_after
                    if (not dry_run and not bad_exit and now - down_since >= cfg.failover_after and now - last_failover >= wait and self.throne.running()
                            and not _op_busy() and system.default_iface() and (not ll or system.iface_up(ll["iface"]))):
                        last_failover = now
                        try:
                            tried = self._to_the_healthiest(tried, label(), say)
                        except Exception as e:     # noqa: BLE001  (never let it stop the watchdog)
                            say(f"failover failed: {e}")
                            event("failover", f"Switching the profile failed: {e}")
                        last_failover = time.time()    # the measuring and the switch took a while themselves
                elif (cfg.failover_profiles and not bad_exit and now - down_since >= cfg.failover_after
                      and now - last_failover >= cfg.failover_after and self.throne.running()
                      and (not ll or system.iface_up(ll["iface"]))):
                    cur = self.pinned_id()
                    if not ring:
                        ring = [cur] + [p for p in cfg.failover_profiles if p != cur]
                    nxt = ring[(ring.index(cur) + 1) % len(ring)] if cur in ring else ring[0]
                    last_failover = now
                    if nxt != cur and self.throne.profile(nxt):
                        say(f"failover: {cur} → {nxt}")
                        if not dry_run:
                            try:
                                self.set_profile(nxt, restart_watchdog=False)
                                p = self.throne.profile(nxt)
                                alert(cfg, "failover", "Switched profile",
                                      f"Profile {label()} stayed down, Claude now tries {p.name if p else nxt}")
                            except OpError as e:
                                say(f"failover failed: {e}")
                                event("failover", f"Failover to {nxt} failed: {e}")

            elif down and healthy and oks >= cfg.ok_to_recover:
                down = False
                n = 0 if dry_run else sessions.thaw()
                msg = f"Route is back ({label()}, {chk.ms:.0f} ms) after {int(now - down_since)} s."
                if n:
                    msg += f" {n} frozen session(s) carry on."
                say(msg)
                if not dry_run:
                    alert(cfg, "up", "Claude route is back", msg, urgent=False)
                    if cfg.auto_resume and (killed_at or any(d.get("auto") for d in sessions.interrupted())):
                        try:
                            r = self.resume_all(only_auto=True)
                            say(r)
                        except Exception as e:     # never let a resume problem stop the watchdog
                            say(f"resume failed: {e}")
                killed_at = 0.0

            try:
                files.write_text(hb, json.dumps({"at": time.time(), "ok": chk.ok, "ms": chk.ms, "fails": fails,
                                          "down": down, "mode": mode, "since": down_since if down else None,
                                          "frozen": len(sessions.frozen_state().get("pids", [])) if down else 0}))
            except OSError:
                pass
            time.sleep(cfg.interval)


def die(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(1)
