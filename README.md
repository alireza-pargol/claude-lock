# Claude Lock

Pin every Claude client (Claude Code, the VS Code extension, claude.ai in the browser) to **one
[Throne](https://github.com/throneproj/Throne) proxy profile**, optionally keep that traffic on
**Wi-Fi while a LAN cable carries everything else**, and **stop every Claude session the moment the
route drops**, so nothing ever leaks out over the wrong connection.

One app, three faces over the same core:

| | |
|---|---|
| **Desktop app** (GTK 4 / libadwaita) | `claude-lock` or *Claude Lock* in the app menu |
| **Terminal UI** (Textual), for SSH and servers | `claude-lock tui` (opens by itself when there is no display) |
| **CLI**, for scripts | `claude-lock status`, `on`, `off`, `wifi on`, `profile 28`, … |

## What the lock does

| Piece | Where |
|---|---|
| Route rule *Claude lock (pinned)* sends Claude's domains to the chosen profile | Throne's DB, route profile *Bypass Iran* |
| Direct access to Claude's hosts is blocked | `/etc/hosts` block |
| Claude Code goes through Throne's mixed port | `env` in `~/.claude/settings.json` |
| Watchdog checks `api.anthropic.com` through the proxy every 4 s and kills Claude after 2 failures | `systemctl --user status claude-lock` |
| *Wi-Fi only*: the profile's outbound is bound to the Wi-Fi card (`sockopt.interface` for Xray, `bind_interface` for sing-box) | Throne's DB |

Actions that change Throne's database stop Throne, change it, start it again and wait for the
proxy. Meanwhile the watchdog **holds fire** (a maintenance flag), so a planned restart never kills
your sessions. Every Throne change is preceded by a backup in `~/.local/state/claude-lock/`
(the newest 15 are kept).

## Live status

The status is never cached. Every 3 s the app reads:

- **Proxy**: a real HTTPS request through Throne, with latency (and a sparkline).
- **Claude traffic**: the live sockets from Throne to the profile's server, and which interface they
  are bound to. With *Wi-Fi only* on, it says *verified* only when every one of them is on Wi-Fi.
- **Watchdog**: its own heartbeat file, so *armed* means it actually checked a few seconds ago,
  not only that systemd says it is running.
- **Wi-Fi / LAN**, **Throne**, **Claude sessions** (with PIDs and folders).

## CLI

```
claude-lock status [--json] [-w]   what is on, and whether it is live
claude-lock on | off               turn the whole lock on / undo all of it
claude-lock wifi on | off          Claude over Wi-Fi only / any route
claude-lock profile [ID|name]      list profiles, or switch Claude to one
claude-lock sync                   adopt the profile picked in Throne's own window
claude-lock restart-throne         restart Throne without tripping the watchdog
claude-lock kill                   kill all Claude sessions now
claude-lock events [-n 20]         recent activity
claude-lock watch [--dry-run]      the watchdog loop (--dry-run never kills: safe for testing)
```

`claude-lock-sync` still works and runs `claude-lock sync`.

## Install / update

```
./install.sh
```

It creates a venv in `~/.local/share/claude-lock/venv` (editable, so changes in this folder apply
at once), links `~/.local/bin/claude-lock`, adds the menu entry and icon, and, if a watchdog is
already running, moves it onto the new code (only while the proxy is live).
The desktop app needs `python3-gi` and `gir1.2-adw-1` (libadwaita ≥ 1.5); the terminal UI and CLI
only need Python ≥ 3.11.

`./install.sh --uninstall` removes the app (run `claude-lock off` first).

## Settings

`~/.config/claude-lock/config.toml`: Throne paths, route profile, proxy port, check URL, the
domains and hosts to pin, the watchdog interval and failure count. Missing keys use the defaults,
so the same install works on another machine after adjusting a few lines.

## Tests

```
~/.local/share/claude-lock/venv/bin/python tests/test_actions.py
```

Runs every action (on, off, Wi-Fi on/off, profile switch, sync) against a **copy** of Throne's
database with fake hosts/settings files and all process control mocked: nothing real is touched
and nothing is killed.

## Adding features

`claudelock/core.py` holds every action (`Controller`) and the `Snapshot` the UIs render.
A new feature is a method on `Controller` (wrapped in `self._op(...)` if it changes things),
plus a row or button in `gui.py`, a key in `tui.py` and a subcommand in `cli.py`.
