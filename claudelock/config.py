"""Settings: built-in defaults, overridden by ~/.config/claude-lock/config.toml."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

HOME = Path.home()
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "claude-lock"
CONFIG_FILE = CONFIG_DIR / "config.toml"
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local" / "state")) / "claude-lock"


@dataclass
class Config:
    # Throne
    throne_dir: str = "/opt/Throne"
    throne_db: str = str(HOME / ".config/Throne/config/throne.db")
    route_profile_id: int = 2                 # route profile "Bypass Iran"
    rule_name: str = "Claude lock (pinned)"
    profile_id: int = 22                      # fallback when the rule is absent
    proxy: str = "http://127.0.0.1:2080"      # Throne mixed inbound

    # Claude
    claude_settings: str = str(HOME / ".claude/settings.json")
    check_url: str = "https://api.anthropic.com/"
    no_proxy: str = ("localhost,127.0.0.0/8,::1,10.0.0.0/8,172.16.0.0/12,"
                     "192.168.0.0/16")
    domains_suffix: list = field(default_factory=lambda: [
        "anthropic.com", "claude.ai", "claude.com", "claudeusercontent.com", "clau.de"])
    hosts_names: list = field(default_factory=lambda: [
        "claude.ai", "www.claude.ai", "api.claude.ai", "downloads.claude.ai", "code.claude.com",
        "claude.com", "www.claude.com", "platform.claude.com", "anthropic.com", "www.anthropic.com",
        "api.anthropic.com", "console.anthropic.com", "statsig.anthropic.com",
        "mcp-proxy.anthropic.com", "docs.anthropic.com", "support.anthropic.com",
        "status.anthropic.com", "claudeusercontent.com"])

    # watchdog
    service: str = "claude-lock.service"
    interval: int = 4                         # seconds between checks
    fails_to_kill: int = 2                    # consecutive failed checks before acting
    on_drop: str = "freeze"                   # "freeze": pause Claude (SIGSTOP), resume it in place; "kill"
    freeze_max: int = 600                     # seconds frozen before falling back to kill + auto-resume
    ok_to_recover: int = 3                    # consecutive good checks before thawing / resuming

    # sessions
    auto_resume: bool = True                  # reopen sessions that were killed in the middle of a task
    resume_in: str = "auto"                   # "auto" | "gnome-terminal" | "konsole" | "tmux" | "tmux+terminal"
    resume_prompt: str = ("The previous run of this session was cut off because the network route "
                          "dropped. Check what was already done, then continue the task from where it stopped.")
    resume_max: int = 3                       # auto-resumes per session within 30 min before giving up

    # link lock: Claude over one link, the rest of the system over the other
    reroute_rest: bool = True                 # move the default route off Claude's link when the other is up
    auto_reconnect: bool = True               # bring the locked link back up with nmcli when it drops

    # failover: other Throne profiles to try when the pinned one stays down
    failover_profiles: list = field(default_factory=list)
    failover_after: int = 60                  # seconds down before switching

    # exit check: where Claude's traffic really comes out (Cloudflare trace through the proxy)
    exit_check_url: str = "https://claude.ai/cdn-cgi/trace"
    exit_check_every: int = 300
    blocked_countries: list = field(default_factory=lambda: [
        "IR", "CN", "RU", "KP", "SY", "CU", "BY", "HK", "MO", "VE"])
    freeze_on_bad_exit: bool = True           # treat an exit in a blocked country like a dropped route

    # kernel kill-switch: nftables rejects any direct packet to Anthropic's API ranges
    kill_switch: bool = True
    block_ranges: list = field(default_factory=lambda: ["160.79.104.0/23", "2607:6bc0::/48"])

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
        return Path(os.path.expanduser(self.throne_db))


def _migrate_profile_id() -> int | None:
    """Read PROFILE_ID from the old bash claude-lock, if it is still around."""
    for p in (STATE_DIR / "claude-lock.sh.legacy", HOME / ".local/bin/claude-lock"):
        try:
            m = re.search(r"^PROFILE_ID=(\d+)", p.read_text(errors="ignore"), re.M)
            if m:
                return int(m.group(1))
        except OSError:
            pass
    return None


def load() -> Config:
    cfg = Config()
    if CONFIG_FILE.exists():
        data = tomllib.loads(CONFIG_FILE.read_text())
        for f in fields(Config):
            if f.name in data:
                setattr(cfg, f.name, data[f.name])
    else:
        pid = _migrate_profile_id()
        if pid:
            cfg.profile_id = pid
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
    lines += [f"{f.name} = {_toml(getattr(cfg, f.name))}" for f in fields(Config)]
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    tmp.replace(CONFIG_FILE)
