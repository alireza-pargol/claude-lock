"""claude-lock command line. With no arguments it opens the desktop app, or the terminal UI over SSH."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__, system
from .core import KIND_NAME, Controller, Snapshot, _on_term, events, snapshot_json
from .system import OpError

for _s in ("stdout", "stderr"):          # pythonw has no console; other Windows consoles may not start in UTF-8
    if getattr(sys, _s) is None:
        setattr(sys, _s, open(os.devnull, "w", encoding="utf-8"))
    elif system.WINDOWS:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")

try:
    from rich.console import Console
    from rich.table import Table
    console = Console(highlight=False)
except ImportError:          # plain output without rich
    console = None


def p(msg: str = "", **kw) -> None:
    if console:
        console.print(msg, **kw)
    else:
        import re
        print(re.sub(r"\[/?[a-z ]+\]", "", msg))


LEVEL = {"ok": "green", "warn": "yellow", "bad": "red", "off": "bright_black", "busy": "cyan"}


def _yn(v: bool, yes="yes", no="no") -> str:
    return f"[green]● {yes}[/]" if v else f"[bright_black]○ {no}[/]"


def show_status(s: Snapshot) -> None:
    level, title, detail = s.health
    p(f"\n  [bold {LEVEL[level]}]■ {title}[/]  [dim]{detail}[/]\n")
    prof = s.profile
    rows = [
        ("Profile", f"[bold]{prof.name}[/] [dim]#{prof.id} · {prof.proto} · {prof.core} · {prof.server}[/]" if prof else "—"),
        ("Proxy", (f"[green]● live[/] {s.proxy.ms:.0f} ms" if s.proxy.ok else f"[red]● down[/] {s.proxy.error}")
         if s.proxy else "[dim]not checked[/]"),
        ("Lock", {"on": "[green]● on[/]", "off": "[bright_black]○ off[/]", "partial": "[yellow]◐ partial[/]"}[s.lock_state]
         + f"  [dim]rule {'✓' if s.rule else '✗'}  hosts {'✓' if s.hosts else '✗'}  env {'✓' if s.env else '✗'}"
           f"  watchdog {'✓' if s.watchdog_active else '✗'}[/]"),
        ("Link lock", (f"[green]● {s.link_name} only[/] {s.wifi_lock}"
                       + ("" if s.wifi_bound_ok else " [yellow](profile not bound!)[/]"))
         if s.wifi_lock else "[bright_black]○ off (any route)[/]"),
        ("Kill-switch", "[dim]not checked[/]" if s.killswitch is None else
         "[green]● active[/] [dim]direct packets to Anthropic rejected[/]" if s.killswitch else
         ("[yellow]○ missing[/]" if s.ks_wanted else "[bright_black]○ off[/]")),
        ("Exit", (f"{'[red]● ' if s.exit.get('bad') else '[green]● '}{s.exit.get('country')}[/] {s.exit.get('ip')} "
                  f"[dim]via {s.exit.get('colo')} · {_ago(s.exit.get('at', 0))}[/]") if s.exit and s.exit.get("ip")
         else "[dim]not checked yet[/]"),
        ("Throne", _yn(s.throne_running, "running", "stopped") + (f"  [dim]{s.route_profile}[/]" if s.route_profile else "")),
    ]
    for l in s.links:
        tag = "Wi-Fi" if l.kind == "wifi" else "LAN"
        extra = f" {l.signal}%" if l.signal is not None else ""
        default = " [cyan]default route[/]" if l.iface == s.default_iface else ""
        rows.append((tag, (f"[green]● {l.name}[/]{extra} [dim]{l.iface} {l.ip}[/]" if l.connected
                           else f"[bright_black]○ disconnected[/] [dim]{l.iface}[/]") + default))
    conns = ", ".join(f"{k or 'unbound'} ×{v}" for k, v in s.claude_conns.items()) or "[dim]none open[/]"
    rows.append(("Claude traffic", conns))
    if s.direct:
        rows.append(("Direct", f"[red]● {s.direct} connection(s) to Anthropic bypass the proxy[/]"))
    rows.append(("Sessions", f"{len(s.sessions)} running" + (f", [cyan]{len(s.frozen.get('pids', []))} frozen[/]"
                                                             if s.frozen.get("pids") else "")
                 + (f", [yellow]{len(s.interrupted) + len(s.orphans)} interrupted[/] [dim](claude-lock resume)[/]"
                    if s.interrupted or s.orphans else "")))
    tk = s.tokens or {}
    if tk.get("enabled"):
        rows.append(("Token saver", f"[green]● on[/] {tk['mode']}" + (f" [dim](now {tk['profile']})[/]" if tk["mode"] == "auto"
                                                                       and tk.get("profile") else "")
                     + (f"  [dim]saving ~{tk['saved']}% · {tk['compactions']} compactions[/]" if tk.get("requests") else "")))
    else:
        rows.append(("Token saver", "[bright_black]○ off[/] [dim](claude-lock tokens on)[/]"))
    ln = s.learn or {}
    if ln.get("enabled"):
        t = ln.get("trend")
        rows.append(("Learning", f"[green]● on[/] {ln['mode']}  [dim]{ln['in_use']} rules in use"
                     + (f" · corrections {t['first']} → {t['lately']} per 10 messages" if t else "") + "[/]"))
    else:
        rows.append(("Learning", "[bright_black]○ off[/] [dim](claude-lock learn on)[/]"))
    if console:
        t = Table.grid(padding=(0, 2))
        t.add_column(style="dim", justify="right")
        t.add_column()
        for k, v in rows:
            t.add_row(k, v)
        console.print(t)
        p()
    else:
        for k, v in rows:
            p(f"{k:>15}  {v}")


def _ago(t: float) -> str:
    d = max(0, time.time() - t)
    return "just now" if d < 5 else f"{int(d)}s ago" if d < 60 else f"{int(d // 60)}m ago" if d < 3600 \
        else f"{int(d // 3600)}h ago" if d < 86400 else time.strftime("%b %d", time.localtime(t))


def _tok(n: int) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


def show_sessions(s: Snapshot) -> None:
    if not s.sessions:
        p("[dim]No Claude sessions running[/]")
    for x in s.sessions:
        st = ("[cyan]❄ frozen[/]" if x.frozen else "[yellow]● working[/]" if x.status == "busy"
              else "[green]● idle[/]" if x.status == "idle" else "[dim]● ?[/]")
        p(f"\n {st}  [bold]{x.label}[/]")
        p(f"    [dim]{x.short_cwd} · {x.where} · PID {x.pid} · id {x.id[:8]} · started {_ago(x.started)}[/]")
        if x.model or x.context:
            p(f"    [dim]{x.model} · context {_tok(x.context)} · {_tok(x.tokens_out)} out[/]")
        if x.last_prompt:
            p(f"    [dim]› {x.last_prompt[:110]}[/]")
    rest = s.interrupted + [{"id": o.id, "label": o.label, "cwd": o.cwd, "why": "died while working",
                             "killed": o.updated, "working": True} for o in s.orphans]
    if rest:
        p("\n [bold]Interrupted[/] [dim](claude-lock resume ID | all, claude-lock dismiss ID | all)[/]")
        for d in rest:
            mark = "[yellow]mid-task[/]" if d.get("working") else "[dim]idle[/]"
            p(f"  {d['id'][:8]}  {mark}  [bold]{d.get('label', '')}[/]  "
              f"[dim]{d.get('cwd', '').replace(os.path.expanduser('~'), '~', 1)} · {d.get('why', '')} · {_ago(d.get('killed', 0))}[/]")
    p()


def show_history(c: Controller, hours: int) -> None:
    h = c.history(hours)
    if not h:
        p("[dim]No history yet: the watchdog writes one line per minute.[/]")
        return
    blocks = " ▁▂▃▄▅▆▇█"
    line, lat = "", ""
    for b in c.hourly(h, hours):
        if b["up"] is None:
            line += "[dim]·[/]"
        else:
            col = "green" if b["up"] >= 0.99 else "yellow" if b["up"] >= 0.9 else "red"
            line += f"[{col}]{blocks[max(1, round(b['up'] * 8))]}[/]"
    ok = sum(d["ok"] for d in h)
    fail = sum(d["fail"] for d in h)
    p(f"\n Uptime, last {hours} h (one bar per hour, oldest left)\n {line}   [bold]{100 * ok / max(1, ok + fail):.2f}%[/]")
    ms = [d["ms"] for d in h if d.get("ms")]
    if ms:
        ms.sort()
        p(f" Latency  median {ms[len(ms) // 2]} ms · p95 {ms[int(len(ms) * .95)]} ms")
    p("\n [bold]Per profile[/]")
    for x in c.per_profile(h):
        p(f"  {x['id']!s:>4}  {x['name'][:30]:<30} {100 * x['up']:6.2f}%  "
          f"{(str(round(x['ms'])) + ' ms') if x['ms'] else '—':>8}  [dim]{x['checks']} checks[/]")
    p()


def latest_release() -> str | None:
    import urllib.request
    try:
        with urllib.request.urlopen(urllib.request.Request(
                "https://api.github.com/repos/alireza-pargol/claude-lock/releases/latest",
                headers={"Accept": "application/vnd.github+json"}), timeout=10) as r:
            return json.loads(r.read()).get("tag_name", "").lstrip("v") or None
    except Exception:
        return None


def do_update(check: bool) -> int:
    """The app runs from its git folder (editable install): pull, then reinstall."""
    import subprocess
    from pathlib import Path
    src = Path(__file__).resolve().parents[1]
    new = latest_release()
    p(f"This computer: [bold]{__version__}[/] · latest release: [bold]{new or 'unknown'}[/]")
    if check:
        return 0
    if not (src / ".git").exists():
        p(f"[red]✗ {src} is not a git checkout: download the release and run {'install.cmd' if system.WINDOWS else './install.sh'}[/]")
        return 1
    if subprocess.run(["git", "-C", str(src), "status", "--porcelain", "--untracked-files=no"],
                      capture_output=True, text=True).stdout.strip():
        p("[yellow]Local changes in the code folder: commit or stash them first.[/]")
        return 1
    r = subprocess.run(["git", "-C", str(src), "pull", "--ff-only"], text=True)
    if r.returncode != 0:
        return r.returncode
    if system.WINDOWS:
        return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               str(src / "install.ps1")]).returncode
    return subprocess.run([str(src / "install.sh")]).returncode


def fail(msg: str) -> None:
    p(f"[red]✗ {msg}[/]")
    sys.exit(1)


def run_action(fn, *args) -> None:
    def progress(msg):
        p(f"[cyan]›[/] {msg}")
    if system.WINDOWS:                     # so Cancel (or a newer action) can stop this one cleanly
        system.arm_cancel(_on_term)
    try:
        p(f"[green]✓[/] {fn(*args, progress=progress)}")
    except OpError as e:
        p(f"[red]✗ {e}[/]")
        sys.exit(1)


def pick_profile(c: Controller, q: str) -> int:
    profs = c.throne.profiles()
    if q.isdigit() and any(x.id == int(q) for x in profs):
        return int(q)
    hits = [x for x in profs if q.lower() in x.name.lower()]
    if len(hits) == 1:
        return hits[0].id
    p(f"[red]{'No' if not hits else 'More than one'} profile matches '{q}'[/]")
    for x in hits:
        p(f"  {x.id:>3}  {x.name}")
    sys.exit(1)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="claude-lock", description="Pin Claude to one Throne proxy profile.")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")
    st = sub.add_parser("status", help="show what is active and whether it is live")
    st.add_argument("--json", action="store_true")
    st.add_argument("-w", "--watch", action="store_true", help="refresh every 3 s")
    sub.add_parser("on", aliases=["connect"], help="connect: start Throne if needed and turn the lock on")
    au = sub.add_parser("auto", help="connect by itself: when the app opens, and when Throne is not running")
    au.add_argument("action", nargs="?", default="status", choices=["on", "off", "status"])
    rp = sub.add_parser("report", help="the last 24 hours in one line; on/off sends it every day")
    rp.add_argument("action", nargs="?", default="show", choices=["show", "on", "off", "send"])
    rp.add_argument("--hour", type=int, choices=range(24), metavar="0-23", help="when to send it, local time")
    sub.add_parser("off", help="turn the lock off and restore the old setup")
    w = sub.add_parser("wifi", help="lock Claude's traffic to the Wi-Fi card (the rest moves to the LAN)")
    w.add_argument("action", nargs="?", default="status", choices=["on", "off", "status"])
    w = sub.add_parser("lan", help="lock Claude's traffic to the LAN card (the rest moves to Wi-Fi)")
    w.add_argument("action", nargs="?", default="status", choices=["on", "off", "status"])
    se = sub.add_parser("sessions", help="Claude sessions in detail, and the interrupted ones")
    se.add_argument("--json", action="store_true")
    rs = sub.add_parser("resume", help="reopen an interrupted session (or all) and let Claude continue")
    rs.add_argument("id", nargs="?", default="all", help="session id (prefix) or 'all'")
    rs.add_argument("--no-prompt", action="store_true", help="just reopen it, do not ask Claude to continue")
    di = sub.add_parser("dismiss", help="take an interrupted session (or all) off the list; the conversation stays")
    di.add_argument("id", help="session id (prefix) or 'all'")
    sub.add_parser("freeze", help="pause every Claude session now")
    sub.add_parser("thaw", help="let frozen Claude sessions carry on")
    ks = sub.add_parser("killswitch", help="firewall rule that rejects direct packets to Anthropic")
    ks.add_argument("action", nargs="?", default="status", choices=["on", "off", "status"])
    sub.add_parser("exit", help="check now which IP and country Claude comes out of")
    hi = sub.add_parser("history", help="uptime and latency per hour and per profile")
    hi.add_argument("-H", "--hours", type=int, default=24)
    us = sub.add_parser("usage", help="tokens per day and per project, from Claude Code's own transcripts")
    us.add_argument("-d", "--days", type=int, default=7, help="1 to 31")
    us.add_argument("--json", action="store_true")
    fo = sub.add_parser("failover", help="backup profiles to try when the pinned one stays down")
    fo.add_argument("profiles", nargs="*", help="profile ids or names, in order; 'auto' picks the fastest, 'off' clears the list")
    fo.add_argument("--after", type=int, help="seconds down before switching")
    rt = sub.add_parser("route", help="the smart route: how the profiles did, and which is best")
    rt.add_argument("action", nargs="?", default="list", choices=["list", "on", "off", "measure", "best"],
                    help="on: measure all the time, and after a drop go to the healthiest · measure: now · best: switch to it now")
    rt.add_argument("--json", action="store_true")
    tg = sub.add_parser("telegram", help="your own Telegram bot: alerts, and /cl commands",
                        description="setup: --token from @BotFather, --chat your chat id (or 'detect' after sending "
                                    "/start to the bot). Several chats: --chat 111,222")
    tg.add_argument("action", nargs="?", default="status",
                    choices=["status", "setup", "detect", "test", "on", "off", "listen", "no-listen", "forget"])
    tg.add_argument("--token")
    tg.add_argument("--chat", help="chat id(s), comma separated")
    tg.add_argument("--forward", help="shell command for every non-/cl message (env TG_TEXT, TG_CHAT, TG_UPDATE)")
    tg.add_argument("--proxy", help="proxy for Telegram itself, e.g. http://127.0.0.1:2080 ('' = none)")
    tg.add_argument("--listen", action=argparse.BooleanOptionalAction, default=None,
                    help="answer /cl commands (only one program can read a bot's messages)")
    sub.add_parser("bot", help=argparse.SUPPRESS)
    tk = sub.add_parser("tokens", help="the token saver mod for Claude Code: on, off, mode, status",
                        description="modes: auto (from your 5-hour and weekly usage), quality, balanced, saver, off")
    tk.add_argument("action", nargs="?", default="status", choices=["status", "on", "off", "remove", "mode"])
    tk.add_argument("mode", nargs="?", choices=["auto", "quality", "balanced", "saver", "off"])
    tk.add_argument("--json", action="store_true")
    ln = sub.add_parser("learn", help="the learning mod for Claude Code: what it learned, on, off, mode, reset",
                        description="modes: on (learns and uses what it learned), frozen (uses, learns nothing new), off")
    ln.add_argument("action", nargs="?", default="status",
                    choices=["status", "on", "off", "remove", "mode", "reset", "forget"])
    ln.add_argument("arg", nargs="?", help="mode: on, frozen or off · forget: the rule's number in the list")
    ln.add_argument("--yes", action="store_true", help="reset without asking")
    ln.add_argument("--json", action="store_true")
    ph = sub.add_parser("phone", help="the phone app: pair a phone (QR code), list or remove devices")
    ph.add_argument("action", nargs="?", default="status", choices=["status", "pair", "on", "off", "unpair", "control"])
    ph.add_argument("arg", nargs="?", help="pair: device name · unpair: device id · control on|off: let paired phones "
                                           "read, answer, write to and start Claude sessions")
    ts = sub.add_parser("tailscale", help="reach this computer from anywhere, and let the phone use its route")
    ts.add_argument("action", nargs="?", default="status", choices=["status", "on", "off"],
                    help="on: install, sign in, offer the route · off: the phone no longer goes out through here")
    ts.add_argument("--json", action="store_true")
    pj = sub.add_parser("projects", help="the projects the phone can give tasks to, and the folders they are looked for in")
    pj.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove"])
    pj.add_argument("folder", nargs="?", help="add/remove: a folder whose projects the phone shows")
    pj.add_argument("--json", action="store_true")
    tk = sub.add_parser("task", help="tasks for Claude: they wait in line and run by themselves")
    tk.add_argument("action", nargs="?", default="list", choices=["list", "new", "stop", "next", "again", "remove", "pause", "go", "stop-all",
                                                                         "review", "accept", "back", "reject", "reopen"],
                    help="new FOLDER TEXT · stop, next, again, remove ID · pause: nothing new starts · go: carry on · review ID: what it did · "
                         "accept ID: merge it · back ID TEXT: the same Claude goes on · reject ID · reopen ID: take the judgement back")
    tk.add_argument("what", nargs="?", help="new: the project's folder · otherwise the task's id")
    tk.add_argument("text", nargs="*", help="new: what Claude should do · back: what should be different")
    tk.add_argument("--own", action="store_true", help="in a copy of the project, on a branch of its own")
    tk.add_argument("--plan", action="store_true", help="Claude plans first and asks for your OK")
    tk.add_argument("--first", action="store_true", help="before the others in line")
    tk.add_argument("--json", action="store_true")
    pm = sub.add_parser("prompt", help="your ready-made prompts for tasks and messages, the same on every phone")
    pm.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove", "first"],
                    help="add NAME TEXT · remove NAME · first NAME: to the top of the list")
    pm.add_argument("name", nargs="?")
    pm.add_argument("text", nargs="*", help="add: what Claude is told (- reads it from a pipe)")
    pm.add_argument("--json", action="store_true")
    sub.add_parser("serve", help=argparse.SUPPRESS)
    op = sub.add_parser("op", help=argparse.SUPPRESS)          # a background action started by a UI
    op.add_argument("oid")
    op.add_argument("spec")
    up = sub.add_parser("update", help="update this computer from GitHub (git pull + install)")
    up.add_argument("--check", action="store_true", help="only say whether a newer release exists")          # the API, run by claude-lock-api.service            # the listener, run by claude-lock-bot.service
    tgc = sub.add_parser("tg", help=argparse.SUPPRESS)          # bot bridge: plain-text answer
    tgc.add_argument("words", nargs="*")
    dr = sub.add_parser("on-drop", help="what the watchdog does when the route drops")
    dr.add_argument("mode", nargs="?", choices=["freeze", "kill"])
    dr.add_argument("--max", type=int, help="seconds frozen before killing (freeze mode)")
    pr = sub.add_parser("profile", help="list profiles or switch Claude to one")
    pr.add_argument("target", nargs="?", help="profile id or part of its name")
    sub.add_parser("sync", help="adopt the profile chosen in Throne's own window")
    kl = sub.add_parser("kill", help="kill all Claude sessions now (or one PID); they stay resumable")
    kl.add_argument("pid", nargs="?", type=int)
    sub.add_parser("restart-throne", help="restart Throne without tripping the watchdog")
    ev = sub.add_parser("events", help="recent activity")
    ev.add_argument("-n", type=int, default=20)
    sub.add_parser("config", help="show the config file path")
    wa = sub.add_parser("watch", help="watchdog loop (run by the background service)")
    wa.add_argument("--dry-run", action="store_true", help="check and report, never kill")
    sub.add_parser("install-service", help=argparse.SUPPRESS)
    ho = sub.add_parser("hosted", help=argparse.SUPPRESS)      # Windows: a resumed session in its own window
    ho.add_argument("spec")
    sub.add_parser("gui", help="open the desktop app")
    sub.add_parser("tui", help="open the terminal UI")
    a = ap.parse_args(argv)

    if a.cmd is None:
        desktop = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        a.cmd = "gui" if (desktop or system.WINDOWS) and not os.environ.get("SSH_CONNECTION") else "tui"

    if system.WINDOWS:
        if a.cmd in ("watch", "bot", "serve"):
            from .winsvc import follow_supervisor
            follow_supervisor()
        if a.cmd == "hosted":
            from .wincon import host
            return host(a.spec)
    if a.cmd == "gui" and system.WINDOWS:
        if sys.stdin and sys.stdin.isatty():            # from a terminal: give the prompt back
            from .winproc import popen_detached
            popen_detached([system.python(window=True), "-I", "-m", "claudelock.gui_win"])
            return None
        from .gui_win import main as gui_main
        return gui_main()
    if a.cmd == "gui":
        from .gui import main as gui_main
        return gui_main()
    if a.cmd == "tui":
        from .tui import main as tui_main
        return tui_main()

    c = Controller()
    if a.cmd == "status":
        if a.json:
            print(json.dumps(snapshot_json(c.snapshot()), indent=2, ensure_ascii=False, default=str))
        elif a.watch:
            try:
                while True:
                    s = c.snapshot()
                    if console:
                        console.clear()
                    show_status(s)
                    time.sleep(3)
            except KeyboardInterrupt:
                pass
        else:
            show_status(c.snapshot())
    elif a.cmd in ("on", "connect"):
        run_action(c.lock_on)
    elif a.cmd == "auto":
        if a.action != "status":
            c.set_option(auto_connect=a.action == "on")
        p(f"Connect automatically: [bold]{'on' if c.cfg.auto_connect else 'off'}[/]")
    elif a.cmd == "report":
        if a.action in ("on", "off") or a.hour is not None:
            c.set_option(daily_report=c.cfg.daily_report if a.action in ("show", "send") else a.action == "on",
                         daily_report_hour=c.cfg.daily_report_hour if a.hour is None else a.hour)
        p(c.send_report() if a.action == "send" else c.report_text())
        p(f"[dim]Daily report: {f'every day at {c.cfg.daily_report_hour}:00' if c.cfg.daily_report else 'off'}[/]")
    elif a.cmd == "usage":
        from rich.markup import escape

        from . import usage
        u = usage.report(a.days)
        if a.json:
            print(json.dumps(u, indent=2, ensure_ascii=False))
        else:
            p(usage.summary(u))
            hi = max(u["daily"], default=0) or 1
            for d, v in zip(u["days"], u["daily"]):
                p(f"  {usage.day_name(d):<11}[blue]{'█' * round(30 * v / hi):<30}[/] {usage.short(v):>7}")
            for x in u["projects"]:
                p(f"  {usage.short(x['used']):>7}  {escape(x['name'])}  [dim]{escape(x['path'])}[/]")
    elif a.cmd == "off":
        run_action(c.lock_off)
    elif a.cmd in ("wifi", "lan"):
        kind = "wifi" if a.cmd == "wifi" else "ethernet"
        if a.action == "on":
            run_action(c.link_on, kind)
        elif a.action == "off":
            ll = c.link_lock()
            if ll and ll.get("kind") != kind:
                p(f"[yellow]Claude is locked to {KIND_NAME[ll['kind']]}, not {KIND_NAME[kind]}; nothing changed[/]")
            else:
                run_action(c.link_off)
        else:
            show_status(c.snapshot())
    elif a.cmd == "sessions":
        s = c.snapshot(check_proxy=False)
        if a.json:
            print(json.dumps({"sessions": [x.to_dict() for x in s.sessions], "interrupted": s.interrupted,
                              "orphans": [o.to_dict() for o in s.orphans], "frozen": s.frozen},
                             indent=2, ensure_ascii=False))
        else:
            show_sessions(s)
    elif a.cmd == "resume":
        if a.id == "all":
            run_action(c.resume_all)
        else:
            run_action(c.resume_session, a.id, None if a.no_prompt else "default")
    elif a.cmd == "dismiss":
        run_action(c.dismiss_all) if a.id == "all" else run_action(c.dismiss_session, a.id)
    elif a.cmd == "freeze":
        run_action(c.freeze_sessions)
    elif a.cmd == "thaw":
        run_action(c.thaw_sessions)
    elif a.cmd == "killswitch":
        if a.action == "on":
            run_action(c.killswitch_on)
        elif a.action == "off":
            run_action(c.killswitch_off)
        else:
            from .system import killswitch_active
            v = killswitch_active(c.cfg.block_ranges)
            p({True: "[green]● active[/]: direct packets to Anthropic are rejected",
               False: "[bright_black]○ not active[/]", None: "[yellow]? cannot tell (no network)[/]"}[v])
    elif a.cmd == "exit":
        d = c.check_exit()
        if d.get("ok"):
            p(f"{'[red]●' if d['bad'] else '[green]●'} {d['country']}[/] {d['ip']} [dim]via Cloudflare {d['colo']}[/]"
              + (" [red]blocked region![/]" if d["bad"] else ""))
        else:
            p(f"[red]✗ {d['error']}[/]")
            sys.exit(1)
    elif a.cmd == "history":
        show_history(c, a.hours)
    elif a.cmd == "failover":
        if a.profiles == ["auto"]:
            run_action(c.backups_auto)
        elif a.profiles:
            c.cfg.failover_profiles = [] if a.profiles == ["off"] else [pick_profile(c, x) for x in a.profiles]
        if a.after:
            c.cfg.failover_after = a.after
        if a.profiles and a.profiles != ["auto"] or a.after:
            c.set_option(failover_profiles=c.cfg.failover_profiles, failover_after=c.cfg.failover_after)
        names = {x.id: x.name for x in c.throne.profiles()}
        lst = c.cfg.failover_profiles
        p(("Failover after %ds: " % c.cfg.failover_after + " → ".join(f"{i} ({names.get(i, '?')})" for i in lst))
          if lst else "[dim]No failover profiles (claude-lock failover ID [ID…])[/]")
    elif a.cmd == "route":
        from . import routes
        if a.action in ("on", "off"):
            run_action(lambda progress: c.set_option(smart_route=a.action == "on"))
        if a.action in ("on", "measure"):
            run_action(c.route_measure)
        elif a.action == "best":
            run_action(c.route_best)
        d = c.routes_status()
        if a.json:
            return print(json.dumps(d, indent=2, ensure_ascii=False))
        p(f"\n {routes.TITLE}  {'on' if d['on'] else 'off: claude-lock route on'}" + ("" if d["at"] else " · never measured"))
        for x in d["profiles"]:
            p(f"  {'●' if x['current'] else ' '} {x['id']:>4}  {x['name'][:34]}", markup=False)
            p(f"          {routes.says(x)}", markup=False)
        if s := d["suggest"]:
            p(f"\n  {s['drops']} drops within an hour. Better: {s['name']} ({s['text']}): claude-lock route best", markup=False)
        p()
    elif a.cmd == "on-drop":
        if a.mode:
            c.cfg.on_drop = a.mode
        if a.max:
            c.cfg.freeze_max = a.max
        if a.mode or a.max:
            c.set_option(on_drop=c.cfg.on_drop, freeze_max=c.cfg.freeze_max)
        p(f"On drop: [bold]{c.cfg.on_drop}[/]" + (f" (kill after {c.cfg.freeze_max}s frozen)" if c.cfg.on_drop == "freeze" else "")
          + f" · auto-resume {'on' if c.cfg.auto_resume else 'off'}")
    elif a.cmd == "telegram":
        if a.action == "detect":
            tok = a.token
            try:
                found = c.telegram_detect(tok)
            except OpError as e:
                p(f"[red]✗ {e}[/]")
                sys.exit(1)
            if not found:
                p("[yellow]Nobody has written to the bot yet. Send it /start from Telegram, then run this again.[/]")
            for f in found:
                p(f"  [bold]{f['id']}[/]  {f['name']} [dim]{f['type']}[/]")
            if found:
                p(f"[dim]then: claude-lock telegram setup --chat {found[0]['id']}[/]")
        elif a.action == "setup":
            run_action(lambda progress: c.telegram_setup(
                a.token, a.chat.split(",") if a.chat is not None else None,
                True if a.token or a.chat else None, a.listen, a.forward, a.proxy, progress=progress))
        elif a.action in ("on", "off"):
            run_action(lambda progress: c.telegram_setup(alerts=a.action == "on", progress=progress))
        elif a.action in ("listen", "no-listen"):
            run_action(lambda progress: c.telegram_setup(listen=a.action == "listen", progress=progress))
        elif a.action == "test":
            run_action(c.telegram_test)
        elif a.action == "forget":
            run_action(c.telegram_forget)
        d = c.telegram_status(check=a.action == "status")
        p(f"\n Bot       {'@' + d['bot'] if d['bot'] else '[dim]—[/]'}  [dim]token {d['token'] or 'not set'}[/]")
        p(f" Chats     {', '.join(d['chats']) or '[dim]none[/]'}")
        p(f" Alerts    {'[green]on[/]' if d['alerts'] else '[dim]off[/]'}")
        p(f" Commands  " + ("[green]listening[/]" if d['listening'] else "[yellow]on, but not running[/]"
                            if d['listen'] else "[dim]off (another program may read the bot; it can call "
                                                 "'claude-lock tg WORDS')[/]"))
        if d["forward"]:
            p(f" Forward   {d['forward']}")
        if d["error"]:
            p(f" [red]✗ {d['error']}[/]")
        p()
    elif a.cmd == "tokens":
        from . import tokens
        if a.action == "on":
            run_action(c.tokens_on, a.mode)
        elif a.action in ("off", "remove"):
            run_action(c.tokens_off, a.action == "remove")
        elif a.action == "mode":
            if not a.mode:
                for m in tokens.MODES:
                    p(f"  [bold]{m:9}[/] [dim]{tokens.MODE_HELP[m]}[/]")
                return
            run_action(lambda progress: c.tokens_mode(a.mode, progress))
        st = c.tokens_status()
        if a.json:
            print(json.dumps(st, indent=2))
        elif a.action == "status":
            p(tokens.summary(st))
    elif a.cmd == "learn":
        from . import learn
        if a.action == "on":
            if a.arg and a.arg not in learn.MODES:
                fail(f"Unknown mode {a.arg}: one of {', '.join(learn.MODES)}")
            run_action(c.learn_on, a.arg)
        elif a.action in ("off", "remove"):
            run_action(c.learn_off, a.action == "remove")
        elif a.action == "mode":
            if not a.arg:
                for m in learn.MODES:
                    p(f"  [bold]{m:7}[/] [dim]{learn.MODE_HELP[m]}[/]")
                return
            run_action(lambda progress: c.learn_mode(a.arg, progress))
        elif a.action == "reset":
            if not a.yes:
                if not sys.stdin.isatty():
                    fail("This forgets everything Claude learned and cannot be undone: add --yes")
                try:
                    yes = input("Forget everything Claude learned? This cannot be undone. [y/N] ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    yes = ""
                if yes not in ("y", "yes"):
                    p("Nothing was forgotten")
                    return
            run_action(lambda progress: c.learn_reset(progress))
        elif a.action == "forget":
            if not (a.arg or "").isdigit():
                fail("Which rule? claude-lock learn lists them: claude-lock learn forget <n>")
            run_action(lambda progress: c.learn_forget(int(a.arg), progress))
        st = c.learn_status()
        if a.json:
            print(json.dumps(st, indent=2, ensure_ascii=False))
        elif a.action == "status":
            p(learn.summary(st))
    elif a.cmd == "phone":
        if a.action == "pair":
            d = c.phone_pair(a.arg or "Phone")
            from .api import qr_text
            p("\n Scan this with the Claude Lock app on the phone (it is shown only once):\n")
            print(qr_text(d["uri"]))
            p(f"\n [dim]addresses {', '.join(d['hosts'])} · port {d['port']} · device {d['device']['id']}[/]")
            p(" [dim]Outside home the phone needs a way back here: claude-lock tailscale on[/]\n")
            return
        if a.action == "control" and a.arg:
            if a.arg not in ("on", "off"):
                fail("claude-lock phone control on|off")
            run_action(c.phone_control, a.arg == "on")
        elif a.action in ("on", "off"):
            run_action(lambda progress: c.phone_enable(a.action == "on", progress))
        elif a.action == "unpair":
            run_action(c.phone_unpair, a.arg or "")
        d = c.phone_status()
        p(f"\n Phone access  {'[green]● on[/]' if d['running'] else '[yellow]○ on, not running[/]' if d['enabled'] else '[dim]○ off[/]'}"
          f"  [dim]port {d['port']} · {', '.join(d['addresses'])}[/]")
        ctl = d["control"]
        p(" Control sessions  " + ("[green]● on[/]" if ctl["ready"] else "[yellow]○ on, but its hooks are missing: claude-lock "
                                   "phone control on[/]" if ctl["on"] else "[dim]○ off · claude-lock phone control on[/]"))
        for x in d["devices"]:
            p(f"  {x['id']}  [bold]{x['name']}[/]  [dim]paired {_ago(x['created'])} · "
              f"last seen {_ago(x['last_seen']) if x['last_seen'] else 'never'} {x.get('last_ip') or ''}[/]")
        if not d["devices"]:
            p("  [dim]no phone paired: claude-lock phone pair \"My phone\"[/]")
        p()
    elif a.cmd == "projects":
        from . import projects
        if a.action != "list":
            if not a.folder:
                fail(f"claude-lock projects {a.action} FOLDER")
            run_action(c.projects_add if a.action == "add" else c.projects_remove, a.folder)
        found = projects.found(c.cfg, True)
        if a.json:
            return print(json.dumps(found, indent=2, ensure_ascii=False))
        p(f"\n Projects  [dim]{len(found)} found below the folders you trust in Claude Code" + ("" if not c.cfg.project_dirs else " and") + "[/]")
        for d in c.cfg.project_dirs:
            p(f"  + {d}", markup=False)
        p()
        for x in found:
            p(f"  {'✓' if x['trusted'] else '·'} {x['path']}" + (f"  ({x['branch']})" if x["branch"] else ""), markup=False)
        p("\n [dim]· needs Claude to be started there once, so that you can trust the folder[/]\n" if any(not x["trusted"] for x in found) else "")
    elif a.cmd == "prompt":
        from . import prompts
        if a.action != "list":
            if not a.name or (a.action == "add" and not a.text):
                fail('claude-lock prompt add NAME "what Claude is told"' if a.action == "add" else f"claude-lock prompt {a.action} NAME")
            hit = next((x["id"] for x in prompts.all_() if a.name.casefold() in (x["name"].casefold(), x["id"])), "")
            if a.action == "add":
                words = sys.stdin.read() if a.text == ["-"] else " ".join(a.text)
                run_action(lambda progress: prompts.save(a.name, words)["message"])
            elif not hit:
                fail(f"No prompt “{a.name}”")
            else:
                run_action(lambda progress: (prompts.remove if a.action == "remove" else prompts.first)(hit))
        l = prompts.all_()
        if a.json:
            return print(json.dumps(l, indent=2, ensure_ascii=False))
        p(f"\n Prompts  [dim]{len(l)} of your own[/]")
        for x in l:
            p(f"  {x['name']}: {' '.join(x['text'].split())[:100]}", markup=False)
        p()
    elif a.cmd == "task":
        from . import remote, review, tasks
        what = {"accept": c.task_accept, "reject": c.task_reject, "reopen": c.task_reopen, "stop": tasks.cancel, "next": tasks.first, "remove": tasks.clear, "again": lambda i: tasks.again(i, c.cfg)["message"]}
        if a.action == "new":
            if not a.what or not a.text:
                fail('claude-lock task new FOLDER "what Claude should do"')
            remote.need(c.cfg)
            run_action(lambda progress: tasks.add(os.path.abspath(os.path.expanduser(a.what)), " ".join(a.text), c.cfg, a.own, a.plan, a.first)["message"])
        elif a.action == "review":
            if not a.what:
                fail("claude-lock task review ID")
            try:
                d = c.task_review(a.what)
            except (OpError, ValueError) as e:
                fail(str(e))
            if a.json:
                return print(json.dumps(d, indent=2, ensure_ascii=False))
            p(f"\n {tasks.VERDICTS.get(d['review'], 'nothing to review')}")
            for ln in review.lines(d):
                p(f"  {ln}", markup=False)
            for x in (d["files"] or {"list": []})["list"]:
                p(f"    {x['path']}" + ("" if x["binary"] else f"  +{x['add']} −{x['del']}"), markup=False)
            return p()
        elif a.action == "back":
            if not a.what or not a.text:
                fail('claude-lock task back ID "what should be different"')
            run_action(lambda progress: c.task_back(a.what, " ".join(a.text)))
        elif a.action in what:
            if not a.what:
                fail(f"claude-lock task {a.action} ID")
            run_action(lambda progress: what[a.action](a.what))
        elif a.action != "list":
            run_action(c.tasks_stop if a.action == "stop-all" else lambda progress: c.tasks_pause(a.action == "pause"))
        d = c.tasks_status()
        if a.json:
            return print(json.dumps(d, indent=2, ensure_ascii=False))
        p(f"\n Tasks  {tasks.summary(d)}")
        for t in d["tasks"]:
            p(f"  {t['id']}  {tasks.badge(t)[0]:<9}  {t['name']}: {t['title']}", markup=False)
            if note := t["why"] or t["note"] or t["branch"]:
                p(f"      {note.splitlines()[0][:150]}", markup=False)
        if d["on"] and not c.phone_status()["running"]:
            p("  [yellow]Phone access is off, and it is what works the line off: claude-lock phone on[/]")
        p()
    elif a.cmd == "tailscale":
        if a.action != "status":
            run_action(c.tailscale_on if a.action == "on" else c.tailscale_off)
        d = c.tailscale_status()
        if a.json:
            return print(json.dumps(d, indent=2, ensure_ascii=False))
        p(f"\n Tailscale  {'[green]●[/]' if d['ready'] else '[yellow]○[/]'} {d['busy'] or d['summary']}")
        for s in d["steps"]:
            p(f"  {'[green]✓[/]' if s['done'] else '[yellow]·[/]'} {s['title']}" + (f"\n      [dim]{s['text']}[/]" if s["text"] else ""))
            if s["url"]:
                p(f"      {s['url']}", soft_wrap=True)
        p("\n [dim]" + ("claude-lock tailscale on does what it can and opens the page for the rest" if not d["ready"] else
                        "claude-lock tailscale off stops the phone from going out through here" if d["offered"] else "") + "[/]\n")
    elif a.cmd == "update":
        sys.exit(do_update(a.check))
    elif a.cmd == "op":
        c.run_op(a.oid, json.loads(a.spec))
    elif a.cmd == "serve":
        from .api import serve
        serve(c)
    elif a.cmd == "bot":
        from .telegram import listen
        listen(c.cfg, c.answer)
    elif a.cmd == "tg":
        print(c.answer(a.words))
    elif a.cmd == "profile":
        if a.target:
            run_action(c.set_profile, pick_profile(c, a.target))
        else:
            cur = c.pinned_id()
            for x in c.throne.profiles():
                mark = "[green]●[/]" if x.id == cur else " "
                p(f" {mark} [bold]{x.id:>3}[/]  {x.name}  [dim]{x.group} · {x.proto} · {x.core} · {x.server}{' · ' + x.tested if x.tested else ''}[/]")
    elif a.cmd == "sync":
        run_action(c.sync)
    elif a.cmd == "kill":
        if a.pid:
            run_action(c.kill_session, a.pid)
        else:
            p(c.kill_sessions())
    elif a.cmd == "restart-throne":
        run_action(c.restart_throne)
    elif a.cmd == "events":
        for e in events(a.n):
            p(f"[dim]{time.strftime('%m-%d %H:%M:%S', time.localtime(e['t']))}[/]  [bold]{e['kind']:<8}[/] {e['msg']}")
    elif a.cmd == "config":
        from .config import CONFIG_FILE
        print(CONFIG_FILE)
    elif a.cmd == "install-service":
        print("changed" if c.install_service() else "unchanged")
    elif a.cmd == "watch":
        if system.WINDOWS:
            system.arm_cancel(_on_term)
        c.watch(dry_run=a.dry_run)


if __name__ == "__main__":
    main()
