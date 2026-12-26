"""Learning: installs the tailor mod into Claude Code and talks to it through two files.

learn.json       written here on a user action: {"mode", "resetAt", "forget": [rule ids]}; the mod reads it
learn-live.json  written by the mod after it learns or changes a rule: the rules, sessions, the trend
learn-own.json   whether claude-lock installed the mod, and which other copy it disabled

What the mod learned lives in Claude Code's own plugin store (plugins/store/tailor_*.json under
the Claude Code configuration folder). `reset` and `remove` delete it there too, and running
sessions drop their copy at the next look.

The mod runs wherever Claude Code runs (terminal, the desktop app's Code tab, VS Code,
`claude -p`, SSH, Remote Control). claude.ai in a browser, the desktop app's Chat tab and
the phone app take no plugins, so nothing here reaches them.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from . import files, modkit
from .config import STATE_DIR
from .modkit import MARKET, read_json as _read, write_json as _write
from .sessions import CLAUDE_DIR
from .system import OpError

PLUGIN = "tailor"
ID = f"{PLUGIN}@{MARKET}"
MOD_DIR = modkit.MARKET_DIR / PLUGIN
SHARED = STATE_DIR / "learn.json"
LIVE = STATE_DIR / "learn-live.json"
OWN = STATE_DIR / "learn-own.json"
MODES = ("on", "frozen", "off")
MODE_HELP = {
    "on": "learns from each session and opens new conversations with what it learned",
    "frozen": "keeps using what it learned, learns nothing new",
    "off": "the mod stays installed but changes nothing",
}


def store_files(root: Path | None = None) -> list[Path]:
    """The mod's store in Claude Code's configuration folder, one file per marketplace it came from."""
    folder = (root or CLAUDE_DIR) / "plugins" / "store"
    try:
        return sorted(folder.glob(f"{PLUGIN}_*.json"))
    except OSError:
        return []


def status(settings_path: str | Path) -> dict:
    """What the UIs show. Cheap: reads files only, never runs claude."""
    s = _read(Path(settings_path))
    on = s.get("enabledPlugins") or {}
    shared = _read(SHARED)
    live = _read(LIVE)
    age = time.time() - live.get("updatedAt", 0) / 1000 if live.get("updatedAt") else None
    rules = [r for r in live.get("rules") or [] if isinstance(r, dict) and r.get("text")]
    if shared.get("resetAt", 0) > live.get("updatedAt", 0):     # a reset no session has taken up yet
        rules = []
    trend = live.get("trend") if isinstance(live.get("trend"), dict) else None
    return {
        "enabled": bool(on.get(ID)),
        "mode": shared.get("mode") if shared.get("mode") in MODES else "on",
        "others": [k for k, v in on.items() if k.startswith(f"{PLUGIN}@") and k != ID and v],
        "rules": rules,
        "in_use": sum(1 for r in rules if r.get("inUse")),
        "waiting": sum(1 for r in rules if not r.get("inUse")),
        "commands": live.get("commands") or {},
        "sessions": live.get("sessions", 0), "prompts": live.get("prompts", 0),
        "corrections": live.get("corrections", 0), "trend": trend,
        "spent": live.get("spent", 0), "learned_at": live.get("learnedAt", 0), "age": age,
    }


def set_mode(mode: str) -> str:
    if mode not in MODES:
        raise OpError(f"Unknown mode {mode}: one of {', '.join(MODES)}")
    d = _read(SHARED)
    d["mode"] = mode
    _write(SHARED, d)
    return f"Learning mode: {mode} ({MODE_HELP[mode]})"


def reset() -> str:
    """Forget everything learned: running sessions drop it at their next look, the store goes now."""
    d = _read(SHARED)
    d["resetAt"] = int(time.time() * 1000)
    d.pop("forget", None)
    _write(SHARED, d)
    for f in store_files():
        files.unlink(f)
    files.unlink(LIVE)
    return "Everything learned was forgotten; running sessions drop it at their next message"


def forget(n: int) -> str:
    """Drop rule n (1-based, in the order status lists them)."""
    rules = _read(LIVE).get("rules") or []
    if not 1 <= n <= len(rules):
        raise OpError(f"No rule {n}: claude-lock learn lists {len(rules)}")
    rule = rules[n - 1]
    d = _read(SHARED)
    gone = [x for x in d.get("forget") or [] if isinstance(x, str)]
    d["forget"] = [*gone, str(rule.get("id"))][-200:]
    _write(SHARED, d)
    live = _read(LIVE)
    live["rules"] = [r for r in rules if r.get("id") != rule.get("id")]
    _write(LIVE, live)
    return f"Forgot: {rule.get('text')}"


def turn_on(settings_path: str | Path, mode: str | None = None, progress=lambda _m: None) -> str:
    own = _read(OWN)
    notes: list[str] = []
    shared = _read(SHARED)
    if mode:
        if mode not in MODES:
            raise OpError(f"Unknown mode {mode}: one of {', '.join(MODES)}")
        shared["mode"] = mode
    shared.setdefault("mode", "on")
    _write(SHARED, shared)

    progress("Finding Claude Code…")
    modkit.find_claude(fresh=True)
    listed = {p.get("id"): p for p in modkit.plugins()}
    for other, p in listed.items():                     # one copy at a time, or both would learn and both open the conversation
        if other.startswith(f"{PLUGIN}@") and other != ID and p.get("enabled"):
            progress(f"Disabling {other}…")
            modkit.claude("plugin", "disable", other)
            own.setdefault("disabled", [])
            if other not in own["disabled"]:
                own["disabled"].append(other)
            notes.append(f"{other} disabled")
    if modkit.install(PLUGIN, listed, progress):
        own["installed"] = True
    _write(OWN, own)
    return f"Learning on, mode {shared['mode']}" + (f" ({'; '.join(notes)})" if notes else "") + \
        ". New Claude Code sessions pick it up; running ones after /reload-plugins"


def turn_off(settings_path: str | Path, remove: bool = False, progress=lambda _m: None) -> str:
    """Disable the mod, or uninstall it and delete what it learned."""
    path = Path(settings_path)
    own = _read(OWN)
    notes: list[str] = []
    progress("Finding Claude Code…")
    if modkit.find_claude(fresh=True):
        listed = {p.get("id"): p for p in modkit.plugins()}
        modkit.uninstall(PLUGIN, remove, listed, progress)
        for other in own.get("disabled", []):
            if other in listed and not listed[other].get("enabled"):
                modkit.claude("plugin", "enable", other)
                notes.append(f"{other} enabled again")
    elif (_read(path).get("enabledPlugins") or {}).get(ID):
        raise OpError("Claude Code was not found, so the mod could not be disabled")
    if remove:
        for f in (OWN, SHARED, LIVE, *store_files()):
            files.unlink(f)
        notes.append("what it learned was deleted")
    else:                                               # still installed: remember that claude-lock put it there
        _write(OWN, {k: own[k] for k in ("installed",) if k in own})
    return f"Learning {'removed' if remove else 'off'}" + (f" ({'; '.join(notes)})" if notes else "")


def _ago(ms: float) -> str:
    s = max(0, time.time() - ms / 1000)
    return "just now" if s < 90 else f"{round(s / 60)} min ago" if s < 5400 else \
        f"{round(s / 3600)} h ago" if s < 129600 else f"{round(s / 86400)} days ago"


def summary(st: dict, limit: int = 12) -> str:
    """One block of plain text: the CLI and Telegram."""
    if not st.get("enabled"):
        return "Learning: off" + (f" ({', '.join(st['others'])} is on instead)" if st.get("others") else "")
    out = [f"Learning: on · mode {st['mode']} · {st['in_use']} rules in use"
           + (f", {st['waiting']} waiting for a second sighting" if st.get("waiting") else "")]
    if st.get("sessions"):
        out.append(f"Learned from {st['sessions']} sessions, {st['prompts']} messages"
                   + (f"; last {_ago(st['learned_at'])}" if st.get("learned_at") else ""))
    t = st.get("trend")
    if t:
        out.append(f"Corrections per 10 messages: {t.get('first')} at first → {t.get('lately')} lately")
    elif st.get("sessions"):
        out.append("The trend shows after 8 sessions of two messages or more")
    for i, r in enumerate(st.get("rules", [])[:limit], 1):
        tag = "set by you" if r.get("pinned") else f"strength {r.get('strength')}" if r.get("inUse") else "waiting"
        out.append(f"{i}. {r['text']}  ({r.get('scope', 'general')}, {tag})")
    if len(st.get("rules", [])) > limit:
        out.append(f"… and {len(st['rules']) - limit} more")
    if not st.get("rules"):
        out.append("Nothing learned yet: corrections, stops and what you ask Claude to remember turn into rules")
    if st.get("spent"):
        out.append(f"Reading sessions has used {round(st['spent'] / 1000)}k tokens so far")
    return "\n".join(out)


def cleanup(settings_path: str | Path) -> str:
    """Uninstalling the app: take the mod out of Claude Code if claude-lock installed it (its marketplace
    is a folder inside this package, which is about to go); one you installed yourself is only disabled.
    Nothing to do if it was never turned on."""
    if not OWN.exists():
        return ""
    if _read(OWN).get("installed"):
        return turn_off(settings_path, remove=True)
    msg = turn_off(settings_path)                       # installed by you, from GitHub: left installed, only disabled
    files.unlink(OWN)
    return msg


if __name__ == "__main__":                              # the uninstallers: python -m claudelock.learn --forget
    if sys.argv[1:] == ["--forget"]:
        from .config import load
        try:
            if msg := cleanup(load().claude_settings):
                print(f"> {msg}")
        except OpError as e:
            print(f"x learning: {e} (run 'claude plugin uninstall {ID}' yourself)")
