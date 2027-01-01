# The route

Claude leaves through one Throne profile, the one you pin. This page is about choosing it, what happens when it drops, and
what keeps Claude from leaving any other way.

## The profile

*Profile → Change* (or `claude-lock profile`) lists every profile Throne knows and switches Claude to one. If you picked another
one in Throne's own window, *Sync from Throne* (`claude-lock sync`) adopts it. Throne restarts for a few seconds; sessions are
not frozen for that.

## When the route drops

1. After 2 failed checks the watchdog **freezes** every Claude process. A frozen
   process sends nothing at all — as safe as killing it, but no work is lost. Each process is moved
   into a systemd scope of its own (`claude-lock-<pid>.scope`) and frozen with the cgroup v2
   freezer, so the shell it runs in does not notice: the terminal stays Claude's, nothing is typed
   at the prompt, and it carries on in the foreground when thawed. (`SIGSTOP` is only the fallback
   when that is not possible.)
2. Meanwhile it **reconnects** the locked link if that is what dropped (`nmcli`), and, if you set
   **backup profiles** or switched the **smart route** on, goes to another one after `failover_after` seconds
   ([below](#backup-profiles)).
3. When 3 checks in a row pass again, it **thaws** the sessions: Claude retries its request and
   simply continues.
4. If the route stays down longer than `freeze_max` (10 min by default), the sessions are
   **killed**. The ones that were in the middle of a task are remembered, and when the route is
   back they are **reopened** with `claude --resume <id> "<continue prompt>"` in a new terminal
   (or tmux) — the conversation is the same one, and Claude is told to check what was done and
   continue. A session interrupted 3 times within 30 min is not reopened automatically again.

You get a desktop notification (and a Telegram message, if set up) at each step. Prefer the old
behaviour? *When the route drops → Action: Kill, then reopen*, or `claude-lock on-drop kill`.

> Sessions of the **VS Code extension** are reopened in a terminal: nothing outside VS Code can
> open them in its panel again. The conversation is the same, so VS Code shows it too.

## Wi-Fi only, LAN only

Bind Claude's proxy traffic to one card (`sockopt.interface` for Xray, `bind_interface` for
sing-box), and send everything else over the other:

- **Wi-Fi only** — Claude over Wi-Fi, downloads and video over the LAN: `claude-lock wifi on`
- **LAN only** — Claude on the cable, everything else over Wi-Fi: `claude-lock lan on`

If Claude's card is also the default route while the other card is up, its NetworkManager route
metric is raised so the rest of the system leaves over the other one (`reroute_rest = true`);
turning the lock off restores it. The *Claude traffic* row says **verified** only when every live
connection really leaves on the chosen card. If that card drops, Claude stays frozen (it never
falls back to the other one) and the watchdog tries to reconnect it.

## Kill-switch

**Kernel kill-switch** (`claude-lock killswitch on|off`): an nftables table rejects any packet sent
straight to Anthropic's API ranges, even from an app that ignores the proxy. It runs before
Throne's own TUN redirect. What the computer passes on for others (a phone that uses it as Tailscale
exit node, containers) may reach Anthropic only through a tunnel, so it stops when Throne is closed.
The lock's rule in Throne holds the same address ranges next to Claude's names (written the next time you lock or
switch the profile), so a connection that comes with the address alone also takes your profile.
A root unit (`claude-lock-killswitch.service`) loads it at every boot. The watchdog reloads it if it goes
missing or comes from an older version (when sudo is cached; otherwise `claude-lock killswitch on`). Note: it blocks **every**
program that reaches the Anthropic API directly, not only Claude — other projects must use the
proxy too.

## Exit country

The **exit check** (`claude-lock exit`): every 5 min the watchdog fetches `claude.ai/cdn-cgi/trace`
through the same route Claude uses. A new IP is logged; an exit in one of `blocked_countries`
counts as a dropped route (sessions are frozen) until it changes.

## Backup profiles

**Backup profiles** (*When the route drops → Backup profiles → +*, or
`claude-lock failover 22 28`): tried in order when the pinned profile stays down while your link
is fine, after `failover_after` seconds (`claude-lock failover --after 60`).

*Suggest* (or `claude-lock failover auto`) fills the list from Throne's own last test: the fastest
profiles on other servers, same country first, none that tested in a blocked country.

## Smart route

**Smart route** (*When the route drops → Smart route*, `claude-lock route on`, or in the phone app; off at first): after a
drop Claude goes straight to the healthiest profile instead of down a fixed list, and then on to the next best every 30
seconds. While all is well it suggests: when the profile in use dropped twice or more within an hour and another one did
clearly better, that one is named, with one button to switch. It never switches a working route by itself.

What it knows, without touching Throne:

- how each profile did while Claude used it, in the last two weeks, yesterday counting more than last week. Minutes in which
  the computer had no network at all do not count against a profile.
- whether its server answers now: every 5 minutes a short connection to each (24 at most), past the tunnel, over the network card
  Throne uses. That a server answers is a good sign and no proof that the profile works, so the first counts for more.
  Hysteria, TUIC and WireGuard (UDP) cannot be asked this way: they are *not measured*, and never called dead.

With backup profiles set, it chooses among those only; without, among all that Claude used lately or that did well in Throne's own
test. One that came out in a blocked country is never chosen, and another country only when those of this one did worse.
When no server answers at all it is the internet, and Throne is left alone. `claude-lock route` lists the profiles, the best first;
`claude-lock route best` measures and goes there now.

## Daily report

**Daily report** (*When the route drops → Daily report*, or `claude-lock report on --hour 21`): uptime,
drops, latency and exit country once a day, as a notification and in Telegram. `claude-lock report`
shows it now.

## Direct traffic

If any connection reaches Anthropic without the proxy, the status turns
yellow and says so.
