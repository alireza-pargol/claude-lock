# Quick start

Three steps on the computer; the phone is optional. Pick your system:
[Linux](#linux) · [Windows](#windows) · [Phone](#phone)

**You need** a proxy server of your own: a profile link (`vless://`, `trojan://`, `hysteria2://` …) or a subscription link.
And Claude Code, or claude.ai in the browser.

## Linux

**1. Throne.** From its [latest release](https://github.com/throneproj/Throne/releases/latest) download the package for your
system and open it to install: `debian-amd64.deb` for Ubuntu, Debian and Mint, `fedora-amd64.rpm` for Fedora. Then open
Throne once and [add your profile](#add-your-profile-in-throne).

**2. Claude Lock.** Paste this into a terminal.

Ubuntu, Debian, Mint:

```bash
sudo apt install -y git python3-venv python3-gi python3-gi-cairo gir1.2-adw-1
git clone https://github.com/alireza-pargol/claude-lock.git ~/claude-lock
~/claude-lock/install.sh
```

Fedora:

```bash
sudo dnf install -y git python3-gobject libadwaita
git clone https://github.com/alireza-pargol/claude-lock.git ~/claude-lock
~/claude-lock/install.sh
```

Keep the `claude-lock` folder: the app runs from it.

The desktop window needs Ubuntu 24.04, Mint 22, Debian 13 or newer. On Debian 12 the same app runs in the terminal:
`claude-lock tui`.

**3. Connect.** Open *Claude Lock* from the app menu and press **Connect**. It asks for your password once. When the top says
**Locked & live**, [you are done](#done).

## Windows

**1. Throne.** From its [latest release](https://github.com/throneproj/Throne/releases/latest) download
`windows-universal-installer.exe` and run it. Then open Throne once and [add your profile](#add-your-profile-in-throne).

**2. Claude Lock.**

1. Install Python: open *Terminal* (or *PowerShell*) and run `winget install Python.Python.3.13`. No winget? Use
   [python.org](https://www.python.org/downloads/).
2. Download [Claude Lock as a ZIP](https://github.com/alireza-pargol/claude-lock/archive/refs/heads/main.zip) and unpack it to
   a folder it can stay in, such as your user folder: the app runs from there.
3. Double-click `install.cmd` in that folder. If Windows asks whether you trust the file, allow it. The first time it
   downloads about 100 MB.

**3. Connect.** Open *Claude Lock* from the Start menu. Under *Profile* press **Change** and pick yours, then press
**Connect** and say *Yes* when Windows asks for permission. When the top says **Locked & live**, [you are done](#done).

## Add your profile in Throne

1. Copy your profile link.
2. In Throne's window press `Ctrl+V`. For a subscription link: right-click an empty place in the list, *Add subscription*.
3. Right-click the new profile, *Test → URL test*. A number in ms means it works.
4. Right-click it, *Start*.

## Done

- **Nothing to do every day.** Claude Lock keeps watch in the background, also with its window closed.
- Claude Code sessions that were open before: restart them once, so that they take the new route.
- Not sure what something is? Press the **?** beside it in the app.
- It does not work? [Troubleshooting](../help/troubleshooting.md).

## Phone

1. On an Android phone open the [latest release](https://github.com/alireza-pargol/claude-lock/releases/latest) and tap the
   `.apk` file. Allow the browser to install it when Android asks. (iPhone: [see here](phone.md#install).)
2. On the computer: *Claude Lock → Phone → Pair a phone → Show QR code*.
3. In the phone app: *Pair with a computer*, and point the camera at the code.

At home that is all: both in the same network. **To reach the computer from anywhere**, use Tailscale (free for personal
use): on the computer *Phone → Tailscale → Set up*; on the phone install
[Tailscale](https://play.google.com/store/apps/details?id=com.tailscale.ipn) and sign in with the same account.
[More about it](../guide/tailscale.md).

Want to write to Claude and give it tasks from the phone? Switch on *Phone → Control sessions* at the computer.
