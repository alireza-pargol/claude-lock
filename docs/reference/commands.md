# Commands

Everything the app does, for the terminal and for scripts. `claude-lock COMMAND --help` has the details.

```
claude-lock                        the desktop app (the terminal UI over SSH / without a display)
claude-lock tui                    the terminal UI
claude-lock status [--json] [-w]   what is on and whether it is live (-w: refresh every 3 s)
claude-lock on | off               connect: start Throne and turn the lock on / undo all of it
claude-lock auto [on|off]          connect by itself when Throne is not running
claude-lock report [on|off|send]   the last 24 hours, or every day (--hour 0-23)
claude-lock profile [ID|name]      list Throne profiles, or switch Claude to one
claude-lock sync                   adopt the profile picked in Throne's own window
claude-lock wifi on | off          Claude over Wi-Fi only (the rest on the LAN)
claude-lock lan on | off           Claude over the LAN only (the rest on Wi-Fi)
claude-lock killswitch on | off    the nftables kill-switch
claude-lock exit                   which IP and country Claude comes out of, right now
claude-lock sessions [--json]      every Claude session in detail, and the interrupted ones
claude-lock freeze | thaw          pause every Claude session now / let them carry on
claude-lock kill [PID]             kill all Claude sessions (or one); they stay resumable
claude-lock resume [ID|all]        reopen an interrupted session and tell Claude to continue
claude-lock dismiss ID|all         take interrupted sessions off the list; the conversations stay
claude-lock on-drop [freeze|kill]  what the watchdog does when the route drops (--max SECONDS)
claude-lock failover [ID…|auto|off]  backup profiles (--after SECONDS)
claude-lock route [on|off|measure|best]  the smart route: how the profiles do, the best first (--json)
claude-lock usage [-d 7] [--json]  tokens per day and per project
claude-lock history [-H 24]        uptime and latency per hour and per profile
claude-lock events [-n 20]         recent activity
claude-lock phone [pair NAME|on|off|unpair ID]   the phone app
claude-lock tailscale [on|off]      reach this computer from anywhere, and let the phone use its route
claude-lock projects [add|remove FOLDER]   what the phone can give tasks to
claude-lock task [new FOLDER TEXT|stop ID|next ID|again ID|remove ID|pause|go|stop-all]   (new: --own --plan --first)
claude-lock task [review ID|accept ID|back ID TEXT|reject ID|reopen ID]   judge what a task did
claude-lock prompt [add NAME TEXT|remove NAME|first NAME]   your ready-made prompts
claude-lock phone control on | off   let paired phones read, answer, write to and start Claude sessions
claude-lock telegram [setup|detect|test|on|off|listen|no-listen|forget]   your bot
claude-lock tokens [on|off|remove|mode [M]]   the token saver (--json for its status)
claude-lock learn [on|off|remove|mode [M]|forget N|reset]   the learning mod (--json)
claude-lock restart-throne         restart Throne without tripping the watchdog
claude-lock config                 where the settings file is
claude-lock gui                    the desktop app, whatever the display
claude-lock update [--check]       update this computer from GitHub
claude-lock watch [--dry-run]      the watchdog loop (--dry-run never acts: safe for testing)
```

The terminal UI's keys: `?` help · `C` connect · `l` lock · `w` Wi-Fi only · `e` LAN only · `x` kill-switch · `p` profile ·
`b` best route · `B` smart route on/off · `s` sync · `t` restart Throne · `F` freeze one · `f` freeze/thaw all · `R` resume · `K` kill one ·
`k` kill all · `a` / `d` approve / deny ·
`o` token saver · `O` its mode · `n` learning · `N` its mode · `m` pair phone · `g` Telegram · `c` cancel the running action · `r` refresh · `q` quit.
