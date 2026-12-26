"""What the two Claude Code mods share: finding Claude Code, running `claude plugin …`, and the
marketplace both are installed from.

claudelock/mods/ is a marketplace named claude-lock with two plugins, tokenban (the token
saver) and tailor (learning). Turning either on installs it from that folder; the marketplace
is removed again only when claude-lock added it and neither mod is left.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import files, system
from .config import STATE_DIR
from .system import OpError

MARKET = "claude-lock"
MARKET_DIR = Path(__file__).with_name("mods")
MARKET_OWN = STATE_DIR / "mods-own.json"            # {"market": true} once claude-lock added the marketplace


def _version(p: Path) -> tuple:
    for part in reversed(p.parts):
        if re.fullmatch(r"v?\d+(\.\d+)+", part):
            return tuple(int(x) for x in part.lstrip("v").split("."))
    return ()


def candidates() -> list[str]:
    """Every claude binary on this machine, the one on PATH first, then the newest of each kind."""
    home = Path.home()
    exe = "claude.exe" if system.WINDOWS else "claude"
    found: list[str] = []
    if shutil.which("claude"):
        found.append(shutil.which("claude"))
    found.append(str(home / ".local/bin" / exe))
    if not system.WINDOWS:                              # not on the PATH of a desktop launcher or a systemd service
        found.append(str(home / ".claude/local/claude"))
        npm = [*home.glob(".nvm/versions/node/*/bin/claude"), *home.glob(".local/share/fnm/node-versions/*/installation/bin/claude")]
        found += [str(p) for p in sorted(npm, key=_version, reverse=True)]
        found += [str(home / ".npm-global/bin/claude"), "/usr/local/bin/claude", "/opt/homebrew/bin/claude"]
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


def claude(*args: str, timeout: float = 120, input: str | None = None) -> str:
    exe = find_claude()
    if not exe:
        raise OpError("No Claude Code with mod support was found: install Claude Code, or update it")
    r = system.run([exe, *args], timeout=timeout, input=input)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise OpError(f"claude {' '.join(args[:2])}: {msg[-1] if msg else 'failed'}")
    return r.stdout


def read_json(path: Path) -> dict:
    try:
        d = json.loads(files.read_text(path))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, d: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    files.write_text(tmp, json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    files.replace(tmp, path)


def plugins() -> list[dict]:
    try:
        d = json.loads(claude("plugin", "list", "--json", timeout=60))
        return d if isinstance(d, list) else []
    except ValueError:
        return []


def install(plugin: str, listed: dict, progress=lambda _m: None) -> bool:
    """Install `plugin` from the marketplace in this package, or enable it and refresh its
    stateDir option if it is there already. True when it was installed now."""
    pid = f"{plugin}@{MARKET}"
    if pid in listed:
        progress("Enabling the mod…")
        if not listed[pid].get("enabled"):
            claude("plugin", "enable", pid)
        claude("plugin", "configure", pid, "--values-stdin", input=json.dumps({"stateDir": str(STATE_DIR)}))
        return False
    progress("Installing the mod…")
    try:
        claude("plugin", "install", plugin, "--marketplace", str(MARKET_DIR), "--scope", "user",
               "--config", f"stateDir={STATE_DIR}")
        if not any(k.endswith(f"@{MARKET}") for k in listed):
            write_json(MARKET_OWN, {"market": True})
    except OpError:
        # the marketplace is there already, added by the other mod or from GitHub
        claude("plugin", "install", pid, "--scope", "user", "--config", f"stateDir={STATE_DIR}")
    return True


def uninstall(plugin: str, remove: bool, listed: dict, progress=lambda _m: None) -> None:
    """Disable `plugin`, or uninstall it; with the last mod gone, take out the marketplace
    claude-lock added."""
    pid = f"{plugin}@{MARKET}"
    if pid in listed and remove:
        progress("Removing the mod…")
        claude("plugin", "uninstall", pid, "--scope", "user")
    elif pid in listed and listed[pid].get("enabled"):
        progress("Disabling the mod…")
        claude("plugin", "disable", pid)
    others = [k for k in listed if k.endswith(f"@{MARKET}") and k != pid]
    if remove and not others and read_json(MARKET_OWN).get("market"):
        claude("plugin", "marketplace", "remove", MARKET)
        files.unlink(MARKET_OWN)
