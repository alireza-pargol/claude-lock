"""Settings: built-in defaults, overridden by ~/.config/claude-lock/config.toml."""
from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from . import files

WINDOWS = os.name == "nt"
HOME = Path.home()
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "claude-lock"
CONFIG_FILE = CONFIG_DIR / "config.toml"
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local" / "state")) / "claude-lock"
RULES_FILE = Path(__file__).with_name("rules.json")
RULES = json.loads(files.read_text(RULES_FILE))
# list settings that come from rules.json: the config may only ADD to them, so a new domain in the
# rules reaches every install (and the phone) even if an old config.toml copied the old list
RULE_LISTS = ("domains_suffix", "hosts_names", "block_ranges", "blocked_countries")


@dataclass
class Config:
    # Throne
    throne_dir: str = "" if WINDOWS else "/opt/Throne"          # Windows: "" finds it by itself
    throne_db: str = "" if WINDOWS else str(HOME / ".config/Throne/config/throne.db")
    route_profile_id: int = 0                 # 0: the route profile Throne is using
    rule_name: str = "Claude lock (pinned)"
    profile_id: int = 0                       # fallback when the rule is absent (0: not chosen yet)
    proxy: str = "http://127.0.0.1:2080"      # Throne mixed inbound

    # Claude
    claude_settings: str = str(HOME / ".claude/settings.json")
    check_url: str = "https://api.anthropic.com/"
    no_proxy: str = ("localhost,127.0.0.0/8,::1,10.0.0.0/8,172.16.0.0/12,"
                     "192.168.0.0/16")
    domains_suffix: list = field(default_factory=lambda: list(RULES["domains_suffix"]))
    hosts_names: list = field(default_factory=lambda: list(RULES["hosts_names"]))

    # start Throne and connect by itself: when the app opens and when Throne is not running, while the lock is on
    auto_connect: bool = True
    # one summary a day (notification, and Telegram when alerts are on), at this hour of local time
    tray: bool = True                         # icon beside the clock; closing the window keeps the app there
    daily_report: bool = False
    daily_report_hour: int = 21

    # watchdog
    service: str = "claude-lock.service"
    interval: int = 4                         # seconds between checks
    fails_to_kill: int = 2                    # consecutive failed checks before acting
    on_drop: str = "freeze"                   # "freeze": pause Claude, let it carry on in place; "kill"
    freeze_max: int = 600                     # seconds frozen before falling back to kill + auto-resume
    ok_to_recover: int = 3                    # consecutive good checks before thawing / resuming

    # sessions
    auto_resume: bool = True                  # reopen sessions that were killed in the middle of a task
    resume_in: str = "auto"                   # "auto" | "gnome-terminal" | "konsole" | "tmux" | "tmux+terminal"
                                              # Windows: "auto" (your default terminal) | "wt" | "console"
    resume_prompt: str = ("The previous run of this session was cut off because the network route "
                          "dropped. Check what was already done, then continue the task from where it stopped.")
    resume_max: int = 3                       # auto-resumes per session within 30 min before giving up

    # link lock: Claude over one link, the rest of the system over the other
    reroute_rest: bool = True                 # move the default route off Claude's link when the other is up
    auto_reconnect: bool = True               # bring the locked link back up when it drops

    # failover: other Throne profiles to try when the pinned one stays down
    failover_profiles: list = field(default_factory=list)
    failover_after: int = 60                  # seconds down before switching
    smart_route: bool = False                 # measure the profiles all the time, and after a drop go to the healthiest

    # exit check: where Claude's traffic really comes out (Cloudflare trace through the proxy)
    exit_check_url: str = "https://claude.ai/cdn-cgi/trace"
    exit_check_every: int = 300
    blocked_countries: list = field(default_factory=lambda: list(RULES["blocked_countries"]))
    freeze_on_bad_exit: bool = True           # treat an exit in a blocked country like a dropped route

    # kernel kill-switch: nftables (Windows: the firewall) rejects any direct packet to Anthropic's API ranges
    kill_switch: bool = True
    block_ranges: list = field(default_factory=lambda: list(RULES["block_ranges"]))

    # Windows: the address in Throne's tunnel that a phone's traffic may leave from ("" = none); set by the Tailscale button
    phone_through: str = ""

    # phone app: HTTPS API on this computer (pair with a QR code)
    api_enabled: bool = False
    api_port: int = 8743
    # control Claude's sessions from the phone: only ever switched on at this computer (it installs hooks)
    remote_sessions: bool = False
    # tasks for projects, given from the phone; projects are found below the folders you trust in Claude Code and these
    project_dirs: list = field(default_factory=list)
    tasks_at_once: int = 2                    # how many run at the same time; the rest waits in line
    remote_notify_after: int = 10             # seconds a question stays unanswered before the phone is told

    # Telegram: your own bot (set it up in the app or with `claude-lock telegram setup`)
    telegram: bool = False                    # send alerts
    telegram_env: str = str(CONFIG_DIR / "telegram.env")      # private file: TOKEN= and CHAT_ID=a,b
    telegram_listen: bool = False             # answer /cl commands (only one program may read a bot)
    telegram_forward: str = ""                # shell command for every other message (env TG_TEXT, TG_CHAT, TG_UPDATE)
    telegram_proxy: str = ""                  # e.g. http://127.0.0.1:2080 if Telegram is blocked

    @property
    def proxy_port(self) -> int:
        m = re.search(r":(\d+)/?$", self.proxy)
        return int(m.group(1)) if m else 2080

    @property
    def db(self) -> Path:
        if WINDOWS and not self.throne_db:
            from . import system
            return system.find_throne(self.throne_dir).db
        return Path(os.path.expanduser(self.throne_db))


def _migrate_profile_id() -> int | None:
    """Read PROFILE_ID from the old bash claude-lock, if it is still around."""
    for p in (STATE_DIR / "claude-lock.sh.legacy", HOME / ".local/bin/claude-lock"):
        try:
            m = re.search(r"^PROFILE_ID=(\d+)", files.read_text(p, errors="ignore"), re.M)
            if m:
                return int(m.group(1))
        except OSError:
            pass
    return None


def load() -> Config:
    cfg = Config()
    if CONFIG_FILE.exists():
        data = tomllib.loads(files.read_text(CONFIG_FILE))
        for f in fields(Config):
            if f.name in data:
                v = data[f.name]
                if f.name in RULE_LISTS and isinstance(v, list):
                    v = list(RULES[f.name]) + [x for x in v if x not in RULES[f.name]]
                setattr(cfg, f.name, v)
    else:
        pid = _migrate_profile_id()
        if pid:
            cfg.profile_id = pid
        if WINDOWS:                    # Throne's port as the user set it there
            from . import system
            cfg.proxy = system.throne_proxy(cfg.db) or cfg.proxy
        save(cfg)
    return cfg


def _toml(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml(x) for x in v) + "]"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def save(cfg: Config) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    lines = ["# claude-lock settings. Edit freely; missing keys use the built-in defaults.", ""]
    for f in fields(Config):
        v = getattr(cfg, f.name)
        if f.name in RULE_LISTS:          # keep only what the user added; the rest comes from rules.json
            extra = [x for x in v if x not in RULES[f.name]]
            if not extra:
                lines.append(f"# {f.name}: from rules.json; list extra entries here to add to them")
                continue
            v = extra
        lines.append(f"{f.name} = {_toml(v)}")
    tmp = CONFIG_FILE.with_suffix(".tmp")
    files.write_text(tmp, "\n".join(lines) + "\n")
    files.replace(tmp, CONFIG_FILE)
