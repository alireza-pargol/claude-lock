# Linux

The short way is the [quick start](quick-start.md#linux). This page says what happens in each step.

## Install

Needs Python ≥ 3.11 and [Throne](https://github.com/throneproj/Throne/releases/latest) with a working profile for
Claude. The desktop app also needs GTK 4 and libadwaita ≥ 1.5:

```bash
sudo apt install git python3-venv python3-gi python3-gi-cairo gir1.2-adw-1   # Debian / Ubuntu (Fedora: git python3-gobject libadwaita)
git clone https://github.com/alireza-pargol/claude-lock.git
cd claude-lock
./install.sh
```

`install.sh` creates a venv in `~/.local/share/claude-lock/venv` (editable: the app runs from this
folder), links `~/.local/bin/claude-lock`, and adds *Claude Lock* to the app menu. It never turns
anything on by itself.

Throne's `.deb` and `.rpm` packages go to `/opt/Throne`, where Claude Lock looks for it. From the ZIP instead: unpack it to
`/opt/Throne` and start it with `/opt/Throne/Throne -appdata`, or set `throne_dir` and `throne_db` in the
[settings](../reference/settings.md).

## First run

1. **Press Connect**, the big button at the top (`C` in the terminal app, `claude-lock on` on the
   command line). It takes the profile Throne ran last; to use another one, *Profile → Change*, or
   `claude-lock profile` (list) and `claude-lock profile 28` (by id or part of the name).
2. It asks for your sudo password once (for `/etc/hosts` and the kill-switch). It:
   - starts Throne if it is not running, and lets Throne reconnect by itself from then on;
   - adds the route rule *Claude lock (pinned)* in Throne, so Claude's domains go to that profile;
   - points Claude Code at Throne's proxy (`env` in `~/.claude/settings.json`);
   - blocks direct access to Claude in `/etc/hosts`, and loads the kernel kill-switch;
   - starts the watchdog (`systemctl --user status claude-lock`).
3. Check that the big status says **Locked & live**, and *Exit* shows the country you expect.

The button is there whenever something is missing, and gone when Claude is locked and live. If the
pinned profile does not answer, Connect tries your backup profiles; if nothing works, it says why (no
network, Wi-Fi not connected, profile down).

**Connect automatically** (on by default, `claude-lock auto on|off`): while the lock is on, Claude
Lock starts Throne when you open the app, and the watchdog starts it when it was closed, crashed or
did not start after a login. A lock you turned off stays off. To close Throne and keep it closed, turn
the lock or this switch off.

Every change to Throne's database stops Throne, changes it and starts it again; a backup comes
first (`~/.local/state/claude-lock/throne.db.before-*`, newest 15 kept), and the watchdog holds
fire meanwhile so a planned restart never freezes your sessions.
