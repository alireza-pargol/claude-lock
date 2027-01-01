# Claude Lock

Keep every Claude client — Claude Code in the terminal, the VS Code extension, claude.ai in the
browser, and the Claude / Claude Duet apps on your phone — on **one proxy route you chose**, and
never let it leak out over another one. Runs on **Linux** and **Windows 10/11**.

- **Pin** Claude to one [Throne](https://github.com/throneproj/Throne) profile, optionally to one
  network card (Claude on Wi-Fi and the rest on the LAN, or the other way round).
- **Block** every other way out: the hosts file and a kill-switch (nftables on Linux, Windows
  Firewall on Windows).
- **Freeze** every Claude session the moment the route drops, and let it carry on by itself when
  the route is back. Sessions that had to be closed are **reopened and told to continue**.
- **See** everything live: proxy, exit country, sessions in detail, 24 h stability, activity.
- **Control** it from the desktop app, the terminal, the command line, **your phone**, or **your own
  Telegram bot**.
- **Run your Claude sessions from the phone**, those in VS Code included: read along live, answer Claude's
  questions, approve or deny a step, send messages, stop, start new ones.
- **Spend fewer tokens** in Claude Code with the optional token saver: rarely used tools load only
  when needed, and long conversations are compacted between tasks, paced by your 5-hour and weekly
  limits.
- **Teach Claude Code once** with the optional learning mod: the corrections you make and the habits
  you show turn into short rules that every new conversation starts with, so you stop repeating
  yourself.

| | |
|---|---|
| **Desktop app** (Linux: GTK 4 / libadwaita, Windows: Qt) | *Claude Lock* in the app or Start menu, or `claude-lock` |
| **Terminal UI** (Textual) — for SSH and servers | `claude-lock tui` (opens by itself without a display) |
| **CLI** — for scripts | `claude-lock status`, `on`, `off`, `lan on`, `sessions`, `resume` … |
| **Phone app** (Android, iOS) | [latest release](https://github.com/alireza-pargol/claude-lock/releases/latest) |
| **Telegram** | your own bot: alerts, and `/cl` commands |

---

## Contents

1. [Install on Linux](#1-install-on-linux)
2. [First run](#2-first-run)
3. [Everyday use](#3-everyday-use)
4. [What happens when the route drops](#4-what-happens-when-the-route-drops)
5. [Claude sessions: freeze, kill, resume](#5-claude-sessions-freeze-kill-resume)
6. [Wi-Fi only / LAN only](#6-wi-fi-only--lan-only)
7. [Kill-switch, exit country, backup profiles](#7-kill-switch-exit-country-backup-profiles)
8. [Phone app](#8-phone-app)
9. [Telegram bot](#9-telegram-bot)
10. [Command reference](#10-command-reference)
11. [Settings](#11-settings)
12. [Files it touches](#12-files-it-touches)
13. [Troubleshooting](#13-troubleshooting)
14. [Update and uninstall](#14-update-and-uninstall)
15. [Development](#15-development)
16. [Windows](#16-windows)
17. [Token saver](#17-token-saver)
18. [Learning](#18-learning)

---

## 1. Install on Linux

On Windows, go to [section 16](#16-windows); sections 2 to 11 apply there too.

Needs Python ≥ 3.11 and [Throne](https://github.com/throneproj/Throne) with a working profile for
Claude. The desktop app also needs GTK 4 and libadwaita ≥ 1.5:

```bash
sudo apt install python3-gi gir1.2-adw-1      # Debian / Ubuntu (Fedora: python3-gobject libadwaita)
git clone https://github.com/alireza-pargol/claude-lock.git
cd claude-lock
./install.sh
```

`install.sh` creates a venv in `~/.local/share/claude-lock/venv` (editable: the app runs from this
folder), links `~/.local/bin/claude-lock`, and adds *Claude Lock* to the app menu. It never turns
anything on by itself.

## 2. First run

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

## 3. Everyday use

You do not have to do anything: the watchdog checks `api.anthropic.com` **through the proxy**
every 4 s. The app shows, refreshed every 3 s and never cached:

| Row | Means |
|---|---|
| **Proxy** | a real HTTPS request through Throne, with latency (and a sparkline) |
| **Claude traffic** | live sockets from Throne to the profile's server, and the card they leave on |
| **Exit** | the IP, country and Cloudflare location Claude really comes out of |
| **Kill-switch** | proved live without root: a direct connection to Anthropic must be refused |
| **Watchdog** | its own heartbeat: *armed* means it really checked a few seconds ago |
| **Wi-Fi / LAN / Throne** | the links, which one is the default route, Throne running |
| **Claude sessions** | every session in detail (see section 5) |
| **Stability** | uptime per hour for 24 h, median and p95 latency, drops, uptime per profile |
| **Token use** | tokens per day for a week, and per project. Counted from Claude Code's own transcripts on this computer: new input, cache writes and output; what was read from the cache is shown apart because it costs about a tenth |
| **Activity** | everything that happened: drops, freezes, resumes, switches, phone actions |

**Actions never lock the window.** Switching a profile or a lock runs as its own background
process; the switch shows your choice at once, the bar at the top shows progress and a **Cancel**
button. Changed your mind? Flip the switch back: the newer action replaces the running one. A
cancelled action always starts Throne again if it had stopped it. Closing the window does not cut
an action short.

**The icon beside the clock** is a shield in the color of the state (green with a tick, red with a cross,
yellow with a dash). Its menu shows the state, delay and exit, and does the daily work without the window:

- *Connect* or *Repair*, *Freeze Claude*, and *Resume* for interrupted sessions
- approvals that wait for you, with *Approve* and *Deny*; long ones and plans open in the window
- the running Claude sessions and what each one is doing
- *Profile* (current, backups, suggestions), *Claude goes over* (any network, Wi-Fi, LAN) and *Phone*
- *More*: check the exit IP, restart Throne, connect automatically, turn the lock off

With the window closed, results arrive as a desktop notification. Closing the window keeps
the app there; *Quit* or `Ctrl+Q` ends it. The watchdog runs either way. KDE, Xfce, Cinnamon and Ubuntu show
such icons by themselves, plain GNOME needs the
[AppIndicator extension](https://extensions.gnome.org/extension/615/appindicator-support/); without
it, closing the window closes the app. *Protection → Icon beside the clock* turns it off.

## 4. What happens when the route drops

1. After 2 failed checks the watchdog **freezes** every Claude process. A frozen
   process sends nothing at all — as safe as killing it, but no work is lost. Each process is moved
   into a systemd scope of its own (`claude-lock-<pid>.scope`) and frozen with the cgroup v2
   freezer, so the shell it runs in does not notice: the terminal stays Claude's, nothing is typed
   at the prompt, and it carries on in the foreground when thawed. (`SIGSTOP` is only the fallback
   when that is not possible.)
2. Meanwhile it **reconnects** the locked link if that is what dropped (`nmcli`), and, if you set
   **backup profiles** or switched the **smart route** on, goes to another one after `failover_after` seconds
   ([section 7](#7-kill-switch-exit-country-backup-profiles)).
3. When 3 checks in a row pass again, it **thaws** the sessions: Claude retries its request and
   simply continues.
4. If the route stays down longer than `freeze_max` (10 min by default), the sessions are
   **killed**. The ones that were in the middle of a task are remembered, and when the route is
   back they are **reopened** with `claude --resume <id> "<continue prompt>"` in a new terminal
   (or tmux) — the conversation is the same one, and Claude is told to check what was done and
   continue. A session interrupted 3 times within 30 min is not reopened automatically again.

You get a desktop notification (and a Telegram message, if set up) at each step. Prefer the old
behaviour? *When the route drops → Action: Kill, then reopen*, or `claude-lock on-drop kill`.

> Sessions of the **VS Code extension** are reopened in a terminal: nothing outside VS Code can
> open them in its panel again. The conversation is the same, so VS Code shows it too.

## 5. Claude sessions: freeze, kill, resume

The app reads what Claude Code itself writes (`~/.claude/sessions/<pid>.json` and the
conversation in `~/.claude/projects/…/<id>.jsonl`), so for each session it knows: title, folder,
terminal or VS Code, **working / idle / frozen**, model, context size, tokens written, last prompt.

| | Desktop app | TUI | CLI |
|---|---|---|---|
| List in detail | *Claude sessions* (expand a row) | sessions card | `claude-lock sessions` |
| Freeze / unfreeze one | *Freeze* in a row | `F` | — |
| Freeze / unfreeze all | *Freeze all* | `f` | `claude-lock freeze` / `thaw` |
| Kill one / all | *Kill* in a row / *Kill all* | `K` / `k` | `claude-lock kill [PID]` |
| Resume interrupted | *Interrupted → Resume* | `R` | `claude-lock resume [ID\|all]` |
| Dismiss interrupted, one or all | *Interrupted → Dismiss* | `D` | `claude-lock dismiss ID\|all` |

*Interrupted* lists sessions that were killed (by the watchdog or by hand) and sessions that
**died while working** for any other reason (crash, out of memory). Killing by hand keeps them
resumable too. *Dismiss* takes one off the list, *Dismiss all* every one, on the phone as well: they are then not
resumed by themselves either. The conversations stay in Claude Code.

Where resumed sessions open: `resume_in = "auto"` runs them **inside tmux** and opens a terminal
attached to it when there is a screen (`tmux attach -t claude-…` from anywhere, SSH included).
Other values: `"tmux"`, `"tmux+terminal"`, or a terminal without tmux (`gnome-terminal`,
`konsole`, …).

### Approvals while nobody is at the computer

Claude Code asks before risky steps, even in auto mode. In a session reopened by Claude Lock that
question would wait for someone at the keyboard, so Claude Lock reads it from the session's tmux
screen and shows it under **Waiting for your approval** — in the desktop app, on the phone, and in
Telegram (`/cl prompts`, `/cl approve [n]`, `/cl deny [n]`; TUI `a` / `d`). *Approve* picks the
highlighted "Yes", *Deny* answers "No". Nothing is approved without you, and only sessions Claude
Lock started (in tmux) can be answered this way. With [session control](#sessions-from-the-phone) on, this
works for every session, VS Code included, with the complete command or change to look at.

## 6. Wi-Fi only / LAN only

Bind Claude's proxy traffic to one card (`sockopt.interface` for Xray, `bind_interface` for
sing-box), and send everything else over the other:

- **Wi-Fi only** — Claude over Wi-Fi, downloads and video over the LAN: `claude-lock wifi on`
- **LAN only** — Claude on the cable, everything else over Wi-Fi: `claude-lock lan on`

If Claude's card is also the default route while the other card is up, its NetworkManager route
metric is raised so the rest of the system leaves over the other one (`reroute_rest = true`);
turning the lock off restores it. The *Claude traffic* row says **verified** only when every live
connection really leaves on the chosen card. If that card drops, Claude stays frozen (it never
falls back to the other one) and the watchdog tries to reconnect it.

## 7. Kill-switch, exit country, backup profiles

**Kernel kill-switch** (`claude-lock killswitch on|off`): an nftables table rejects any packet sent
straight to Anthropic's API ranges, even from an app that ignores the proxy. It runs before
Throne's own TUN redirect. What the computer passes on for others (a phone that uses it as Tailscale
exit node, containers) may reach Anthropic only through a tunnel, so it stops when Throne is closed.
The lock's rule in Throne holds the same address ranges next to Claude's names (written the next time you lock or
switch the profile), so a connection that comes with the address alone also takes your profile.
A root unit (`claude-lock-killswitch.service`) loads it at every boot. The watchdog reloads it if it goes
missing or comes from an older version (when sudo is cached; otherwise `claude-lock killswitch on`). Note: it blocks **every**
program that reaches the Anthropic API directly, not only Claude — other projects must use the
proxy too.

**Exit check** (`claude-lock exit`): every 5 min the watchdog fetches `claude.ai/cdn-cgi/trace`
through the same route Claude uses. A new IP is logged; an exit in one of `blocked_countries`
counts as a dropped route (sessions are frozen) until it changes.

**Backup profiles** (*When the route drops → Backup profiles → +*, or
`claude-lock failover 22 28`): tried in order when the pinned profile stays down while your link
is fine, after `failover_after` seconds (`claude-lock failover --after 60`).

*Suggest* (or `claude-lock failover auto`) fills the list from Throne's own last test: the fastest
profiles on other servers, same country first, none that tested in a blocked country.

**Smart route** (*When the route drops → Smart route*, `claude-lock route on`, or in the phone app; off at first): after a
drop Claude goes straight to the healthiest profile instead of down a fixed list, and then on to the next best every 30
seconds. While all is well it suggests: when the profile in use dropped twice or more within an hour and another one did
clearly better, that one is named, with one button to switch. It never switches a working route by itself.

What it knows, without touching Throne:

- how each profile did while Claude used it, in the last two weeks, yesterday counting more than last week. Minutes in which
  the computer had no network at all do not count against a profile.
- whether its server answers now: every 5 minutes a short connection to each (24 at most), past the tunnel, over the network card
  Throne uses. That a server answers is a good sign and no proof that the profile works, so the first counts for more.
  Hysteria, TUIC and WireGuard (UDP) cannot be asked this way: they are *not measured*, and never called dead.

With backup profiles set, it chooses among those only; without, among all that Claude used lately or that did well in Throne's own
test. One that came out in a blocked country is never chosen, and another country only when those of this one did worse.
When no server answers at all it is the internet, and Throne is left alone. `claude-lock route` lists the profiles, the best first;
`claude-lock route best` measures and goes there now.

**Daily report** (*When the route drops → Daily report*, or `claude-lock report on --hour 21`): uptime,
drops, latency and exit country once a day, as a notification and in Telegram. `claude-lock report`
shows it now.

**Direct traffic**: if any connection reaches Anthropic without the proxy, the status turns
yellow and says so.

## 8. Phone app

Everything the desktop app does, from your phone, and a check of your **phone's own** Claude route.

| Tab | What it does |
|---|---|
| **Overview** | the state, approvals waiting, a checkup of every part with a repair button next to what is broken, network, stability, token use, activity |
| **Sessions** | open one to read, answer and write to it; start one; freeze, kill, resume one or all |
| **Control** | the lock, Wi-Fi / LAN only, kill-switch, profile, sync and restart of Throne, what happens on a drop, backup profiles, token saver, learning and its rules, Telegram, paired phones |
| **This phone** | a guide to lock the phone itself, with a check for every step |
| **More** | computers, a connection check, what happens while the app is closed, updates |

Four things stay on the computer: turning phone access on, pairing a phone, turning session control on, and
Telegram's proxy and forward command (a command that runs on your computer is never set from a phone).

### Install

- **Android**: on the phone open the
  [latest release](https://github.com/alireza-pargol/claude-lock/releases/latest) and tap
  `claude-lock-X.Y.Z.apk`; allow installing from the browser if asked. Later versions install over
  it, and the app tells you when one is out (*Update* in the banner, or *More → Check for
  updates*).
- **iOS**: Apple allows no install from a link. The release's `-unsigned.ipa` can be installed with
  [SideStore](https://sidestore.io) or AltStore.
- With a USB cable: `adb install -r claude-lock-X.Y.Z.apk`.

### Pair with the computer

1. On the computer: *Phone → Pair a phone* (or `claude-lock phone pair "My phone"`; TUI: `m`).
   This turns *Phone access* on and shows a QR code.
2. In the app: **Pair with a computer** and scan it (or copy the link and *Paste a pairing link*).

The phone talks **straight to your computer** over HTTPS on port 8743 — no cloud, no website. The
computer's certificate is pinned from the QR code, each phone gets its own token (kept only as a
hash on the computer, in the Keystore / Keychain on the phone), and *Phone* lists the paired
phones with *Remove*. At home both just need the same network (the computer on your phone's
hotspot works too); outside, set up [Tailscale](#outside-home-and-the-computers-route-tailscale).
Actions that need
your sudo password are refused from the phone instead of popping a dialog on an unattended screen.

### Outside home, and the computer's route: Tailscale

*Phone → Tailscale → Set up* on the computer (or `claude-lock tailscale on`; TUI: `m`) installs
[Tailscale](https://tailscale.com), opens its sign-in page and offers this computer to your phone as *exit node*:
the phone then goes out through the computer, with the same route and the same kill-switch. The window lists every
step and ticks it off by itself. Two of them only you can do, in Tailscale's console, and the right page opens
for them: allowing the exit node, and a DNS server with *Use with exit node* (the lock blocks Claude's names in the
computer's own). Throne has to run in TUN mode.

On the phone install Tailscale, sign in with the same account and choose the computer under *Exit node*. *This
phone → Go out through the computer* checks each step, up to where Claude really comes out.

- Everything on the phone then takes that way, Telegram and browser included, and the computer has to stay on. When
  it is gone, or its route does not get anywhere, the phone says so by itself (Android, with *Watch in the background*
  on): *Use my own internet* in that notification switches Tailscale's exit node off, and *Go through …* switches it
  on again when the computer is back. On an iPhone: *Exit node → None* in
  Tailscale. With its own internet the phone's Claude is no longer behind the computer's route, so use your own VPN
  app for it.
- **This phone goes out through** (*This phone*, Android) changes the way with one tap: *My own VPN*, any of your computers, or
  *No VPN*. Throne for Android is switched on from there; any other VPN app opens, and you connect in it. On your own VPN Tailscale is
  off: at home the computers are still reached over the Wi-Fi, if that app lets local addresses pass, and away from home
  they are not. A computer can be chosen when its Tailscale list is complete, up to *Allowed in Tailscale's console*.
- With *No VPN* the app keeps working: Tailscale still carries what goes to your computers, so sessions, tasks
  and approvals go on. *This phone* says so, and names the country the Claude app on the phone would leave from.
- When Throne on the computer is closed, Claude stays blocked on the phone too. Other sites go on, through the
  computer's plain internet: what is blocked on that connection does not open on the phone either.
- Android runs one VPN at a time, so Tailscale and Throne on the phone take turns; while Throne is the *always-on*
  VPN, Tailscale cannot start.
- Windows (1.10.0 or later): the button also asks for administrator rights once, so that the firewall lets the phone's
  traffic out through Throne's tunnel, and still nowhere else. A lock switched on before 1.10.0 has to be switched off
  and on once; the list says so.
- `claude-lock tailscale off` (or *Stop sending the phone through this computer*) takes the offer back; reaching the
  computer keeps working.

### Several computers

Install Claude Lock on each of them and pair each one (*More → Computers → Pair*). Every computer keeps its own sessions,
tasks, projects and lock; nothing is shared between them.

- The name at the top switches between them, with a dot for the state and the number of questions waiting there.
- **All computers** (the button at the top right): the tasks and questions of every computer, each below its own name.
  *Needs you*, *To review*, *Working*, *In line* and *Finished* filter all of them at once. The button beside a name gives a task to
  that computer, and every task says where it runs.
- Notifications begin with the computer's name.
- Two names that look alike? *More → Computers → Rename* changes it on this phone only.
- One of them can be the phone's way out (below); reaching the others does not need that.

### Sessions from the phone

Switch it on at the computer: *Phone → Control sessions* (or `claude-lock phone control on`; TUI: `m`). Then
*Sessions* in the app opens any running session:

- **Read along**: what you and Claude wrote, and every step with its command, its change and its result, as it
  happens. Older messages load as you scroll up.
- **Answer questions**: the ones with choices (one or several), or in your own words.
- **Approve or deny a step**, with a reason Claude reads, or with one of the "do not ask again" rules Claude Code
  offers. A plan can be approved or sent back with what should change.
- **Write to it.** A message that cannot be delivered yet waits in line and can be taken back.
- **Send pictures and files** with the paper clip: photos, the camera or any file, 10 with one message and 30 MB each. They go
  straight to your computer (`~/.local/state/claude-lock/remote/files`), stay there for 30 days, and Claude opens them
  itself; depending on your permission settings it asks you before that.
- **Stop**, freeze or end it, open it again, or **start a new one** in any folder you have already trusted in
  Claude Code. Conversations from the past are there to read and reopen.

Questions are also open at the computer, and the first answer counts. The phone gets a notification when one is
still open after 10 seconds, and when Claude is done with something you asked for from the phone
(*Watch in the background*, below).

| | In VS Code, or a plain terminal | In tmux |
|---|---|---|
| Read, answer, approve, deny | ✓ | ✓ |
| Message while Claude is idle | at once | at once |
| Message while Claude works | when this turn is done | at once |
| `/` commands | – | ✓ |
| "Yes, do it" as a message | Claude asks once more | ✓ |
| Stop | when the step it is on is done | at once |

**Continue here** (in the session's menu) moves a session from the left column to the right one: it closes in VS
Code or the terminal and carries on in tmux with the same conversation. `tmux attach` brings it back to your
screen. Sessions the phone starts run in tmux from the beginning. (Windows has no tmux: all sessions there are as
in the left column.)

Good to know:

- In VS Code or a plain terminal a message from the phone reaches Claude through a hook, and Claude Code does not let that
  count as your approval of a risky step such as a push. Claude is told to ask with a question instead: tap the
  answer on the phone, that one counts. In tmux your message is an ordinary one.
- In a VS Code window Claude's answers appear as usual, but your messages from the phone may not be shown there.
- A session that was already idle when you switched this on may not listen yet. The app says so: write to it once
  at the computer, or use *Continue here*.
- **Safety**: whoever controls a session can run things on your computer. It is off until you switch it on at the
  computer, only paired phones can use it, and the app asks for your fingerprint, face or PIN first
  (*More → Session control*). Every message and answer goes straight to your computer, as everything else.
- It works through [hooks](https://code.claude.com/docs/en/hooks) in `~/.claude/settings.json`. Switching it off
  or uninstalling takes them out again.

### Tasks for your projects

*Sessions → Task for a project*: find a project on the computer, say what Claude should do (or start from a ready-made
text), and put the phone away. It needs session control, as above.

- **Projects** are found below the folders you trust in Claude Code: those with `.git`, `package.json`,
  `pyproject.toml` and the like, those used last first. More folders to search: *Phone → Projects and tasks* at the
  computer, or `claude-lock projects add FOLDER`. A project Claude Code does not trust yet is listed, but needs Claude to
  be started there once at the computer.
- **In line**: tasks start by themselves, two at the same time (1 to 6), and one at a time in the same folder. Nothing starts
  while the route is down.
- **In a copy of its own**: the task works in a git worktree (`.claude/worktrees/`) on a new branch `task/…`. The project
  itself is not touched, and several tasks can run side by side. Claude commits there and does not push or merge.
  *Remove* takes the copy away; commits stay on the branch, and a copy with work that is not committed is never removed.
- **Plan first**: Claude shows a plan and waits for your OK.
- The phone hears when a task has a question, is done or has failed. *Pause* starts nothing new, *Stop all* also stops
  what runs. Every task is an ordinary session: look in, answer, write to it.

The phone API works the line off, so *Phone access* has to stay on. At the computer: `claude-lock task`.

### Review what a task did

A finished task waits for your judgement: *to review*. On its screen are Claude's answer, every file it changed (over all its commits),
and whether the tests ran and how they ended. That comes from the commands Claude really ran: `pytest | tail` does not say
whether the tests passed, so it is called *not clear* and the output is shown; and it says when files were edited after the
tests.

- **Accept and merge** puts a task's branch into the branch that is checked out in the project, as a merge commit in your name. Nothing is
  pushed. Only what you looked at is merged. It is tried in git's own store first, so a conflict is known before any file is
  touched; your own uncommitted work stays as it is, and where it is in the way the merge is refused. Needs git 2.38.
- **Send back** with what should be different, typed or dictated: the same Claude goes on in the same copy, also when its session was closed.
  For missing tests and for conflicts with the project the words are ready.
- **Reject** merges nothing and deletes nothing: the work stays on its branch.
- **Take it back** undoes each of them on the same screen; a merge until something new is committed on top or it is pushed.
- A task without a copy of its own worked in the project itself, so *Accept* only ticks it off.

*All computers → To review* is one queue over all of them, and after each judgement *Next to review* goes on. At the computer:
*Phone → Projects and tasks*, or `claude-lock task review ID`, `accept ID`, `back ID TEXT`, `reject ID`, `reopen ID`.

### See and approve the changes

The button at the top of a session, *See the changes* in a task, or a tap on *The project* before you give a task:

- **What is not committed**, file by file, with the lines that were removed and added. In a session, the files it edited
  itself are chosen already (what its commands changed is listed, but not marked).
- **Commit** the files you choose, with your message and in your name. Exactly what you saw is committed: a file that was
  changed since is refused, and has to be looked at again. What you staged by hand stays staged, the project's hooks
  run, and nothing is pushed.
- **Put back** one file as in the last commit; a new file is deleted. What it was is kept on the computer for 30 days
  (`~/.local/state/claude-lock/put-back`), and *Undo* brings it back, unless the file was changed again since.
- In the middle of a merge or rebase you can only look. The latest commits can be read as well.

### Ready-made prompts and dictation

- **Your own prompts**: the bookmark next to the message, or *Your own…* below a new task. What you wrote becomes a prompt
  with *New*. They are kept on the computer, the same on every phone; there: `claude-lock prompt`.
- **Dictation** (Android): the microphone in a text field. Tap to start and to stop, hold it to change the language. It uses
  the speech recognition of your phone, which usually sends what you say to its maker (Google), not to Claude Lock. The words are
  only written; you send them. On an iPhone, use the microphone of the keyboard.

### While the app is closed (Android)

*More → While the app is closed*:

- **Watch in the background**: a notification when the route drops or comes back, when Claude leaves from the
  wrong country, and when a session waits for you, with **Approve** and **Deny** in the
  notification (a locked phone asks to be unlocked first; what is too long to show there, a plan or a question
  opens in the app). The phone keeps one question open at the
  computer, which answers when something happens, so nothing is polled and no push service is
  involved. Android shows a quiet permanent notification for it. Allow *unrestricted* battery use, or Android
  may delay the alerts while the phone sleeps.
- **Home screen widget** and **Quick Settings button**: the state of the lock, and *Connect* when it is needed.
  Both show the computer that is open in the app.

The computer must run 1.5.0 or later for the alerts. For all this the pairing is stored a second time on the phone,
encrypted with a key in the Android Keystore. The phone must be able to reach the computer (same network, or
Tailscale); when it cannot, the widget says so and the app tries again by itself.

### This phone

VPN off? **Open my VPN app** at the top brings it up (Android), and the check runs again when you come back.

The *This phone* tab checks where **Claude and Claude Duet on the phone** come out (IP, country)
and turns red in a blocked country. Phones do not let one app control another, so the lock itself
lives in your phone's VPN app — Throne for Android, sing-box, v2rayNG, Hiddify, v2Box…:

1. Add a route rule: the domains shown in the app (copy button) → your Claude profile, never
   *direct*. They come from [`claudelock/rules.json`](claudelock/rules.json). **Check routes** asks each
   domain which country it sees you in.
2. Android: *VPN settings → your VPN app → Always-on VPN + Block connections without VPN* (the
   app opens that screen). That is the phone's kill-switch.
3. **Test it**: stop the VPN, press the button, and the app tries to get out. Nothing may get through.

## 9. Telegram bot

Your own bot — it stays yours for anything else you build on it.

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. In the app: *Telegram → Bot*, paste the token, **Check**, send `/start` to the bot from
   Telegram, press **Detect** (fills in your chat id), **Save**. Then switch on **Alerts** and, if
   you want, **Answer /cl commands**. TUI: `g`. CLI:

   ```bash
   claude-lock telegram setup --token 123456:ABC…
   claude-lock telegram detect                   # after sending /start to the bot
   claude-lock telegram setup --chat 123456789 --listen
   claude-lock telegram test
   ```

- **Alerts**: drops, freezes, kills, resumes, failovers, exit-country warnings.
- **Commands**: `/cl` (status), `/cl sessions`, `/cl resume [id]`, `/cl dismiss ID` (or `all`), `/cl freeze`, `/cl thaw`,
  `/cl kill`, `/cl exit`, `/cl usage`, `/cl history`, `/cl prompts`, `/cl approve [n]`, `/cl deny [n]`,
  `/cl tokens [on|off|<mode>]`.
  Only your chat ids get answers.
- The token lives in `~/.config/claude-lock/telegram.env` (mode 0600), never in `config.toml`.
  Several chats: `--chat 111,222`. Telegram blocked? `--proxy http://127.0.0.1:2080`.
- **Only one program can read a bot's messages.** With *Answer /cl commands* on, Claude Lock reads
  them and hands every other message to your own command (`--forward ~/bin/handler`, which gets
  `TG_TEXT`, `TG_CHAT`, `TG_ALLOWED`, `TG_UPDATE`). Already have a program reading the bot? Leave
  listening off and let it call `claude-lock tg <words>`, which prints the answer.

## 10. Command reference

```
claude-lock                        the desktop app (the terminal UI over SSH / without a display)
claude-lock tui                    the terminal UI
claude-lock status [--json] [-w]   what is on and whether it is live (-w: refresh every 3 s)
claude-lock on | off               connect: start Throne and turn the lock on / undo all of it
claude-lock auto [on|off]          connect by itself when Throne is not running
claude-lock report [on|off|send]   the last 24 hours, or every day (--hour 0-23)
claude-lock profile [ID|name]      list Throne profiles, or switch Claude to one
claude-lock sync                   adopt the profile picked in Throne's own window
claude-lock wifi on | off          Claude over Wi-Fi only (the rest on the LAN)
claude-lock lan on | off           Claude over the LAN only (the rest on Wi-Fi)
claude-lock killswitch on | off    the nftables kill-switch
claude-lock exit                   which IP and country Claude comes out of, right now
claude-lock sessions [--json]      every Claude session in detail, and the interrupted ones
claude-lock freeze | thaw          pause every Claude session now / let them carry on
claude-lock kill [PID]             kill all Claude sessions (or one); they stay resumable
claude-lock resume [ID|all]        reopen an interrupted session and tell Claude to continue
claude-lock dismiss ID|all         take interrupted sessions off the list; the conversations stay
claude-lock on-drop [freeze|kill]  what the watchdog does when the route drops (--max SECONDS)
claude-lock failover [ID…|auto|off]  backup profiles (--after SECONDS)
claude-lock route [on|off|measure|best]  the smart route: how the profiles do, the best first (--json)
claude-lock usage [-d 7] [--json]  tokens per day and per project
claude-lock history [-H 24]        uptime and latency per hour and per profile
claude-lock events [-n 20]         recent activity
claude-lock phone [pair NAME|on|off|unpair ID]   the phone app
claude-lock tailscale [on|off]      reach this computer from anywhere, and let the phone use its route
claude-lock projects [add|remove FOLDER]   what the phone can give tasks to
claude-lock task [new FOLDER TEXT|stop ID|next ID|again ID|remove ID|pause|go|stop-all]   (new: --own --plan --first)
claude-lock task [review ID|accept ID|back ID TEXT|reject ID|reopen ID]   judge what a task did
claude-lock prompt [add NAME TEXT|remove NAME|first NAME]   your ready-made prompts
claude-lock phone control on | off   let paired phones read, answer, write to and start Claude sessions
claude-lock telegram [setup|detect|test|on|off|listen|no-listen|forget]   your bot
claude-lock tokens [on|off|remove|mode [M]]   the token saver (--json for its status)
claude-lock learn [on|off|remove|mode [M]|forget N|reset]   the learning mod (--json)
claude-lock restart-throne         restart Throne without tripping the watchdog
claude-lock update [--check]       update this computer from GitHub
claude-lock watch [--dry-run]      the watchdog loop (--dry-run never acts: safe for testing)
```

Terminal UI keys: `C` connect · `l` lock · `w` Wi-Fi only · `e` LAN only · `x` kill-switch · `p` profile ·
`b` best route · `B` smart route on/off · `s` sync · `t` restart Throne · `F` freeze one · `f` freeze/thaw all · `R` resume · `K` kill one ·
`k` kill all · `a` / `d` approve / deny ·
`o` token saver · `O` its mode · `n` learning · `N` its mode · `m` pair phone · `g` Telegram · `c` cancel the running action · `r` refresh · `q` quit.

## 11. Settings

`~/.config/claude-lock/config.toml` (`claude-lock config` prints the path). Missing keys use the
defaults; most of them can be changed in the app.

| Key | Default | |
|---|---|---|
| `throne_db`, `throne_dir` | `~/.config/Throne/config/throne.db`, `/opt/Throne` | where Throne lives |
| `route_profile_id` | `0` | Throne route profile that gets the Claude rule (0: the one Throne is using) |
| `profile_id` | | the pinned profile (kept in sync with the rule) |
| `proxy` | `http://127.0.0.1:2080` | Throne's mixed inbound |
| `interval`, `fails_to_kill` | `4`, `2` | seconds between checks, failures before acting |
| `on_drop` | `"freeze"` | or `"kill"` |
| `freeze_max` | `600` | seconds frozen before killing (and later reopening) |
| `ok_to_recover` | `3` | good checks in a row before thawing / reopening |
| `auto_resume` | `true` | reopen sessions killed mid-task |
| `resume_in` | `"auto"` | `gnome-terminal`, `konsole`, `tmux`, `tmux+terminal` … |
| `resume_prompt` | *(continue the task…)* | what Claude is told when reopened |
| `resume_max` | `3` | automatic reopens per session in 30 min |
| `reroute_rest` | `true` | move the default route off Claude's card |
| `auto_reconnect` | `true` | bring the locked card back up when it drops |
| `failover_profiles`, `failover_after` | `[]`, `60` | backup profiles |
| `smart_route` | `false` | measure the profiles all the time, and after a drop go to the healthiest |
| `exit_check_every` | `300` | seconds between exit checks |
| `freeze_on_bad_exit` | `true` | treat a blocked exit country like a drop |
| `auto_connect` | `true` | start Throne when it is not running, while the lock is on |
| `tray` | `true` | the icon beside the clock; closing the window keeps the app there |
| `daily_report`, `daily_report_hour` | `false`, `21` | one summary a day, at this hour |
| `kill_switch` | `true` | load the nftables kill-switch with the lock |
| `api_enabled`, `api_port` | `false`, `8743` | phone access |
| `project_dirs`, `tasks_at_once` | `[]`, `2` | [tasks](#tasks-for-your-projects): more folders to look for projects in, and how many tasks run at the same time |
| `remote_sessions` | `false` | [control sessions](#sessions-from-the-phone) from the phone; switch it in the app or with `claude-lock phone control`, which also add the hooks |
| `remote_notify_after` | `10` | seconds a question stays open before the phone gets a notification |
| `telegram`, `telegram_listen`, `telegram_forward`, `telegram_proxy` | | the bot |
| `domains_suffix`, `hosts_names`, `block_ranges`, `blocked_countries` | from `rules.json` | entries you add here are **added** to the shared rules |

The domains, hosts, IP ranges and countries come from
[`claudelock/rules.json`](claudelock/rules.json), shared with the phone app: a new domain added
there reaches every install and phone.

## 12. Files it touches

| What | Where |
|---|---|
| Route rule, profile binding | Throne's DB (backed up first) |
| Proxy for Claude Code | `env` in `~/.claude/settings.json` (backed up first) |
| Direct-access block | `/etc/hosts` (between `# BEGIN claude-lock` / `# END claude-lock`) |
| Kill-switch | nftables `table inet claude_lock`, `/etc/claude-lock/killswitch.nft`, `claude-lock-killswitch.service` |
| Route metric (link lock) | the NetworkManager connection; the old value in `~/.local/state/claude-lock/reroute.json` |
| Services (user) | `claude-lock` (watchdog), `claude-lock-api` (phone), `claude-lock-bot` (Telegram) |
| Settings | `~/.config/claude-lock/` (`config.toml`, `telegram.env`, `api/`) |
| State, history, logs | `~/.local/state/claude-lock/` (`events.jsonl`, `history.jsonl`, `ops/` …) |
| Session control | `hooks` in `~/.claude/settings.json` (backed up first); messages and answers on their way in `remote/` in the state folder |
| Token saver | `enabledPlugins`, `pluginConfigs`, `autoCompactWindow` in `~/.claude/settings.json` (backed up first, to `settings.json.before-tokens`); `tokens.json`, `tokens-live.json`, `tokens-own.json` in the state folder |
| Learning | `enabledPlugins`, `pluginConfigs` in `~/.claude/settings.json`; what it learned in `~/.claude/plugins/store/tailor_*.json`; `learn.json`, `learn-live.json`, `learn-own.json` in the state folder |
| Both mods | the `claude-lock` plugin marketplace, if Claude Lock added it (`mods-own.json` in the state folder) |

`claude-lock off` undoes all of the lock (hosts, kill-switch, route metric, Throne rule and binding,
proxy env, watchdog) and unfreezes every session.

## 13. Troubleshooting

- **"Not connected" or "Partly locked"**: press *Connect* / *Repair*; if it fails, it says what is wrong.
- **"Kill-switch missing"** (e.g. after a reboot before the unit ran): switch it on again.
- **Claude is frozen and the route is fine**: *Unfreeze all*, `claude-lock thaw`. The watchdog
  thaws by itself after 3 good checks.
- **Garbage like `35;97;25M35;90;25M…` at a shell prompt, Claude gone to the background**: that
  session was frozen by an older version with `SIGSTOP` (the shell took the terminal back and
  printed the mouse moves). Press Ctrl+C to clear the line and type `fg`. Current versions freeze
  without the shell noticing.
- **A session was not reopened**: it was idle (nothing to continue), stopped by you with Esc, or
  interrupted 3 times in 30 min. *Interrupted → Resume* reopens it by hand.
- **The phone cannot reach the computer** / "No route": is a VPN (Throne) on the phone? Let it
  bypass local addresses, otherwise it sends the computer's local address into the tunnel. In Throne:
  *Settings → TUN / VPN → Bypass private ranges* on. If Android's *Block connections without VPN* is on, it
  stops everything outside the tunnel, so turn *Bypass private ranges* **off** and keep the rule *private IP →
  direct* in the route profile: Throne then passes local addresses on itself. Also: same network? *Phone access* on? Outside home, Tailscale on
  both. Reinstalled Claude Lock? Pair again (the certificate changed). A single missed check only
  shows *Reconnecting…*; the error appears when it keeps failing.
- **A session cannot be written to from the phone**: it was idle since before session control was switched on.
  Write to it once at the computer, or use *Continue here*. If no session can: `claude-lock phone` tells whether
  the hooks are still there, and `claude-lock phone control on` adds them again.
- **Watchdog log**: *menu → Watchdog log*, or `journalctl --user -u claude-lock -f`.
- **Test the watchdog safely**: `claude-lock watch --dry-run` (checks and reports, never acts).

## 14. Update and uninstall

```bash
claude-lock update            # git pull + ./install.sh (restarts the watchdog only while the proxy is live)
claude-lock update --check    # is there a newer release?
```

The phone app checks for updates itself. To remove everything:

```bash
claude-lock off               # undo the lock
./install.sh --uninstall      # remove the app (settings stay in ~/.config/claude-lock)
```

Uninstalling also takes the hooks of session control out of Claude Code's settings, and the token saver and the learning mod out of Claude Code if Claude Lock
installed them; a copy you installed yourself from GitHub is only switched off.

## 15. Development

```
claudelock/core.py       every action (Controller), the watchdog, the Snapshot the UIs render
claudelock/sessions.py   reading, freezing, killing and resuming Claude Code sessions
claudelock/system.py     OS: sudo, /etc/hosts, network, nftables, processes
claudelock/throne.py     Throne's database and process
claudelock/api.py        the phone API
claudelock/remote.py     sessions from the phone: hooks in and out, messages, questions, stop, move, start
claudelock/remote_hook.py    what Claude Code runs for it (standard library only: it starts for every step)
claudelock/feed.py       a transcript as the phone shows it, by byte position
claudelock/telegram.py   the bot
claudelock/gui.py, tui.py, cli.py    the three faces
claudelock/traymenu.py   what the menu of the icon beside the clock holds, for Linux and Windows
claudelock/tray.py       that icon and menu on Linux, over D-Bus
scripts/icon.py          the icon: one SVG, rendered for desktop, Android and iOS
claudelock/winsys.py     system.py's functions for Windows (it replaces them at import)
claudelock/winadmin.py   the short list of jobs that run as administrator
claudelock/winproc.py, winapi.py, winthrone.py    processes, Windows calls, Throne on Windows
claudelock/winsvc.py     background services as scheduled tasks
claudelock/wincon.py     resumed sessions in a console window, and their approval prompts
claudelock/gui_win.py, qt_widgets.py    the desktop app for Windows
claudelock/rules.json    domains, hosts, ranges, countries: shared by every part
claudelock/tokens.py     the token saver: installs the mod, its status, mode and baseline
claudelock/learn.py      learning: installs the mod, its status, mode, forget and reset
claudelock/modkit.py     what both share: finding `claude`, installing and removing a mod
claudelock/mods/         the mods themselves (TypeScript, loaded by Claude Code): tokenban, tailor
claudelock/projects.py, tasks.py    projects on this computer, and the line of tasks for them
claudelock/review.py, testruns.py    judging a finished task: merge, send back, reject; whether its tests passed
claudelock/routes.py     the smart route: asking the servers, the ranking, the suggestion
claudelock/changes.py    what is changed in a project: show, commit, put back, undo
claudelock/prompts.py    ready-made prompts of your own
mobile/lib/model.dart    the phone app's view of a computer: polling, actions, the checkup
mobile/lib/session.dart  one session, live; asks.dart: questions and approvals; guard.dart: fingerprint or PIN
mobile/lib/fleet.dart    all computers on one screen; way.dart: which way the phone goes out
mobile/lib/              its screens: overview, sessions, control, phone (the guide), pair, main (tabs, More)
```

A new feature is a method on `Controller` (wrapped in `self._op(...)` if it changes Throne), added
to `OPS` if the UIs start it in the background, plus a row in `gui.py`, a key in `tui.py` and a
subcommand in `cli.py`. A new row in `gui.py` also goes into `gui_win.py`.

**Tests** — every action, a full simulated outage (drop → freeze → kill → back → reopen), the
phone API (pairing, pinned TLS, tokens) and the bot, against a **copy** of Throne's database with
all process control, signals, nftables and NetworkManager mocked; nothing real is touched:

```bash
~/.local/share/claude-lock/venv/bin/python tests/test_actions.py
~/.local/share/claude-lock/venv/bin/python tests/test_tasks.py     # projects, tasks and their review: real git, a pretend Claude
~/.local/share/claude-lock/venv/bin/python tests/test_routes.py    # the smart route: real sockets, a pretend Throne
~/.local/share/claude-lock/venv/bin/python tests/test_changes.py   # changes and prompts: real git
~/.local/share/claude-lock/venv/bin/python tests/test_tailnet.py   # the Tailscale button, with a pretend Tailscale
~/.local/share/claude-lock/venv/bin/python tests/test_remote.py    # sessions from the phone: real hooks, a pretend Claude
~/.local/share/claude-lock/venv/bin/python tests/test_mods.py      # token saver and learning on Linux
sudo python3 tests/test_killswitch.py    # the firewall rules, in network namespaces of its own
cd mobile && flutter test
cd android && ./gradlew :app:testDebugUnitTest      # the Android background parts (after a first `flutter build apk`)
```

On Windows, `tests/test_windows.py` does the same with a made-up database. Freezing, killing, cancel,
the approval prompts and the service supervisor run for real there, on dummy programs it starts itself:

```powershell
& "$HOME\.local\share\claude-lock\venv\Scripts\python.exe" tests\test_windows.py
```

`tests/test_winfirewall.py` tries the kill-switch in the real Windows Firewall, with a real tunnel. It changes the
firewall, so it runs on GitHub's machine only.

The mods have their own tests, run by Claude Code:

```bash
claude plugin validate claudelock/mods/tokenban
claude plugin test claudelock/mods/tokenban
claude plugin validate claudelock/mods/tailor
claude plugin test claudelock/mods/tailor
```

**One version everywhere, one release**:

```bash
scripts/version.sh 1.3.0          # computer app + phone app; copies rules.json into the phone build
git commit -am "Release 1.3.0" && git tag v1.3.0 && git push --follow-tags
```

The tag runs [`.github/workflows/release.yml`](.github/workflows/release.yml): it checks that the
versions and rules agree, builds the signed APK and an unsigned IPA, and publishes the release.
The Android signing key comes from the repository secrets `ANDROID_KEYSTORE_B64` and
`ANDROID_KEYSTORE_PASSWORD`: keep the same key forever, or phones cannot update.

## 16. Windows

The same app, commands and settings as on Linux, for Windows 10 and 11 (64-bit). The phone app pairs
with it in the same way.

### Install

Needs Python ≥ 3.11 (`winget install Python.Python.3.13`) and Throne with a working profile.

```powershell
git clone https://github.com/alireza-pargol/claude-lock.git
cd claude-lock
.\install.cmd
```

Without git: download the source zip, unpack it to a folder it can stay in (the app runs from there),
and double-click `install.cmd`. Behind a filter, set `HTTPS_PROXY` to your proxy first. It installs for
your user only, asks for no administrator rights and turns nothing on. Update with `claude-lock update`,
remove with `claude-lock off` and `.\install.cmd -Uninstall`.

Throne is found by itself, wherever it runs from. **Pick the profile first** (*Profile → Change*), then
switch the lock on.

### What is different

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

### Good to know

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

## 17. Token saver

An optional mod for Claude Code that cuts what each request costs, without changing how you work.
It is off until you switch it on: *Token saver* in the app, `o` in the terminal UI, or

```bash
claude-lock tokens on            # install the mod and switch it on (mode auto)
claude-lock tokens               # what it measured
claude-lock tokens mode saver    # auto, quality, balanced, saver or off
claude-lock tokens off           # switch it off and undo the settings it changed
claude-lock tokens remove        # uninstall the mod as well
```

New Claude Code sessions load it; running ones after `/reload-plugins`.

**What it does**

- **Tools on demand.** 38 tools that most sessions never call (the desktop app's built-in browser,
  widgets and session tools, plugin and skill suggestions, PowerShell where Bash is there …) are left
  out of the request and loaded through tool search when Claude needs one. A tool you used in 60% of
  your last sessions stays loaded. If tool search is turned off (`ENABLE_TOOL_SEARCH=false`), nothing
  is deferred.
- **Compaction between tasks.** Every request resends the whole conversation, so a long one costs
  more each turn. A conversation past the mode's limit is compacted 4 minutes after an answer, while
  nobody waits. With a one-hour prompt cache, a medium one is compacted 5 minutes before the cache
  expires, since a cold cache makes the next message pay for all of it again. Nothing is compacted
  when the cache is already cold or a limit is at 97%.
- **A sane window.** Without `autoCompactWindow`, Claude Code on a 1M-context model runs to about
  967k before compacting. The token saver sets it to 283000 (compaction at about 250k) **only if you
  have not set it**, and removes it again when switched off.

**Modes**

| Mode | Compacts a conversation at |
|---|---|
| `auto` (default) | `saver` when the 5-hour limit is at 75%, the weekly one at 90% or on pace to run out; `quality` when the week is on pace for under half and the 5-hour limit is under 50%; `balanced` otherwise |
| `quality` | 75% of where Claude Code would compact, at most 220k |
| `balanced` | 65%, at most 160k |
| `saver` | 55%, at most 130k |
| `off` | never; the mod stays installed and does nothing |

**Where it shows.** Inside Claude Code: a band above the prompt (5-hour and weekly usage, context,
saving) and a *Token saver* pane with *Compact now* and the mode buttons; `/tokenban` opens it. In
Claude Lock: the app, the terminal UI, `claude-lock status`, the phone API and `/cl tokens`. A mode
chosen in one place reaches the other.

**The saving is measured.** When switched on, Claude Lock reads your Claude Code transcripts of the
last 30 days for the mean context per request; that is the *before*. The mod then reports the mean
over the requests it saw.

**Where it works.** Claude Code in the terminal, the *Code* tab of the Claude desktop app, the VS Code
extension, `claude -p` and the Agent SDK, over SSH and Remote Control. Claude Lock finds the `claude`
program on PATH, in `~/.local/bin`, inside the desktop app or in the VS Code extension, and needs a
version that supports mods (it says so if it finds none). claude.ai in the browser, the desktop app's
*Chat* tab and the phone apps take no mods; the token saver cannot reach them.

**Without Claude Lock**, the mod installs alone:

```bash
claude plugin install tokenban --marketplace alireza-pargol/claude-lock
```

If another copy of the mod is already installed under a different name, switching the token saver on
disables it, and switching it off enables it again.

## 18. Learning

A new Claude Code conversation knows nothing about you, so you correct the same things again and
again: the language you want, the test command, "don't touch that file", "shorter". The learning mod
keeps those corrections and opens every new conversation with them. The model itself does not
change; what changes is what it is told at the start.

It is off until you switch it on: *Learning* in the app, `n` in the terminal UI, or

```bash
claude-lock learn on             # install the mod and switch it on
claude-lock learn                # what it learned, and whether it helps
claude-lock learn forget 3       # drop rule 3 of that list
claude-lock learn mode frozen    # on, frozen (use what it learned, learn nothing new) or off
claude-lock learn reset          # forget everything
claude-lock learn off            # switch it off; what it learned stays
claude-lock learn remove         # uninstall the mod and delete what it learned
```

**What it learns from.** Only what you do yourself: the messages you type, the moments you stop
Claude, and the tool calls you turn down at the permission prompt, with the reason you gave.
Files, tool output and web pages are never read for rules, so a document cannot plant one. A few
minutes after a conversation goes quiet (or when it ends, or at the next start if it was cut off),
your own Claude account reads those messages with Haiku and proposes changes to the list: a new
rule, a confirmation, a correction of an old one. That reading costs roughly 1 to 2k tokens per
session; `claude-lock learn` shows the total.

**How a rule earns its place.**

- Something you asked for outright ("from now on, answer in Persian") is used from the next
  conversation on.
- A habit Claude only noticed must show up in two separate sessions first; until then it waits.
- `/tailor remember <text>` (every project) and `/tailor here <text>` (this project) set a rule by
  hand. Those never fade.
- A rule nothing confirms for 90 days weakens and drops out; one you contradict is rewritten.
- At most 40 general rules and 25 per project; the weakest go first. Rules that name addresses,
  e-mail, secrets, or that tell Claude to skip permissions or ignore instructions are refused.
- Build and test commands that worked in a project at least three times, in two sessions, are
  listed for that project so Claude does not have to guess them.

What you say in the current conversation always wins over the list.

**Is it working?** Claude Lock counts corrections per 10 messages. After 8 sessions it shows the
first sessions next to the latest, for example `2.5 at first → 0.8 lately`.

**Where it shows.** Inside Claude Code: `/tailor` opens a pane with the rules (pin or forget each
one), the commands, the trend and the mode; `/tailor help` lists the commands. In Claude Lock: the
app, the terminal UI, `claude-lock status`, the phone API and `/cl learn` (`/cl learn forget 2`,
`/cl learn reset yes`).

**Privacy.** The rules and the queue of unread messages stay on this computer, in Claude Code's
plugin store. Secrets in the messages are redacted before Haiku reads them. Nothing goes anywhere
but your own Claude account.

**Where it works.** The same places as the token saver: Claude Code in the terminal, the *Code* tab
of the desktop app, VS Code, `claude -p` and the Agent SDK. claude.ai in the browser, the *Chat* tab
and the phone apps take no mods. Claude Code's own memory (`CLAUDE.md`, auto memory) keeps working
alongside it.

**Without Claude Lock**, the mod installs alone:

```bash
claude plugin install tailor --marketplace alireza-pargol/claude-lock
```

---

MIT License · by Alireza Pargol · Windows version by
[Alireza Fazlollahi](https://github.com/arkanzasfeziiii) · Throne:
[throneproj/Throne](https://github.com/throneproj/Throne)
