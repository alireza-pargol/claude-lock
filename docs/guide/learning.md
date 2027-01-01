# Learning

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

## How a rule earns its place

- Something you asked for outright ("from now on, keep answers short") is used from the next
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
