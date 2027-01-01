# Tasks for your projects

*Sessions → Task for a project*: find a project on the computer, say what Claude should do (or start from a ready-made
text), and put the phone away. It needs [session control](remote-sessions.md).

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

## Review what a task did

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

## See and approve the changes

The button at the top of a session, *See the changes* in a task, or a tap on *The project* before you give a task:

- **What is not committed**, file by file, with the lines that were removed and added. In a session, the files it edited
  itself are chosen already (what its commands changed is listed, but not marked).
- **Commit** the files you choose, with your message and in your name. Exactly what you saw is committed: a file that was
  changed since is refused, and has to be looked at again. What you staged by hand stays staged, the project's hooks
  run, and nothing is pushed.
- **Put back** one file as in the last commit; a new file is deleted. What it was is kept on the computer for 30 days
  (`~/.local/state/claude-lock/put-back`), and *Undo* brings it back, unless the file was changed again since.
- In the middle of a merge or rebase you can only look. The latest commits can be read as well.
