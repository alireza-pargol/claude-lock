# Everyday use

You do not have to do anything: the watchdog checks `api.anthropic.com` **through the proxy**
every 4 s.

## At the top

One color says how it is: **green** is *Locked & live*, **red** is a route that is down or wrong (Claude is held back),
**yellow** is something missing, grey is off. The button below it, *Connect* or *Repair*, shows only when there is something to do.

## Protection

| Switch | Does |
|---|---|
| **Claude lock** | the main switch: pins Claude to your profile, blocks direct access, starts the watchdog |
| **Wi-Fi only** / **LAN only** | Claude over one network card, the rest over the other: [more](route.md#wi-fi-only-lan-only) |
| **Kill-switch** | the system itself refuses every direct connection to Anthropic: [more](route.md#kill-switch) |
| **Connect automatically** | starts Throne when it is not running, while the lock is on |
| **Icon beside the clock** | the state at a glance, also with the window closed |

## What it shows

Refreshed every 3 s and never cached:

| Row | Means |
|---|---|
| **Proxy** | a real HTTPS request through Throne, with latency (and a sparkline) |
| **Claude traffic** | live sockets from Throne to the profile's server, and the card they leave on |
| **Exit** | the IP, country and Cloudflare location Claude really comes out of |
| **Kill-switch** | proved live without root: a direct connection to Anthropic must be refused |
| **Watchdog** | its own heartbeat: *armed* means it really checked a few seconds ago |
| **Wi-Fi / LAN / Throne** | the links, which one is the default route, Throne running |
| **Claude sessions** | every session in detail: [more](sessions.md) |
| **Stability** | uptime per hour for 24 h, median and p95 latency, drops, uptime per profile |
| **Token use** | tokens per day for a week, and per project. Counted from Claude Code's own transcripts on this computer: new input, cache writes and output; what was read from the cache is shown apart because it costs about a tenth |
| **Activity** | everything that happened: drops, freezes, resumes, switches, phone actions |

## Actions

**Actions never lock the window.** Switching a profile or a lock runs as its own background
process; the switch shows your choice at once, the bar at the top shows progress and a **Cancel**
button. Changed your mind? Flip the switch back: the newer action replaces the running one. A
cancelled action always starts Throne again if it had stopped it. Closing the window does not cut
an action short.

## The icon beside the clock

It is a shield in the color of the state (green with a tick, red with a cross,
yellow with a dash). Its menu shows the state, delay and exit, and does the daily work without the window:

- *Connect* or *Repair*, *Freeze Claude*, and *Resume* for interrupted sessions
- approvals that wait for you, with *Approve* and *Deny*; long ones and plans open in the window
- the running Claude sessions and what each one is doing
- *Profile* (current, backups, suggestions), *Claude goes over* (any network, Wi-Fi, LAN) and *Phone*
- *More*: check the exit IP, restart Throne, connect automatically, turn the lock off

With the window closed, results arrive as a desktop notification. Closing the window keeps
the app there; *Quit* or `Ctrl+Q` ends it. The watchdog runs either way. KDE, Xfce, Cinnamon and Ubuntu show
such icons by themselves, plain GNOME needs the
[AppIndicator extension](https://extensions.gnome.org/extension/615/appindicator-support/); without
it, closing the window closes the app. *Protection → Icon beside the clock* turns it off.
