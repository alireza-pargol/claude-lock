# Claude Lock

Pin every Claude client (Claude Code, the VS Code extension, claude.ai in the browser) to **one
[Throne](https://github.com/throneproj/Throne) proxy profile**, optionally to **one link** (Claude on
Wi-Fi and the rest on the LAN, or the other way round), and **freeze every Claude session the moment
the route drops**, so nothing ever leaks out over the wrong connection. When the route is back the
sessions simply carry on; sessions that had to be killed are reopened and told to continue.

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
| Watchdog checks `api.anthropic.com` through the proxy every 4 s and freezes Claude after 2 failures | `systemctl --user status claude-lock` |
| Kernel kill-switch: nftables rejects any packet sent straight to Anthropic's API ranges, and a root unit loads it at boot | `table inet claude_lock`, `claude-lock-killswitch.service` |
| *Wi-Fi only* / *LAN only*: the profile's outbound is bound to that card (`sockopt.interface` for Xray, `bind_interface` for sing-box); if that card also holds the default route, its metric is raised so everything else leaves over the other link | Throne's DB, NetworkManager |

## When the route drops

1. After 2 failed checks the watchdog **freezes** every Claude process (`SIGSTOP`). A frozen process
   sends nothing, so this is as safe as killing it, but no work is lost.
2. Meanwhile it **reconnects** the locked link if that is what dropped, and, if you listed
   **backup profiles**, switches to the next one after `failover_after` seconds.
3. When 3 checks in a row pass again, it **thaws** the sessions; Claude retries its request and
   continues where it was.
4. If the route stays down longer than `freeze_max` (10 min), the sessions are **killed**, and the
   ones that were in the middle of a task are remembered. When the route is back they are
   **reopened** (`claude --resume <id> "<continue prompt>"`, in a new terminal or tmux) and told to
   continue. A session interrupted 3 times within 30 min is not reopened again automatically.

"In the middle of a task" comes from Claude Code itself: `~/.claude/sessions/<pid>.json` (status
`busy`) and the end of the conversation in `~/.claude/projects/…/<id>.jsonl` (a tool call or a
prompt still waiting for an answer). Sessions that died while busy for any other reason (crash,
OOM) are listed as *interrupted* too, for resuming by hand.

`on_drop = "kill"` in the config brings back the old behaviour (kill at once, reopen later).

## Exit check

Every 5 min the watchdog fetches `claude.ai/cdn-cgi/trace` **through the same route Claude uses**
and records the IP and country Claude really comes out of. A changed IP is logged; an exit in one
of `blocked_countries` is treated like a dropped route (sessions are frozen) until it changes.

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
- **Kill-switch**: proved live, without root: a direct connection to Anthropic must be refused.
- **Direct traffic**: established connections to Anthropic that bypass the proxy (should be none).
- **Exit**: IP, country and Cloudflare location Claude comes out of.
- **Wi-Fi / LAN**, **Throne**.
- **Claude sessions**: title, folder, terminal or VS Code, working / idle / frozen, model, context
  size, last prompt; kill one, freeze all, resume the interrupted ones.
- **Stability**: uptime per hour for the last 24 h, latency, and uptime per profile.

## CLI

```
claude-lock status [--json] [-w]   what is on, and whether it is live
claude-lock on | off               turn the whole lock on / undo all of it
claude-lock wifi on | off          Claude over Wi-Fi only (the rest on the LAN) / any route
claude-lock lan on | off           Claude over the LAN only (the rest on Wi-Fi) / any route
claude-lock sessions [--json]      every Claude session in detail, and the interrupted ones
claude-lock resume [ID|all]        reopen an interrupted session and tell Claude to continue
claude-lock freeze | thaw          pause every Claude session now / let them carry on
claude-lock on-drop [freeze|kill]  what the watchdog does when the route drops (--max SECONDS)
claude-lock killswitch on | off    the nftables kill-switch
claude-lock exit                   which IP and country Claude comes out of, right now
claude-lock history [-H 24]        uptime and latency per hour and per profile
claude-lock failover [ID…|off]     backup profiles, tried in order when the pinned one stays down
claude-lock telegram setup|detect|test|on|off|listen|no-listen|forget   your own bot
claude-lock phone [pair NAME|on|off|unpair ID]   the phone app: pair with a QR code, list devices
claude-lock update [--check]       update this computer from GitHub
claude-lock profile [ID|name]      list profiles, or switch Claude to one
claude-lock sync                   adopt the profile picked in Throne's own window
claude-lock restart-throne         restart Throne without tripping the watchdog
claude-lock kill [PID]             kill all Claude sessions (or one) now; they stay resumable
claude-lock events [-n 20]         recent activity
claude-lock watch [--dry-run]      the watchdog loop (--dry-run never acts: safe for testing)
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

## Telegram: your own bot

Make a bot with [@BotFather](https://t.me/BotFather), then set it up in the app (*Telegram*
group), the terminal UI (`g`) or the CLI:

```
claude-lock telegram setup --token 123456:ABC…      # checked with Telegram before saving
# send /start to your bot from Telegram, then:
claude-lock telegram detect                         # shows your chat id
claude-lock telegram setup --chat 123456789 --listen
claude-lock telegram test
```

The token and chat IDs are kept in `~/.config/claude-lock/telegram.env` (mode 0600), never in
`config.toml`. Several chats: `--chat 111,222`. If Telegram is blocked: `--proxy http://127.0.0.1:2080`.

