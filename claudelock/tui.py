"""Claude Lock terminal UI (Textual). Works over SSH and on servers without a desktop."""
from __future__ import annotations

import os
import subprocess
import time

from rich.cells import cell_len
from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Label, OptionList, Sparkline, Static, Switch
from textual.widgets.option_list import Option

from . import __version__
from .core import Controller, Snapshot, events
from .system import OpError

POLL = 3
COLORS = {"ok": "#2ec27e", "bad": "#e01b24", "warn": "#e5a50a", "off": "#77767b", "busy": "#3584e4"}
ICONS = {"ok": "●", "bad": "●", "warn": "◐", "off": "○", "busy": "◌"}
EV_ICON = {"down": ("✖", "bad"), "kill": ("☠", "bad"), "up": ("✔", "ok"), "lock": ("🔒", "ok"),
           "unlock": ("🔓", "off"), "wifi": ("📶", "busy"), "profile": ("⇄", "busy"),
           "sync": ("⟳", "busy"), "throne": ("↻", "busy")}


def ago(t: float) -> str:
    d = max(0, time.time() - t)
    if d < 5:
        return "just now"
    if d < 60:
        return f"{int(d)}s ago"
    if d < 3600:
        return f"{int(d // 60)}m ago"
    if d < 86400:
        return f"{int(d // 3600)}h ago"
    return time.strftime("%b %d", time.localtime(t))


def line(level: str | None, label: str, value: str) -> tuple:
    dot = Text(ICONS[level], style=f"bold {COLORS[level]}") if level else Text("")
    return dot, Text(label, style="dim"), Text(value, style="" if level else "dim")


def grid(rows: list[tuple]) -> Table:
    t = Table.grid(padding=(0, 1), expand=True)
    t.add_column(width=1)
    t.add_column(no_wrap=True)
    t.add_column(ratio=1, overflow="fold")
    for r in rows:
        t.add_row(*r)
    return t


class Confirm(ModalScreen[bool]):
    def __init__(self, title: str, body: str, ok: str = "OK", danger: bool = False):
        super().__init__()
        self.t, self.b, self.ok, self.danger = title, body, ok, danger

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(self.t, id="dlg-title")
            yield Label(self.b, id="dlg-body")
            with Horizontal(id="dlg-buttons"):
                yield Button("Cancel", id="no")
                yield Button(self.ok, id="yes", variant="error" if self.danger else "primary")

    def on_mount(self) -> None:
        self.query_one("#yes", Button).focus()

    @on(Button.Pressed)
    def pressed(self, e: Button.Pressed) -> None:
        self.dismiss(e.button.id == "yes")

    def key_escape(self) -> None:
        self.dismiss(False)


class ProfilePicker(ModalScreen[int | None]):
    def __init__(self, ctl: Controller, current: int):
        super().__init__()
        self.ctl, self.current = ctl, current
        self.profiles = ctl.throne.profiles()

    def compose(self) -> ComposeResult:
        with Vertical(id="picker"):
            yield Label("Choose a profile for Claude", id="dlg-title")
            yield Input(placeholder="type to filter…", id="filter")
            yield OptionList(id="plist")
            yield Label("[dim]↑↓ move · Enter pick · Esc cancel[/]", id="dlg-hint")

    def on_mount(self) -> None:
        self.fill("")
        self.query_one(Input).focus()

    def fill(self, q: str) -> None:
        ol = self.query_one(OptionList)
        ol.clear_options()
        q = q.lower().strip()
        group = None
        first = None
        for p in self.profiles:
            if q and q not in f"{p.name} {p.group} {p.proto} {p.server} {p.id}".lower():
                continue
            if p.group != group:
                group = p.group
                ol.add_option(Option(Text(f"── {group or 'Ungrouped'}", style="bold dim"), disabled=True))
            t = Text()
            t.append("● " if p.id == self.current else "  ", style=COLORS["ok"])
            t.append(f"{p.id:>3}  ", style="dim")
            t.append(p.name, style="bold" if p.id == self.current else "")
            t.append(" " * max(2, 30 - cell_len(p.name)))
            t.append(f"{p.proto} · {p.core} · {p.server or '—'}", style="dim")
            if p.bound:
                t.append("  Wi-Fi", style=f"bold {COLORS['busy']}")
            ol.add_option(Option(t, id=str(p.id)))
            if first is None:
                first = ol.option_count - 1
        if first is not None:
            ol.highlighted = first

    @on(Input.Changed)
    def changed(self, e: Input.Changed) -> None:
        self.fill(e.value)

    @on(Input.Submitted)
    def submitted(self, _e) -> None:
        ol = self.query_one(OptionList)
        if ol.highlighted is not None:
            o = ol.get_option_at_index(ol.highlighted)
            if o.id:
                self.dismiss(int(o.id))

    @on(OptionList.OptionSelected)
    def selected(self, e: OptionList.OptionSelected) -> None:
        if e.option.id:
            self.dismiss(int(e.option.id))

    def on_key(self, e) -> None:
        if e.key in ("down", "up") and self.focused is self.query_one(Input):
            ol = self.query_one(OptionList)
            ol.focus()
            ol.action_cursor_down() if e.key == "down" else ol.action_cursor_up()
            e.stop()

    def key_escape(self) -> None:
        self.dismiss(None)


