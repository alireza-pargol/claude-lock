# Claude Lock

**Keep Claude on the one route you chose, and never let it leak out over another one.**

Claude Lock ties Claude Code, the VS Code extension and claude.ai to one profile of the
[Throne](https://github.com/throneproj/Throne) proxy app. When that route drops, your sessions pause; when it is back,
they carry on. You watch and control all of it from the desktop or from your phone.

Linux · Windows 10/11 · Android · iOS (sideload)

## Download

| | What it is | Get it |
|---|---|---|
| **Claude Lock** for the computer | this app | [Linux](docs/start/quick-start.md#linux) · [Windows](docs/start/quick-start.md#windows) |
| **Claude Lock** for the phone | watch and control it from anywhere | [Android APK](https://github.com/alireza-pargol/claude-lock/releases/latest) · [iOS](docs/start/phone.md#install) |
| **Throne** (needed) | the proxy app that holds your route | [Linux and Windows](https://github.com/throneproj/Throne/releases/latest) · [Android](https://github.com/throneproj/ThroneForAndroid/releases/latest) |
| **Tailscale** (optional) | reach the computer when you are not at home | [Computer](https://tailscale.com/download) · [Android](https://play.google.com/store/apps/details?id=com.tailscale.ipn) · [iOS](https://apps.apple.com/app/tailscale/id1470499037) |

You bring the server: Throne needs a proxy profile or a subscription link of your own. Claude Lock does not include one.

## Quick start

1. **Throne**: install it, add your profile, press *Start*.
2. **Claude Lock**: install it ([Linux](docs/start/quick-start.md#linux), [Windows](docs/start/quick-start.md#windows)).
3. Open *Claude Lock* and press **Connect**. When it says **Locked & live**, you are done.

**[The quick start](docs/start/quick-start.md)** has every step to copy, for each system. Inside the app, the **?** beside a
section says what it is, what it shows and what its switches do.

## What it does

- **Pins** Claude to one profile, and if you like to one network card: [the route](docs/guide/route.md)
- **Blocks** every other way out with a kill-switch: [kill-switch](docs/guide/route.md#kill-switch)
- **Pauses** sessions when the route drops and continues them afterwards: [sessions](docs/guide/sessions.md)
- **Shows** route, exit country, stability and token use, live: [everyday use](docs/guide/everyday.md)
- **Runs Claude from your phone**: read along, answer, approve, hand out tasks, review the result:
  [phone app](docs/guide/phone.md), [tasks](docs/guide/tasks.md)
- **Alerts** you through your own [Telegram bot](docs/guide/telegram.md)
- **Spends fewer tokens** and **remembers your corrections**, both optional: [token saver](docs/guide/token-saver.md),
  [learning](docs/guide/learning.md)

## Guides

| I want to … | |
|---|---|
| set it up | [Quick start](docs/start/quick-start.md) · [Linux](docs/start/linux.md) · [Windows](docs/start/windows.md) · [Phone](docs/start/phone.md) |
| know how a part works | [All guides](docs/README.md) |
| fix something | [Troubleshooting](docs/help/troubleshooting.md) |
| update or remove it | [Update and uninstall](docs/help/update.md) |
| look something up | [Commands](docs/reference/commands.md) · [Settings](docs/reference/settings.md) · [Files it touches](docs/reference/files.md) |
| change the code | [Development](docs/development.md) · [Roadmap](ROADMAP.md) |

---

MIT License · by Alireza Pargol · Windows version by [Alireza Fazlollahi](https://github.com/arkanzasfeziiii) · Throne:
[throneproj/Throne](https://github.com/throneproj/Throne). An independent project, not made by Anthropic.
