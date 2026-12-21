"""claude-lock command line. With no arguments it opens the desktop app, or the terminal UI over SSH."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__
from .core import Controller, Snapshot, events
from .system import OpError

try:
    from rich.console import Console
    from rich.table import Table
    console = Console(highlight=False)
except ImportError:          # plain output without rich
    console = None


def p(msg: str = "") -> None:
    if console:
        console.print(msg)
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
        ("Wi-Fi lock", (f"[green]● on[/] {s.wifi_lock}" + ("" if s.wifi_bound_ok else " [yellow](profile not bound!)[/]"))
         if s.wifi_lock else "[bright_black]○ off[/]"),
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
    rows.append(("Sessions", f"{len(s.sessions)} Claude process(es)"))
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


def snapshot_json(s: Snapshot) -> dict:
    level, title, detail = s.health
    pr = s.profile
    return {
        "health": {"level": level, "title": title, "detail": detail},
        "lock": s.lock_state, "rule": s.rule, "hosts": s.hosts, "env": s.env,
        "watchdog": {"active": s.watchdog_active, "enabled": s.watchdog_enabled},
        "profile": pr and {"id": pr.id, "name": pr.name, "type": pr.type, "server": pr.server, "bound": pr.bound},
        "wifi_lock": s.wifi_lock, "wifi_bound_ok": s.wifi_bound_ok,
        "throne_running": s.throne_running, "default_iface": s.default_iface,
        "links": [l.__dict__ for l in s.links], "claude_conns": s.claude_conns,
        "sessions": s.sessions, "proxy": s.proxy and s.proxy.__dict__,
    }


def run_action(fn, *args) -> None:
    def progress(msg):
        p(f"[cyan]›[/] {msg}")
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
    sub.add_parser("on", help="turn the lock on")
    sub.add_parser("off", help="turn the lock off and restore the old setup")
    w = sub.add_parser("wifi", help="lock Claude's traffic to the Wi-Fi card")
    w.add_argument("action", nargs="?", default="status", choices=["on", "off", "status"])
    pr = sub.add_parser("profile", help="list profiles or switch Claude to one")
    pr.add_argument("target", nargs="?", help="profile id or part of its name")
    sub.add_parser("sync", help="adopt the profile chosen in Throne's own window")
    sub.add_parser("kill", help="kill all Claude sessions now")
    sub.add_parser("restart-throne", help="restart Throne without tripping the watchdog")
    ev = sub.add_parser("events", help="recent activity")
    ev.add_argument("-n", type=int, default=20)
    sub.add_parser("config", help="show the config file path")
    wa = sub.add_parser("watch", help="watchdog loop (run by the systemd service)")
    wa.add_argument("--dry-run", action="store_true", help="check and report, never kill")
    sub.add_parser("install-service", help=argparse.SUPPRESS)
    sub.add_parser("gui", help="open the desktop app")
    sub.add_parser("tui", help="open the terminal UI")
    a = ap.parse_args(argv)

    if a.cmd is None:
        desktop = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        a.cmd = "gui" if desktop and not os.environ.get("SSH_CONNECTION") else "tui"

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
    elif a.cmd == "on":
        run_action(c.lock_on)
    elif a.cmd == "off":
        run_action(c.lock_off)
    elif a.cmd == "wifi":
        if a.action == "on":
            run_action(c.wifi_on)
        elif a.action == "off":
            run_action(c.wifi_off)
        else:
            show_status(c.snapshot())
    elif a.cmd == "profile":
        if a.target:
            run_action(c.set_profile, pick_profile(c, a.target))
        else:
            cur = c.pinned_id()
            for x in c.throne.profiles():
                mark = "[green]●[/]" if x.id == cur else " "
                p(f" {mark} [bold]{x.id:>3}[/]  {x.name}  [dim]{x.group} · {x.proto} · {x.core} · {x.server}[/]")
    elif a.cmd == "sync":
        run_action(c.sync)
    elif a.cmd == "kill":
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
        c.watch(dry_run=a.dry_run)


if __name__ == "__main__":
    main()
