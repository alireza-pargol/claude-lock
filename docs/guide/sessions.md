# Claude sessions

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

## Approvals while nobody is at the computer

Claude Code asks before risky steps, even in auto mode. In a session reopened by Claude Lock that
question would wait for someone at the keyboard, so Claude Lock reads it from the session's tmux
screen and shows it under **Waiting for your approval** — in the desktop app, on the phone, and in
Telegram (`/cl prompts`, `/cl approve [n]`, `/cl deny [n]`; TUI `a` / `d`). *Approve* picks the
highlighted "Yes", *Deny* answers "No". Nothing is approved without you, and only sessions Claude
Lock started (in tmux) can be answered this way. With [session control](remote-sessions.md) on, this
works for every session, VS Code included, with the complete command or change to look at.
