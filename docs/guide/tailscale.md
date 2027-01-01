# Outside home: Tailscale

*Phone → Tailscale → Set up* on the computer (or `claude-lock tailscale on`; TUI: `m`) installs
[Tailscale](https://tailscale.com), opens its sign-in page and offers this computer to your phone as *exit node*:
the phone then goes out through the computer, with the same route and the same kill-switch. The window lists every
step and ticks it off by itself. Two of them only you can do, in Tailscale's console, and the right page opens
for them: allowing the exit node, and a DNS server with *Use with exit node* (the lock blocks Claude's names in the
computer's own). Throne has to run in TUN mode.

On the phone install Tailscale, sign in with the same account and choose the computer under *Exit node*. *This
phone → Go out through the computer* checks each step, up to where Claude really comes out.

- Everything on the phone then takes that way, Telegram and browser included, and the computer has to stay on. When
  it is gone, or its route does not get anywhere, the phone says so by itself (Android, with *Watch in the background*
  on): *Use my own internet* in that notification switches Tailscale's exit node off, and *Go through …* switches it
  on again when the computer is back. On an iPhone: *Exit node → None* in
  Tailscale. With its own internet the phone's Claude is no longer behind the computer's route, so use your own VPN
  app for it.
- **This phone goes out through** (*This phone*, Android) changes the way with one tap: *My own VPN*, any of your computers, or
  *No VPN*. Throne for Android is switched on from there; any other VPN app opens, and you connect in it. On your own VPN Tailscale is
  off: at home the computers are still reached over the Wi-Fi, if that app lets local addresses pass, and away from home
  they are not. A computer can be chosen when its Tailscale list is complete, up to *Allowed in Tailscale's console*.
- With *No VPN* the app keeps working: Tailscale still carries what goes to your computers, so sessions, tasks
  and approvals go on. *This phone* says so, and names the country the Claude app on the phone would leave from.
- When Throne on the computer is closed, Claude stays blocked on the phone too. Other sites go on, through the
  computer's plain internet: what is blocked on that connection does not open on the phone either.
- Android runs one VPN at a time, so Tailscale and Throne on the phone take turns; while Throne is the *always-on*
  VPN, Tailscale cannot start.
- Windows (1.10.0 or later): the button also asks for administrator rights once, so that the firewall lets the phone's
  traffic out through Throne's tunnel, and still nowhere else. A lock switched on before 1.10.0 has to be switched off
  and on once; the list says so.
- `claude-lock tailscale off` (or *Stop sending the phone through this computer*) takes the offer back; reaching the
  computer keeps working.
