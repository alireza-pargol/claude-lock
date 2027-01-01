# Development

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
claudelock/help.json     what every "?" says: shared by the desktop apps, the terminal UI (helptext.py) and the phone (help.dart)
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
subcommand in `cli.py`. A new row in `gui.py` also goes into `gui_win.py`. A new
section gets its topic in `help.json` and a page in `docs/`; `tests/test_docs.py` fails while one of them is missing.

**Tests** — every action, a full simulated outage (drop → freeze → kill → back → reopen), the
phone API (pairing, pinned TLS, tokens) and the bot, against a **copy** of Throne's database with
all process control, signals, nftables and NetworkManager mocked; nothing real is touched:

```bash
python3 tests/test_docs.py                 # the guides and the help: links, topics, commands, settings (--web: download pages too)
~/.local/share/claude-lock/venv/bin/python tests/test_actions.py
~/.local/share/claude-lock/venv/bin/python tests/test_tasks.py     # projects, tasks and their review: real git, a pretend Claude
~/.local/share/claude-lock/venv/bin/python tests/test_routes.py    # the smart route: real sockets, a pretend Throne
~/.local/share/claude-lock/venv/bin/python tests/test_charts.py    # the charts without python3-gi-cairo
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
scripts/version.sh 1.3.0          # computer app + phone app; copies rules.json and help.json into the phone app
git commit -am "Release 1.3.0" && git tag v1.3.0 && git push --follow-tags
```

The tag runs [`.github/workflows/release.yml`](../.github/workflows/release.yml): it checks that the
versions and rules agree, builds the signed APK and an unsigned IPA, and publishes the release.
The Android signing key comes from the repository secrets `ANDROID_KEYSTORE_B64` and
`ANDROID_KEYSTORE_PASSWORD`: keep the same key forever, or phones cannot update.
