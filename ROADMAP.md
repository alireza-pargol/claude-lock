# Roadmap

What comes next, in order. Every step works on Linux, Windows and the phone app, or says on the screen why it
does not on one of them. A step is done when it has tests, was tried on a real phone, and is in the
[guides](docs/README.md) and in the help of the app.

Rules for all of them:

- Whatever could weaken the lock is switched on at the computer only, never from a phone.
- Nothing is guessed: every step the app asks for is one it can check, and it shows the result by itself.
- When something breaks, the way back is on the same screen.

## 1. Tailscale with one button (1.7.0)

Built. Tried on a real Linux computer and Android phone; on Windows by the automated tests only.

Reach the computer from anywhere, and let the phone use the computer's route, without a terminal.

- One button on the computer: installs Tailscale, signs in, offers the computer as exit node. The two things only
  Tailscale's console can do open in the browser on the right page, and get their tick by themselves.
- The phone app has the other half: app installed, computer reachable, exit node chosen, Claude's route tested.
- Checks that Throne runs in TUN mode and that the kill-switch covers the phone.
- Windows: reaching the computer; its route came with step 4.

## 2. Tasks for a project, from the phone (1.8.0)

Built. Tried on a real Linux computer and Android phone; on Windows by the automated tests only.

Find a project on the computer, hand it a task, see the result.

- **Find**: search the folders below the ones you chose on the computer (projects are folders with `.git`,
  `package.json`, `pyproject.toml`, `pubspec.yaml` …), latest first, with branch, last commit and unsaved changes.
- **Give**: a task in your own words or from a template, now or in line after the one that runs. A new
  session in that folder, or the next message for one that is open. Optionally on a branch or worktree of its own, so
  that several tasks do not get in each other's way.
- **Follow**: waiting, running, needs you, done, failed. One notification when it needs you and one when it is done.
- **Control**: how many at the same time, which folders, stop all. Nothing starts while the route is down.
- A folder Claude Code does not trust yet has to be trusted at the computer once.

## 3. See and approve the changes (1.9.0)

Built. Tried on a real Linux computer and Android phone; on Windows by the automated tests only.

- The changes of a session or task as a diff per file, on the phone; commit, or put a file back.
- Ready-made prompts of your own, for tasks and messages; dictation with the phone's own speech recognition (Android).

## 4. The phone on its own feet (1.10.0)

Built. The alert was tried on a real Android phone. The Windows firewall rule was tried in a real Windows Firewall with a
real tunnel, on GitHub's machine; Tailscale on a real Windows computer was not tried yet.

- The computer or its route is gone while the phone goes out through it: the phone says so by itself, and one button
  brings back its own internet. When the computer is back, another one goes through it again. (Android; an iPhone
  shows it when the app is opened.)
- Why some sites stayed silent on the phone when Throne on the computer is closed: ordinary sites do work. The ones that
  did not are blocked by name on the internet connection the computer uses, for every device there. The app says so.
- Exit node on Windows: the kill-switch tells the phone's traffic in Throne's tunnel apart from everything else.

## 5. Several computers (1.11.0)

Built. Tried with one Android phone and two real Linux computers; giving tasks to both at once by the automated tests only.

- All computers on one screen: what needs you, works, is in line or finished, each below the computer it belongs to. Every
  task and notification says which computer it is about.
- The phone on its own internet is no alarm while Tailscale still reaches the computer: the app says what works and what
  does not, and one button goes through the computer again.

## 6. The phone's way out, with one tap (1.12.0)

Built. Tried on a real Android phone with Throne and one computer; choosing between two computers by the automated tests only.

- *This phone goes out through*: its own VPN app, any of the computers, or no VPN. Throne for Android is switched on from there,
  other VPN apps open. Tailscale comes back by itself when a computer is chosen.
- An address where another network answers is passed over, and only a wrong certificate is called one.

## 7. Review, and the smart route (1.13.0)

Built. Tried on a real Linux computer and Android phone; on Windows by the automated tests only.

- **Review**: finished tasks of all computers in one queue, with the answer, the changes and how the tests ended. Accept and merge, send
  back with words, or reject, and take each of them back.
- **Smart route**: the profiles are measured all the time without touching Throne; after a drop Claude goes to the healthiest one, and a
  better one is suggested while the one in use keeps dropping.

## 8. Easy to start, easy to understand (1.14.0)

Built. Tried on a real Linux computer; on Windows by the automated tests only.

- **Guides**: a short README, a quick start for each system, and one page for each part in [docs](docs/README.md).
- **Help in the app**: a **?** beside the sections says what each is, what it shows and what its switches do; the same words on
  Linux, Windows and the phone. Without Throne, the big button leads to its download.
