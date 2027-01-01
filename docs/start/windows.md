# Windows

The short way is the [quick start](quick-start.md#windows). This page says what is different from Linux.

The same app, commands and settings as on Linux, for Windows 10 and 11 (64-bit). The phone app pairs
with it in the same way.

## Install

Needs Python ≥ 3.11 (`winget install Python.Python.3.13`) and
[Throne](https://github.com/throneproj/Throne/releases/latest) with a working profile.

```powershell
git clone https://github.com/alireza-pargol/claude-lock.git
cd claude-lock
.\install.cmd
```

Without git: download the source zip, unpack it to a folder it can stay in (the app runs from there),
and double-click `install.cmd`. Behind a filter, set `HTTPS_PROXY` to your proxy first. It installs for
your user only, asks for no administrator rights and turns nothing on. Update with `claude-lock update` (installed from the
zip: unpack the new one over the old folder and run `install.cmd` again), remove with `claude-lock off` and `.\install.cmd -Uninstall`.

Throne is found by itself, wherever it runs from. **Pick the profile first** (*Profile → Change*), then
switch the lock on.

## What is different

| On Linux | On Windows |
|---|---|
| sudo password | the administrator prompt (UAC), at most once per action |
| `/etc/hosts` | `C:\Windows\System32\drivers\etc\hosts`, restored to the byte |
| nftables kill-switch | outbound rule *Claude Lock kill-switch* in Windows Firewall |
| systemd user services | scheduled tasks *Claude Lock watchdog*, *phone* and *telegram*, started at sign-in |
| `SIGSTOP` / `SIGCONT` | the process is suspended and resumed |
| NetworkManager metric | the interface metric of the network card |
| tmux for resumed sessions | their own terminal window, read and answered in the same way |
| `journalctl` | `~\.local\state\claude-lock\watchdog.log` (*menu → Watchdog log*) |

Settings and state live in the same places under your user folder: `~\.config\claude-lock` and
`~\.local\state\claude-lock`. Four settings have other defaults:

| Key | Default | |
|---|---|---|
| `throne_dir`, `throne_db` | `""` | empty: find Throne by itself |
| `route_profile_id` | `0` | the route profile Throne is using right now |
| `profile_id` | `0` | none until you pick one |
| `resume_in` | `"auto"` | your default terminal; `"wt"`: a Windows Terminal tab; `"console"`: the classic window |

The bot's `telegram_forward` command runs in PowerShell: read the message with `$env:TG_TEXT`.

## Good to know

- **Throne in TUN mode runs as administrator**, so every action that restarts it shows a prompt.
  Actions from the phone or the bot cannot answer one; they are refused with the reason. For the same
  reason a backup profile takes over by itself only while Throne runs without administrator rights.
- **Throne reconnects after a restart only if it remembers its profile.** If its proxy was up before,
  Claude Lock turns on Throne's option to remember the last profile, or it would come back without one.
- **Claude Code started as administrator cannot be frozen or killed** from a normal window. Start it
  normally.
- **Killing a session ends it at once**, with the shells and MCP servers it started: Windows has no
  polite signal for console programs. The conversation is on disk and can be resumed.
- **Claude traffic** lists TCP connections only. Profiles over UDP (Hysteria, TUIC, WireGuard) show
  none; the *Proxy* and *Exit* rows still prove the route.
- **The kill-switch needs Windows Firewall switched on.** If another firewall replaced it, the switch
  tells you that the rule is not enforced.
- **In TUN mode with *strict route*, Throne itself is above Windows Firewall.** The kill-switch stops every other
  program; what Throne does with Claude is decided by the lock's rule in Throne.
