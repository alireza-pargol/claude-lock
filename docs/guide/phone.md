# The phone app

Not installed yet? [Install and pair it](../start/phone.md).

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

## Several computers

Install Claude Lock on each of them and pair each one (*More → Computers → Pair*). Every computer keeps its own sessions,
tasks, projects and lock; nothing is shared between them.

- The name at the top switches between them, with a dot for the state and the number of questions waiting there.
- **All computers** (the button at the top right): the tasks and questions of every computer, each below its own name.
  *Needs you*, *To review*, *Working*, *In line* and *Finished* filter all of them at once. The button beside a name gives a task to
  that computer, and every task says where it runs.
- Notifications begin with the computer's name.
- Two names that look alike? *More → Computers → Rename* changes it on this phone only.
- One of them can be the phone's [way out](tailscale.md); reaching the others does not need that.

## While the app is closed (Android)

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

## This phone

VPN off? **Open my VPN app** at the top brings it up (Android), and the check runs again when you come back.

The *This phone* tab checks where **Claude and Claude Duet on the phone** come out (IP, country)
and turns red in a blocked country. Phones do not let one app control another, so the lock itself
lives in your phone's VPN app — Throne for Android, sing-box, v2rayNG, Hiddify, v2Box…:

1. Add a route rule: the domains shown in the app (copy button) → your Claude profile, never
   *direct*. They come from [`claudelock/rules.json`](../../claudelock/rules.json). **Check routes** asks each
   domain which country it sees you in.
2. Android: *VPN settings → your VPN app → Always-on VPN + Block connections without VPN* (the
   app opens that screen). That is the phone's kill-switch.
3. **Test it**: stop the VPN, press the button, and the app tries to get out. Nothing may get through.
