# Sessions from the phone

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
([*Watch in the background*](phone.md#while-the-app-is-closed-android)).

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

## Ready-made prompts and dictation

- **Your own prompts**: the bookmark next to the message, or *Your own…* below a new task. What you wrote becomes a prompt
  with *New*. They are kept on the computer, the same on every phone; there: `claude-lock prompt`.
- **Dictation** (Android): the microphone in a text field. Tap to start and to stop, hold it to change the language. It uses
  the speech recognition of your phone, which usually sends what you say to its maker (Google), not to Claude Lock. The words are
  only written; you send them. On an iPhone, use the microphone of the keyboard.
