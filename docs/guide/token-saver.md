# Token saver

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

## What it does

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

## Modes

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
