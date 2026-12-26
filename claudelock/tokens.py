"""Token saver: installs the tokenban mod into Claude Code and talks to it through two files.

tokens.json       written here on a user action: {"mode", "baseline"}; the mod reads it
tokens-live.json  written by the mod after each turn: limits, context, totals
tokens-own.json   what turning it on changed, so turning it off undoes exactly that

The mod runs wherever Claude Code runs (terminal, the desktop app's Code tab, VS Code,
`claude -p`, SSH, Remote Control). claude.ai in a browser, the desktop app's Chat tab and
the phone app take no plugins, so nothing here reaches them.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import files, system
from .config import STATE_DIR
from .sessions import PROJECTS_DIR
from .system import OpError

PLUGIN = "tokenban"
MARKET = "claude-lock"
ID = f"{PLUGIN}@{MARKET}"
MOD_DIR = Path(__file__).with_name("tokenban")
TOKENS = STATE_DIR / "tokens.json"
LIVE = STATE_DIR / "tokens-live.json"
OWN = STATE_DIR / "tokens-own.json"
BACKUP = STATE_DIR / "settings.json.before-tokens"
MODES = ("auto", "quality", "balanced", "saver", "off")
MODE_HELP = {
    "auto": "picks from your 5-hour and weekly usage",
    "quality": "compacts late: at 75% of where Claude Code would, 220k at most",
    "balanced": "compacts at 65% of where Claude Code would, 160k at most",
    "saver": "compacts early: at 55% of where Claude Code would, 130k at most",
    "off": "the mod stays installed but changes nothing",
}
# Engine compacts by itself at this window less its buffer (~250k), unless the user chose
# a window. Without it a 1M-context model would run to ~967k before compacting.
WINDOW = 283_000
BASELINE_DAYS = 30
LIVE_STALE = 6 * 3600


def _version(p: Path) -> tuple:
    for part in reversed(p.parts):
        if re.fullmatch(r"\d+(\.\d+)+", part):
            return tuple(int(x) for x in part.split("."))
    return ()


def candidates() -> list[str]:
    """Every claude binary on this machine, the one on PATH first, then the newest of each kind."""
    home = Path.home()
    exe = "claude.exe" if system.WINDOWS else "claude"
    found: list[str] = []
    if shutil.which("claude"):
        found.append(shutil.which("claude"))
    found.append(str(home / ".local/bin" / exe))
    bundles: list[Path] = []
    if system.WINDOWS:
        appdata = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        roots = [appdata / "Claude/claude-code", *local.glob("Packages/Claude_*/LocalCache/Roaming/Claude/claude-code")]
    elif sys.platform == "darwin":
        roots = [home / "Library/Application Support/Claude/claude-code"]
    else:
        roots = [home / ".config/Claude/claude-code"]
    for root in roots:                                  # the desktop app's own copy: <version>/[<hash>/]claude
        bundles += [*root.glob(f"*/{exe}"), *root.glob(f"*/*/{exe}")]
    found += [str(p) for p in sorted(bundles, key=_version, reverse=True)]
    for ext in (".vscode", ".vscode-server", ".cursor", ".windsurf"):
        bins = home.glob(f"{ext}/extensions/anthropic.claude-code-*/resources/native-binary/{exe}")
        found += [str(p) for p in sorted(bins, key=_version, reverse=True)]
    seen, out = set(), []
    for f in found:
        key = os.path.normcase(os.path.abspath(f))
        if key not in seen and Path(f).is_file():
            seen.add(key)
            out.append(f)
    return out


_FOUND: dict = {}


def find_claude(fresh: bool = False) -> str | None:
    """The first claude binary that runs mods (`claude plugin test` exists only where they do)."""
    if not fresh and "exe" in _FOUND:
        return _FOUND["exe"]
    exe = None
    for c in candidates():
        r = system.run([c, "plugin", "--help"], timeout=30)
        if r.returncode == 0 and re.search(r"^\s+test\b", r.stdout, re.M):
            exe = c
            break
    _FOUND["exe"] = exe
    return exe


def _claude(*args: str, timeout: float = 120, input: str | None = None) -> str:
    exe = find_claude()
    if not exe:
        raise OpError("No Claude Code with mod support was found: install Claude Code, or update it")
    r = system.run([exe, *args], timeout=timeout, input=input)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise OpError(f"claude {' '.join(args[:2])}: {msg[-1] if msg else 'failed'}")
    return r.stdout


def _read(path: Path) -> dict:
    try:
        d = json.loads(files.read_text(path))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, d: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    files.write_text(tmp, json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    files.replace(tmp, path)


def _save_settings(path: Path, d: dict) -> None:
    if path.exists() and not BACKUP.exists():
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, BACKUP)
    tmp = path.with_suffix(".tmp")
    files.write_text(tmp, json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    files.replace(tmp, path)


def plugins() -> list[dict]:
    try:
        d = json.loads(_claude("plugin", "list", "--json", timeout=60))
        return d if isinstance(d, list) else []
    except ValueError:
        return []


def baseline(days: int = BASELINE_DAYS, root: Path | None = None, now: float | None = None) -> int:
    """Mean context per request (input, cache reads and writes) in your own transcripts of
    the last `days`: what the saving is measured against. Subagent turns are left out."""
    root = root or PROJECTS_DIR
    now = now or time.time()
    total = n = 0
    try:
        logs = [p for p in root.glob("*/*.jsonl") if now - p.stat().st_mtime < days * 86400]
    except OSError:
        return 0
    for p in sorted(logs, key=lambda p: p.stat().st_mtime, reverse=True)[:500]:
        seen: set = set()
        try:
            with p.open(encoding="utf-8", errors="replace") as f:
                for ln in f:
                    if '"assistant"' not in ln or '"usage"' not in ln:
                        continue
                    try:
                        d = json.loads(ln)
                    except ValueError:
                        continue
                    if d.get("type") != "assistant" or d.get("isSidechain"):
                        continue
                    m = d.get("message") or {}
                    u = m.get("usage") or {}
                    mid = m.get("id")
                    if not u or not mid or mid in seen:
                        continue
                    seen.add(mid)
                    ctx = (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                           + u.get("cache_creation_input_tokens", 0))
                    if ctx > 0:
                        total += ctx
                        n += 1
        except OSError:
            continue
    return round(total / n) if n >= 20 else 0


def status(settings_path: str | Path) -> dict:
    """What the UIs show. Cheap: reads files only, never runs claude."""
    s = _read(Path(settings_path))
    enabled = bool((s.get("enabledPlugins") or {}).get(ID))
    shared = _read(TOKENS)
    live = _read(LIVE)
    age = time.time() - live.get("updatedAt", 0) / 1000 if live.get("updatedAt") else None
    others = [k for k, v in (s.get("enabledPlugins") or {}).items() if k.startswith(f"{PLUGIN}@") and k != ID and v]
    mode = shared.get("mode") if shared.get("mode") in MODES else "auto"
    limits = {x.get("kind"): x.get("percentUsed") for x in live.get("limits") or [] if isinstance(x, dict)}
    t = live.get("totals") or {}
    return {
        "enabled": enabled, "mode": mode, "profile": live.get("profile") if enabled else None,
        "baseline": shared.get("baseline") or 0, "window": s.get("autoCompactWindow"),
        "others": others, "fresh": age is not None and age < LIVE_STALE, "age": age,
        "context": live.get("context", 0), "trigger": live.get("trigger", 0),
        "five_hour": limits.get("five_hour"), "seven_day": limits.get("seven_day"),
        "saved": live.get("savedPercent", 0), "requests": t.get("requests", 0),
        "mean": round(t["contextSum"] / t["requests"]) if t.get("requests") else 0,
        "compactions": t.get("compactions", 0),
    }


def set_mode(mode: str) -> str:
    if mode not in MODES:
        raise OpError(f"Unknown mode {mode}: one of {', '.join(MODES)}")
    d = _read(TOKENS)
    d["mode"] = mode
    _write(TOKENS, d)
    return f"Token saver mode: {mode} ({MODE_HELP[mode]})"


def turn_on(settings_path: str | Path, mode: str | None = None, progress=lambda _m: None) -> str:
    path = Path(settings_path)
    own = _read(OWN)
    notes: list[str] = []
    shared = _read(TOKENS)
    if mode:
        if mode not in MODES:
            raise OpError(f"Unknown mode {mode}: one of {', '.join(MODES)}")
        shared["mode"] = mode
    shared.setdefault("mode", "auto")
    if not shared.get("baseline"):
        progress("Measuring your usage before the token saver…")
        b = baseline()
        if b:
            shared["baseline"] = b
    _write(TOKENS, shared)

    progress("Finding Claude Code…")
    find_claude(fresh=True)
    listed = {p.get("id"): p for p in plugins()}
    for other, p in listed.items():                     # one copy at a time, or both would compact
        if other.startswith(f"{PLUGIN}@") and other != ID and p.get("enabled"):
            progress(f"Disabling {other}…")
            _claude("plugin", "disable", other)
            own.setdefault("disabled", [])
            if other not in own["disabled"]:
                own["disabled"].append(other)
            notes.append(f"{other} disabled")
    config = json.dumps({"stateDir": str(STATE_DIR)})
    if ID in listed:
        progress("Enabling the mod…")
        if not listed[ID].get("enabled"):
            _claude("plugin", "enable", ID)
        _claude("plugin", "configure", ID, "--values-stdin", input=config)
    else:
        progress("Installing the mod…")
        try:
            _claude("plugin", "install", PLUGIN, "--marketplace", str(MOD_DIR), "--scope", "user",
                    "--config", f"stateDir={STATE_DIR}")
            own["market"] = True
        except OpError:
            # a marketplace of that name added from GitHub already lists it
            _claude("plugin", "install", ID, "--scope", "user", "--config", f"stateDir={STATE_DIR}")
        own["installed"] = True

    s = _read(path)
    if "autoCompactWindow" not in s:
        s["autoCompactWindow"] = WINDOW
        _save_settings(path, s)
        own["window"] = WINDOW
        notes.append(f"autoCompactWindow set to {WINDOW}")
    _write(OWN, own)
    if not shared.get("baseline"):
        notes.append("no baseline yet (fewer than 20 requests in the last 30 days)")
    return f"Token saver on, mode {shared['mode']}" + (f" ({'; '.join(notes)})" if notes else "") + \
        ". New Claude Code sessions pick it up; running ones after /reload-plugins"


def turn_off(settings_path: str | Path, remove: bool = False, progress=lambda _m: None) -> str:
    """Disable the mod (or uninstall it) and undo what turning it on changed."""
    path = Path(settings_path)
    own = _read(OWN)
    notes: list[str] = []
    progress("Finding Claude Code…")
    exe = find_claude(fresh=True)
    if exe:
        listed = {p.get("id"): p for p in plugins()}
        if ID in listed and remove:
            progress("Removing the mod…")
            _claude("plugin", "uninstall", ID, "--scope", "user")
        elif ID in listed and listed[ID].get("enabled"):
            progress("Disabling the mod…")
            _claude("plugin", "disable", ID)
        if remove and own.get("market"):                # added by us, from this folder
            _claude("plugin", "marketplace", "remove", MARKET)
        for other in own.get("disabled", []):
            if other in listed and not listed[other].get("enabled"):
                _claude("plugin", "enable", other)
                notes.append(f"{other} enabled again")
    elif (_read(path).get("enabledPlugins") or {}).get(ID):
        raise OpError("Claude Code was not found, so the mod could not be disabled")
    s = _read(path)
    if own.get("window") and s.get("autoCompactWindow") == own["window"]:
        s.pop("autoCompactWindow")
        _save_settings(path, s)
        notes.append("autoCompactWindow removed")
    if remove:
        for f in (OWN, TOKENS, LIVE):
            files.unlink(f)
    else:                                               # still installed: remember whose marketplace it is
        _write(OWN, {k: own[k] for k in ("installed", "market") if k in own})
    return f"Token saver {'removed' if remove else 'off'}" + (f" ({'; '.join(notes)})" if notes else "")


def summary(st: dict) -> str:
    """One block of plain text: the CLI and Telegram."""
    if not st.get("enabled"):
        return "Token saver: off" + (f" ({', '.join(st['others'])} is on instead)" if st.get("others") else "")
    out = [f"Token saver: on · mode {st['mode']}" + (f" (now {st['profile']})" if st["mode"] == "auto" and st.get("profile") else "")]
    if st.get("fresh"):
        if st.get("five_hour") is not None or st.get("seven_day") is not None:
            out.append(f"Usage: 5-hour {round(st.get('five_hour') or 0)}% · weekly {round(st.get('seven_day') or 0)}%")
        out.append(f"Context now: {round(st['context'] / 1000)}k (the engine compacts at {round(st['trigger'] / 1000)}k)")
    else:
        out.append("No session reported in the last 6 hours")
    if st.get("requests"):
        line = f"Mean context per request: {round(st['mean'] / 1000)}k over {st['requests']} requests"
        if st.get("baseline"):
            line += f" (before: {round(st['baseline'] / 1000)}k)"
        out.append(line)
        out.append(f"Estimated saving: {st['saved']}% · compactions: {st['compactions']}")
    return "\n".join(out)


def forget(settings_path: str | Path) -> str:
    """Uninstalling the app: take the mod out of Claude Code if claude-lock put it there (its marketplace
    is a folder inside this package, which is about to go). Nothing to do if it was never turned on."""
    if not OWN.exists():
        return ""
    return turn_off(settings_path, remove=True)


if __name__ == "__main__":                              # the uninstallers: python -m claudelock.tokens --forget
    if sys.argv[1:] == ["--forget"]:
        from .config import load
        try:
            if msg := forget(load().claude_settings):
                print(f"> {msg}")
        except OpError as e:
            print(f"x token saver: {e} (run 'claude plugin uninstall {ID}' yourself)")