- **Alerts**: drops, freezes, kills, resumes, failovers and exit-country warnings.
- **Commands** (`--listen`): `/cl` (status), `/cl sessions`, `/cl resume [id]`, `/cl freeze`,
  `/cl thaw`, `/cl kill`, `/cl exit`, `/cl history`. Only your chat IDs get answers.
- **The bot stays yours.** Telegram lets only one program read a bot's messages, so:
  - with `--listen`, Claude Lock reads them and hands every other message (and messages from other
    chats, flagged) to your own command: `--forward ~/bin/my-handler` (it gets `TG_TEXT`,
    `TG_CHAT`, `TG_ALLOWED`, `TG_UPDATE` as environment variables);
  - or leave listening off, keep your own program reading the bot, and let it call
    `claude-lock tg <words>` for the `/cl` messages (it prints the answer).

## Phone app (Android, iOS)

Watch and control the lock from the phone: status, sessions (freeze, kill, resume), live checks,
stability, activity, profile switch. Its **This phone** tab checks where Claude and Claude Duet
on the phone come out, and shows how to lock the phone's own VPN app (Throne for Android,
sing-box, v2rayNG…) to the Claude profile.

1. **Install**: open the latest [release](https://github.com/alireza-pargol/claude-lock/releases/latest)
   on the phone and tap `claude-lock-X.Y.Z.apk` (Android). The app shows when a newer one is out.
   iOS: Apple allows no install from a link; the unsigned `.ipa` works with SideStore / AltStore.
2. **Pair**: on the computer *Phone → Pair a phone* (or `claude-lock phone pair "My phone"`),
   then scan the QR code in the app.

The phone talks straight to this computer over HTTPS (port 8743): no cloud, no website. The
certificate is pinned from the QR code, each phone has its own token (stored only as a hash here,
in the Keystore/Keychain there) and can be removed one by one. At home the same Wi-Fi is enough;
outside, install Tailscale on both. Actions that need the sudo password are refused from the
phone instead of opening a dialog on an unattended screen.

## One version everywhere

`scripts/version.sh X.Y.Z` sets the version of the Linux app and the phone app and copies
`claudelock/rules.json` (the domains, hosts, IP ranges and countries every part uses) into the
phone build. Pushing the tag `vX.Y.Z` runs `.github/workflows/release.yml`, which builds the APK and
the IPA and publishes the release. `claude-lock update` updates this computer from GitHub.

## Settings

`~/.config/claude-lock/config.toml`: Throne paths, route profile, proxy port, check URL, the
domains and hosts to pin, the watchdog interval and failure count, `on_drop`, `freeze_max`,
`auto_resume`, `resume_in` (`auto`, `gnome-terminal`, `konsole`, `tmux`, `tmux+terminal`),
`resume_prompt`, `reroute_rest`, `auto_reconnect`, `failover_profiles`, `blocked_countries`,
`kill_switch`, `block_ranges`, `telegram`, `telegram_listen`, `telegram_forward`, `telegram_proxy`. Missing keys use the defaults,
so the same install works on another machine after adjusting a few lines.

## Tests

```
~/.local/share/claude-lock/venv/bin/python tests/test_actions.py
```

Runs every action (on, off, Wi-Fi/LAN on/off, profile switch, sync), the transcript reader, and a
full simulated outage (drop → freeze → kill → back → auto-resume, and a short drop that only
freezes) against a **copy** of Throne's database with fake hosts/settings files and all process
control, signals, nftables and NetworkManager mocked: nothing real is touched and nothing is
killed.

## Adding features

`claudelock/core.py` holds every action (`Controller`), the watchdog and the `Snapshot` the UIs
render; `claudelock/sessions.py` reads, freezes, kills and resumes Claude Code sessions.
A new feature is a method on `Controller` (wrapped in `self._op(...)` if it changes things),
plus a row or button in `gui.py`, a key in `tui.py` and a subcommand in `cli.py`.
