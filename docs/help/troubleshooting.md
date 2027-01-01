# Troubleshooting

- **"Throne not found"**: install [Throne](https://github.com/throneproj/Throne/releases/latest) and open it once, so that it
  writes its settings. On Linux take the `.deb` or `.rpm`; for another place see [Linux](../start/linux.md#install).
- **"Choose a Throne profile for Claude first"**: Throne has no profile yet, or several. [Add one](../start/quick-start.md#add-your-profile-in-throne),
  then *Profile → Change*.
- **"Not connected" or "Partly locked"**: press *Connect* / *Repair*; if it fails, it says what is wrong.
- **"Kill-switch missing"** (e.g. after a reboot before the unit ran): switch it on again.
- **Claude is frozen and the route is fine**: *Unfreeze all*, `claude-lock thaw`. The watchdog
  thaws by itself after 3 good checks.
- **Garbage like `35;97;25M35;90;25M…` at a shell prompt, Claude gone to the background**: that
  session was frozen by an older version with `SIGSTOP` (the shell took the terminal back and
  printed the mouse moves). Press Ctrl+C to clear the line and type `fg`. Current versions freeze
  without the shell noticing.
- **A session was not reopened**: it was idle (nothing to continue), stopped by you with Esc, or
  interrupted 3 times in 30 min. *Interrupted → Resume* reopens it by hand.
- **The phone cannot reach the computer** / "No route": is a VPN (Throne) on the phone? Let it
  bypass local addresses, otherwise it sends the computer's local address into the tunnel. In Throne:
  *Settings → TUN / VPN → Bypass private ranges* on. If Android's *Block connections without VPN* is on, it
  stops everything outside the tunnel, so turn *Bypass private ranges* **off** and keep the rule *private IP →
  direct* in the route profile: Throne then passes local addresses on itself. Also: same network? *Phone access* on? Outside home, Tailscale on
  both. Reinstalled Claude Lock? Pair again (the certificate changed). A single missed check only
  shows *Reconnecting…*; the error appears when it keeps failing.
- **A session cannot be written to from the phone**: it was idle since before session control was switched on.
  Write to it once at the computer, or use *Continue here*. If no session can: `claude-lock phone` tells whether
  the hooks are still there, and `claude-lock phone control on` adds them again.
- **Watchdog log**: *menu → Watchdog log*, or `journalctl --user -u claude-lock -f`.
- **Test the watchdog safely**: `claude-lock watch --dry-run` (checks and reports, never acts).
