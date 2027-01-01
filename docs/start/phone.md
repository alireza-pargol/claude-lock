# Phone

What the app can do is in [the phone app](../guide/phone.md).

## Install

- **Android**: on the phone open the
  [latest release](https://github.com/alireza-pargol/claude-lock/releases/latest) and tap
  `claude-lock-X.Y.Z.apk`; allow installing from the browser if asked. Later versions install over
  it, and the app tells you when one is out (*Update* in the banner, or *More → Check for
  updates*).
- **iOS**: Apple allows no install from a link. The release's `-unsigned.ipa` can be installed with
  [SideStore](https://sidestore.io) or AltStore.
- With a USB cable: `adb install -r claude-lock-X.Y.Z.apk`.

## Pair with the computer

1. On the computer: *Phone → Pair a phone* (or `claude-lock phone pair "My phone"`; TUI: `m`).
   This turns *Phone access* on and shows a QR code.
2. In the app: **Pair with a computer** and scan it (or copy the link and *Paste a pairing link*).

The phone talks **straight to your computer** over HTTPS on port 8743 — no cloud, no website. The
computer's certificate is pinned from the QR code, each phone gets its own token (kept only as a
hash on the computer, in the Keystore / Keychain on the phone), and *Phone* lists the paired
phones with *Remove*. At home both just need the same network (the computer on your phone's
hotspot works too); outside, set up [Tailscale](../guide/tailscale.md).
Actions that need
your sudo password are refused from the phone instead of popping a dialog on an unattended screen.