class ClaudeLockTUI(App):
    TITLE = "Claude Lock"
    CSS = """
    Screen { background: $surface; }
    #hero { height: auto; padding: 1 2; margin: 1 1 0 1; border: round $panel-lighten-2; }
    #hero.ok   { border: round #2ec27e; background: #2ec27e 12%; }
    #hero.bad  { border: round #e01b24; background: #e01b24 15%; }
    #hero.warn { border: round #e5a50a; background: #e5a50a 12%; }
    #hero.busy { border: round #3584e4; background: #3584e4 12%; }
    #hero-title { text-style: bold; }
    #spark { height: 2; margin-top: 1; display: none; }
    #spark.on { display: block; }
    #spark > .sparkline--max-color { color: #2ec27e; }
    #spark > .sparkline--min-color { color: #2ec27e 40%; }
    #cols { height: auto; margin: 0 1; }
    .card { border: round $panel-lighten-1; padding: 0 1; height: auto; width: 1fr; border-title-color: $text-muted; border-title-style: bold; }
    .switchrow { height: 3; }
    .switchrow Switch { width: 10; }
    .switchrow .sw-text { padding: 0 1; width: 1fr; height: 3; content-align: left middle; }
    #profile { padding: 0 1; height: auto; }
    #activity { margin: 0 1 1 1; height: auto; }
    #busy { dock: top; height: 1; background: #3584e4; color: white; text-style: bold; padding: 0 2; display: none; }
    #busy.on { display: block; }
    Confirm, ProfilePicker { align: center middle; }
    #dialog { width: 64; height: auto; border: thick $accent; background: $panel; padding: 1 2; }
    #picker { width: 90%; max-width: 110; height: 80%; border: thick $accent; background: $panel; padding: 1 2; }
    #plist { height: 1fr; margin-top: 1; }
    #dlg-title { text-style: bold; margin-bottom: 1; }
    #dlg-hint { margin-top: 1; }
    #dlg-buttons { height: auto; margin-top: 1; align-horizontal: right; }
    #dlg-buttons Button { margin-left: 2; }
    """
    BINDINGS = [
        Binding("l", "toggle_lock", "Lock"),
        Binding("w", "toggle_wifi", "Wi-Fi only"),
        Binding("p", "profile", "Profile"),
        Binding("s", "sync", "Sync"),
        Binding("t", "restart_throne", "Restart Throne"),
        Binding("k", "kill", "Kill sessions"),
        Binding("r", "refresh", "Refresh"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self):
        super().__init__()
        self.ctl = Controller()
        self.snap: Snapshot | None = None
        self.acting = False
        self.lat: list[float] = []

    # ---------- layout ----------
    def compose(self) -> ComposeResult:
        yield Static("", id="busy")
        with VerticalScroll():
            with Vertical(id="hero"):
                yield Static("Checking…", id="hero-title")
                yield Static("", id="hero-sub")
                yield Sparkline([0], id="spark", summary_function=max)
            with Horizontal(id="cols"):
                with Vertical(classes="card", id="protection"):
                    with Horizontal(classes="switchrow"):
                        yield Switch(id="sw-lock")
                        yield Static("[b]Claude lock[/]  [dim](l)[/]", classes="sw-text", id="t-lock")
                    with Horizontal(classes="switchrow"):
                        yield Switch(id="sw-wifi")
                        yield Static("[b]Wi-Fi only[/]  [dim](w)[/]", classes="sw-text", id="t-wifi")
                    yield Static("", id="profile")
                with Vertical(classes="card", id="live"):
                    yield Static("", id="live-body")
            with Vertical(classes="card", id="activity"):
                yield Static("", id="activity-body")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#protection").border_title = "Protection"
        self.query_one("#live").border_title = "Live"
        self.query_one("#activity").border_title = "Activity"
        self.sub_title = f"v{__version__}"
        self.poll()
        self.set_interval(POLL, self._tick)
        self.set_interval(1, self._clock)

    # ---------- polling ----------
    def _tick(self) -> None:
        if not self.acting:
            self.poll()

    def _clock(self) -> None:
        if self.snap:
            self.sub_title = f"v{__version__} · updated {ago(self.snap.at)}"

    @work(thread=True, exclusive=True, group="poll")
    def poll(self) -> None:
        try:
            s = self.ctl.snapshot()
        except Exception as e:
            self.call_from_thread(self.notify, f"Status failed: {e}", severity="error")
            return
        self.call_from_thread(self.render_snap, s)

    # ---------- rendering ----------
    def render_snap(self, s: Snapshot) -> None:
        self.snap = s
        cfg = self.ctl.cfg
        level, title, detail = s.health
        if self.acting:
            level, title = "busy", "Working…"
        hero = self.query_one("#hero")
        hero.set_classes(level)
        prof = s.profile
        self.query_one("#hero-title", Static).update(
            Text.assemble((f"{ICONS[level]} ", f"bold {COLORS[level]}"), (title.upper(), f"bold {COLORS[level]}")))
        sub = detail or (f"Claude goes through {prof.name}" if prof else "")
        chips = []
        if s.proxy and s.proxy.ok:
            chips.append(f"{s.proxy.ms:.0f} ms")
        if s.wifi_lock:
            w = s.wifi
            chips.append(f"Wi-Fi · {w.name}" if w and w.connected else "Wi-Fi offline")
        d = s.link(s.default_iface)
        if d:
            chips.append(("LAN" if d.kind == "ethernet" else "Wi-Fi") + " for the rest")
        if s.sessions:
            chips.append(f"{len(s.sessions)} session{'s' if len(s.sessions) != 1 else ''}")
        self.query_one("#hero-sub", Static).update(
            Text.assemble((sub + "\n", ""), ("  ·  ".join(chips), "dim")))
        if s.proxy:
            self.lat.append(s.proxy.ms if s.proxy.ok else 0)
            self.lat = self.lat[-80:]
            sp = self.query_one("#spark", Sparkline)
            sp.data = self.lat or [0]
            sp.set_class(len(self.lat) >= 3, "on")

        busy = self.acting or bool(s.busy)
        bar = self.query_one("#busy", Static)
        if s.busy and not self.acting:
            bar.update(f"⟳ {s.busy.get('msg', 'Working')} (from another window)")
            bar.add_class("on")
        elif not self.acting:
            bar.remove_class("on")

        sl, sw = self.query_one("#sw-lock", Switch), self.query_one("#sw-wifi", Switch)
        with self.prevent(Switch.Changed):
            sl.value = s.lock_state != "off"
            sw.value = bool(s.wifi_lock)
        sl.disabled = busy or not s.throne_installed
        sw.disabled = busy or not (s.rule or s.wifi_lock)
        lock_sub = {"on": "[green]on[/] · pinned, blocked direct, watchdog armed",
                    "partial": "[yellow]partly on[/] · toggle off and on to repair",
                    "off": "[dim]off · Claude uses any route[/]"}[s.lock_state]
        self.query_one("#t-lock", Static).update(f"[b]Claude lock[/]  [dim](l)[/]\n{lock_sub}")
        if s.wifi_lock:
            w = s.wifi
            other = s.link(s.default_iface)
            o = "LAN" if other and other.kind == "ethernet" else "Wi-Fi too"
            wsub = f"[green]on[/] · Claude → {w.name if w and w.connected else '[red]not connected[/]'} · rest → {o}"
            if not s.wifi_bound_ok:
                wsub += " [yellow]· binding not on profile, press s[/]"
        elif not s.rule:
            wsub = "[dim]turn the lock on first[/]"
        else:
            wsub = "[dim]off · keep LAN for downloads, Wi-Fi for Claude[/]"
        self.query_one("#t-wifi", Static).update(f"[b]Wi-Fi only[/]  [dim](w)[/]\n{wsub}")

        pt = Text()
        pt.append("\nProfile  ", style="dim")
        pt.append("(p change · s sync)\n", style="dim")
        if prof:
            pt.append(prof.name, style="bold")
            pt.append(f"\n#{prof.id} · {prof.proto} · {prof.core} · {prof.group}\n{prof.server}"
                      + (f":{prof.port}" if prof.port else ""), style="dim")
        else:
            pt.append("—")
        self.query_one("#profile", Static).update(pt)

        rows = []
        if s.proxy is None:
            rows.append(line("off", "Proxy", "checking…"))
        elif s.proxy.ok:
            rows.append(line("ok", "Proxy", f"live · {s.proxy.ms:.0f} ms to {cfg.check_url.split('/')[2]}"))
        else:
            rows.append(line("bad", "Proxy", f"down · {s.proxy.error}"))
        total = sum(s.claude_conns.values())
        if not total:
            rows.append(line("off", "Claude traffic", "no open connections now"))
        else:
            parts = ", ".join(f"{n} via {k or 'default route'}" for k, n in s.claude_conns.items())
            if s.wifi_lock:
                good = set(s.claude_conns) == {s.wifi_lock}
                rows.append(line("ok" if good else "warn", "Claude traffic",
                                 parts + (" · verified Wi-Fi only" if good else " · not all on Wi-Fi")))
            else:
                rows.append(line("ok", "Claude traffic", parts))
        for kind, name in (("wifi", "Wi-Fi"), ("ethernet", "LAN")):
            l = next((x for x in s.links if x.kind == kind), None)
            if not l:
                rows.append(line("off", name, "no device"))
            elif not l.connected:
                rows.append(line("off", name, f"disconnected · {l.iface}"))
            else:
                bits = [l.name] + ([f"{l.signal}%"] if l.signal is not None else []) + [l.ip]
                if l.iface == s.default_iface:
                    bits.append("default route")
                rows.append(line("ok", name, " · ".join(bits)))
        if not s.throne_installed:
            rows.append(line("off", "Throne", "not installed"))
        else:
            rows.append(line("ok" if s.throne_running else "bad", "Throne",
                             ("running" if s.throne_running else "stopped") + f" · {s.route_profile}"))
        wl, wt = s.watchdog_view(cfg.interval)
        rows.append(line(wl, "Watchdog", wt))
        rows.append(line("ok" if s.sessions else "off", "Claude sessions",
                         f"{len(s.sessions)} running" if s.sessions else "none"))
        for ses in s.sessions[:6]:
            rows.append(line(None, f"  └ {ses['pid']}", f"{ses['cwd']}  ({ago(ses['since'])})"))
        self.query_one("#live-body", Static).update(grid(rows))

        evs = events(8)
        et = []
        for e in evs:
            ic, lv = EV_ICON.get(e["kind"], ("•", "off"))
            t = Text()
            t.append(f" {time.strftime('%m-%d %H:%M', time.localtime(e['t']))}  ", style="dim")
            t.append(f"{ic} ", style=COLORS[lv])
            t.append(e["msg"])
            et.append(t)
        self.query_one("#activity-body", Static).update(
            Text("\n").join(et) if et else Text(" Nothing yet. Actions and watchdog alerts show up here.", style="dim"))

    # ---------- actions ----------
    def _sudo_ready(self) -> bool:
        """Ask for the sudo password on the real terminal once, before an action needs it."""
        if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
            return True
        with self.suspend():
            print("\nClaude Lock needs your sudo password (for /etc/hosts and Throne's core).")
            ok = subprocess.run(["sudo", "-v"]).returncode == 0
        return ok

    def run_op(self, fn, *args, sudo: bool = True) -> None:
        if self.acting:
            self.notify("Another action is running", severity="warning")
            return
        if sudo and not self._sudo_ready():
            self.notify("sudo was refused", severity="error")
            return
        self.acting = True
        bar = self.query_one("#busy", Static)
        bar.update("⟳ Working…")
        bar.add_class("on")
        if self.snap:
            self.render_snap(self.snap)
        self._do(fn, args)

    @work(thread=True)
    def _do(self, fn, args) -> None:
        bar = self.query_one("#busy", Static)

        def progress(msg: str) -> None:
            self.call_from_thread(bar.update, f"⟳ {msg}")
        try:
            res, ok = fn(*args, progress=progress), True
        except OpError as e:
            res, ok = str(e), False
        except Exception as e:
            res, ok = f"Unexpected error: {e}", False
        self.call_from_thread(self._done, res, ok)

    def _done(self, res: str, ok: bool) -> None:
        self.acting = False
        self.query_one("#busy", Static).remove_class("on")
        self.notify(res, title="Done" if ok else "Failed", severity="information" if ok else "error",
                    timeout=6 if ok else 12)
        self.poll()

    @on(Switch.Changed, "#sw-lock")
    def lock_switch(self, e: Switch.Changed) -> None:
        self.action_toggle_lock(e.value)

    @on(Switch.Changed, "#sw-wifi")
    def wifi_switch(self, e: Switch.Changed) -> None:
        self.action_toggle_wifi(e.value)

    def _reset_switches(self) -> None:
        if self.snap:
            self.render_snap(self.snap)

    def action_toggle_lock(self, want: bool | None = None) -> None:
        s = self.snap
        if not s or self.acting:
            return self._reset_switches()
        on = s.lock_state != "off"
        want = (not on) if want is None else want
        if want == on and s.lock_state != "partial":
            return
        if want:
            self.run_op(self.ctl.lock_on)
        else:
            def go(yes):
                if yes:
                    self.run_op(self.ctl.lock_off)
                else:
                    self._reset_switches()
            self.push_screen(Confirm("Turn the Claude lock off?",
                                     "Claude will use any route again, /etc/hosts is restored and the watchdog stops.",
                                     "Turn off", danger=True), go)

    def action_toggle_wifi(self, want: bool | None = None) -> None:
        s = self.snap
        if not s or self.acting:
            return self._reset_switches()
        on = bool(s.wifi_lock)
        want = (not on) if want is None else want
        if want == on:
            return
        if want and not s.rule:
            self.notify("Turn the Claude lock on first", severity="warning")
            return self._reset_switches()
        if want and not s.wifi:
            self.notify("No Wi-Fi card found", severity="warning")
            return self._reset_switches()
        self.run_op(self.ctl.wifi_on if want else self.ctl.wifi_off)

    def action_profile(self) -> None:
        if self.acting or not self.snap:
            return
        cur = self.snap.profile.id if self.snap.profile else -1

        def picked(pid):
            if pid is None:
                return
            if pid == cur:
                self.notify("That profile is already in use")
                return
            p = self.ctl.throne.profile(pid)
            body = ("Throne restarts for a few seconds; the watchdog holds fire meanwhile."
                    + (" The Wi-Fi lock moves with it." if self.snap.wifi_lock else "")
                    if self.snap.rule else "The lock is off, so this takes effect when you turn it on.")
            self.push_screen(Confirm(f"Switch Claude to {p.name}?", body, "Switch"),
                             lambda yes: yes and self.run_op(self.ctl.set_profile, pid, sudo=self.snap.rule))
        self.push_screen(ProfilePicker(self.ctl, cur), picked)

    def action_sync(self) -> None:
        self.run_op(self.ctl.sync)

    def action_restart_throne(self) -> None:
        self.push_screen(Confirm("Restart Throne?", "All proxied traffic pauses for a few seconds. "
                                 "The watchdog holds fire meanwhile.", "Restart"),
                         lambda yes: yes and self.run_op(self.ctl.restart_throne))

    def action_kill(self) -> None:
        n = len(self.snap.sessions) if self.snap else 0
        if not n:
            self.notify("No Claude sessions running")
            return
        self.push_screen(Confirm(f"Kill {n} Claude session{'s' if n != 1 else ''}?",
                                 "Unsaved conversations in them end immediately.", "Kill all", danger=True),
                         lambda yes: yes and self._kill())

    @work(thread=True)
    def _kill(self) -> None:
        msg = self.ctl.kill_sessions()
        self.call_from_thread(self.notify, msg)
        self.call_from_thread(self.poll)

    def action_refresh(self) -> None:
        self.poll()


def main() -> None:
    os.environ.pop("CLAUDE_LOCK_GUI", None)
    os.environ["CLAUDE_LOCK_TUI"] = "1"        # sudo() must never prompt inside the full-screen UI
    ClaudeLockTUI().run()
