"""Claude Lock terminal UI (Textual). Works over SSH and on servers without a desktop."""
from __future__ import annotations

import dataclasses
import os
import subprocess
import time

from rich.cells import cell_len
from rich.markup import escape
from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Label, OptionList, Sparkline, Static, Switch
from textual.widgets.option_list import Option

from . import __version__, helptext, remote, routes, sessions, system
from .core import Controller, Snapshot, events
from .system import OpError

POLL = 3
COLORS = {"ok": "#2ec27e", "bad": "#e01b24", "warn": "#e5a50a", "off": "#77767b", "busy": "#3584e4"}
ICONS = {"ok": "●", "bad": "●", "warn": "◐", "off": "○", "busy": "◌"}
EV_ICON = {"down": ("✖", "bad"), "kill": ("☠", "bad"), "up": ("✔", "ok"), "lock": ("🔒", "ok"),
           "unlock": ("🔓", "off"), "wifi": ("📶", "busy"), "link": ("📶", "busy"), "profile": ("⇄", "busy"),
           "sync": ("⟳", "busy"), "throne": ("↻", "busy"), "freeze": ("❄", "busy"), "resume": ("▶", "ok"),
           "failover": ("⇄", "warn"), "exit": ("🌍", "warn"), "leak": ("⚠", "bad")}


def tok(n: int) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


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


class Help(ModalScreen[None]):
    """What each box on the screen is: the same words as behind the "?" of the desktop app."""

    def compose(self) -> ComposeResult:
        with Vertical(id="picker"):
            yield Label("Help  (Esc closes)", id="dlg-title")
            with VerticalScroll(id="plist"):
                for key in ("status", "protection", "live", "sessions", "approvals", "interrupted", "drop", "tokens", "learn",
                            "stability", "activity", "phone", "telegram"):
                    t = helptext.TOPICS[key]
                    yield Static("\n".join([f"[b]{escape(t['title'])}[/]", escape(t["what"]),
                                            *(f"  [b]{escape(n)}[/]: {escape(x)}" for n, x in t["items"]), ""]))
                yield Static(escape(f"The guide: {helptext.QUICK_START}"))

    def on_mount(self) -> None:
        self.query_one("#plist").focus()

    def key_escape(self) -> None:
        self.dismiss(None)

    key_q = key_question_mark = key_escape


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
            t.append(f"{p.proto} · {p.core} · {p.server or '—'}" + (f" · {p.tested}" if p.tested else ""), style="dim")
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


class SessionPicker(ModalScreen[str | None]):
    """Pick one entry: ids are "resume:<sid>", "kill:<pid>" or "all"."""

    def __init__(self, title: str, items: list[tuple[str, Text]]):
        super().__init__()
        self.t, self.items = title, items

    def compose(self) -> ComposeResult:
        with Vertical(id="picker"):
            yield Label(self.t, id="dlg-title")
            yield OptionList(*[Option(t, id=i) for i, t in self.items], id="plist")
            yield Label("[dim]↑↓ move · Enter pick · Esc cancel[/]", id="dlg-hint")

    def on_mount(self) -> None:
        self.query_one(OptionList).focus()

    @on(OptionList.OptionSelected)
    def selected(self, e: OptionList.OptionSelected) -> None:
        self.dismiss(e.option.id)

    def key_escape(self) -> None:
        self.dismiss(None)


class TelegramSetup(ModalScreen[bool]):
    """Your own bot: token, chat IDs, alerts, /cl commands, forwarding."""

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        self.st = ctl.telegram_status()

    def compose(self) -> ComposeResult:
        t = self.st
        with VerticalScroll(id="tgdlg"):
            yield Label("Telegram bot", id="dlg-title")
            yield Label("[dim]Make a bot with @BotFather, paste its token, send /start to it, then Detect.\n"
                        "The bot stays yours: other messages can go to your own command.[/]")
            yield Label(f"Token [dim]{'(saved: ' + t['token'] + ', leave empty to keep)' if t['token'] else ''}[/]")
            yield Input(placeholder="123456:ABC-DEF…", password=True, id="tg-token")
            yield Label("Chat IDs [dim](comma separated)[/]")
            yield Input(", ".join(t["chats"]), placeholder="e.g. 123456789", id="tg-chats")
            yield Label("Proxy for Telegram [dim](optional)[/]")
            yield Input(t["proxy"], placeholder="http://127.0.0.1:2080", id="tg-proxy")
            yield Label("Command for other messages [dim](optional; env TG_TEXT, TG_CHAT, TG_UPDATE)[/]")
            yield Input(t["forward"], placeholder="~/bin/my-bot-handler", id="tg-forward")
            with Horizontal(classes="switchrow"):
                yield Switch(t["alerts"], id="tg-alerts")
                yield Static("[b]Alerts[/]\n[dim]drops, freezes, resumes, failovers[/]", classes="sw-text")
            with Horizontal(classes="switchrow"):
                yield Switch(t["listen"], id="tg-listen")
                yield Static("[b]Answer /cl commands[/]\n[dim]off if another program reads this bot[/]",
                             classes="sw-text")
            yield Static("", id="tg-msg")
            with Horizontal(id="dlg-buttons"):
                if t["has_token"]:
                    yield Button("Remove", id="tg-forget", variant="error")
                yield Button("Check", id="tg-check")
                yield Button("Detect", id="tg-detect")
                yield Button("Test", id="tg-test")
                yield Button("Cancel", id="no")
                yield Button("Save", id="yes", variant="primary")

    def msg(self, text: str) -> None:
        self.query_one("#tg-msg", Static).update(text)

    def _chats(self) -> list[str]:
        return [c.strip() for c in self.query_one("#tg-chats", Input).value.replace(" ", ",").split(",") if c.strip()]

    @on(Button.Pressed)
    def pressed(self, e: Button.Pressed) -> None:
        bid = e.button.id
        if bid == "no":
            self.dismiss(False)
        elif bid in ("tg-check", "tg-detect", "tg-test", "tg-forget", "yes"):
            self.msg("[dim]…[/]")
            self.run_btn(bid)

    @work(thread=True)
    def run_btn(self, bid: str) -> None:
        tok = self.query_one("#tg-token", Input).value.strip()
        try:
            if bid == "tg-check":
                if not tok:
                    raise OpError("Paste the token first")
                out = f"[green]✓ token works: @{self.ctl.telegram_check(tok)}[/]. Send /start to it, then Detect."
            elif bid == "tg-detect":
                found = self.ctl.telegram_detect(tok or None)
                if not found:
                    out = "[yellow]Nobody wrote to the bot yet: send it /start, then Detect again.[/]"
                else:
                    have = self._chats()
                    ids = have + [f["id"] for f in found if f["id"] not in have]
                    self.app.call_from_thread(setattr, self.query_one("#tg-chats", Input), "value", ", ".join(ids))
                    out = "[green]Found:[/] " + ", ".join(f"{f['name'] or ''} {f['id']}" for f in found) + ". Save next."
            elif bid == "tg-test":
                out = f"[green]✓ {self.ctl.telegram_test()}[/]"
            elif bid == "tg-forget":
                self.ctl.telegram_forget()
                self.app.call_from_thread(self.dismiss, True)
                return
            else:
                r = self.ctl.telegram_setup(tok or None, self._chats(), self.query_one("#tg-alerts", Switch).value,
                                            self.query_one("#tg-listen", Switch).value,
                                            self.query_one("#tg-forward", Input).value,
                                            self.query_one("#tg-proxy", Input).value)
                self.app.call_from_thread(self.app.notify, r, title="Telegram")
                self.app.call_from_thread(self.dismiss, True)
                return
        except OpError as e:
            out = f"[red]✗ {e}[/]"
        self.app.call_from_thread(self.msg, out)

    def key_escape(self) -> None:
        self.dismiss(False)


class PhonePair(ModalScreen[bool | str]):
    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="tgdlg"):
            yield Label("Pair a phone", id="dlg-title")
            yield Label("Name of the phone")
            yield Input("My phone", id="ph-name")
            yield Static("", id="ph-qr")
            yield Static("", id="ph-control")
            yield Static("Tailscale: checking…", id="ph-tail")
            with Horizontal(id="dlg-buttons"):
                yield Button("Close", id="no")
                yield Button("…", id="control", disabled=True)
                yield Button("Set up Tailscale", id="tail", disabled=True)
                yield Button("Show QR code", id="yes", variant="primary")

    def on_mount(self) -> None:
        self.show_control()
        self.ask_tailscale()
        self.set_interval(3, self.ask_tailscale)

    @work(thread=True, exclusive=True, group="tail")
    def ask_tailscale(self) -> None:
        d = self.ctl.tailscale_status()
        if self.is_attached:
            self.app.call_from_thread(self.show_tailscale, d)

    def show_tailscale(self, d: dict) -> None:
        t = Text(f"Tailscale: {d['busy'] or d['summary']}", style="dim")
        for s in d["steps"]:
            t.append(f"\n {'✓' if s['done'] else '·'} {s['title']}" + (f"\n     {s['text']}" if s["text"] else "")
                     + (f"\n     {s['url']}" if s["url"] else ""))
        self.query_one("#ph-tail", Static).update(t)
        self.query_one("#tail", Button).disabled = not d["button"] or bool(d["busy"])

    def show_control(self, note: str = "") -> None:
        st = remote.status(self.ctl.cfg)
        self.query_one("#ph-control", Static).update(Text(
            f"{remote.TITLE}: {'on' if st['ready'] else 'on, but its hooks are missing' if st['on'] else 'off'}. "
            f"{remote.HELP}." + (f"\n{note}" if note else ""), style="dim"))
        b = self.query_one("#control", Button)
        b.label = "Stop session control" if st["ready"] else "Allow session control"
        b.disabled = False

    @work(thread=True)
    def set_control(self, on: bool) -> None:
        try:
            note = f"✓ {self.ctl.phone_control(on)}"
        except Exception as e:
            note = f"✗ {e}"
        self.app.call_from_thread(self.show_control, note)

    @on(Button.Pressed)
    def pressed(self, e: Button.Pressed) -> None:
        if e.button.id == "no":
            self.dismiss(True)
        elif e.button.id == "tail":
            self.dismiss("tailscale")
        elif e.button.id == "control":
            e.button.disabled = True
            self.set_control(not remote.status(self.ctl.cfg)["ready"])
        else:
            e.button.disabled = True
            self.make()

    @work(thread=True)
    def make(self) -> None:
        from .api import qr_text
        try:
            d = self.ctl.phone_pair(self.query_one("#ph-name", Input).value)
            t = Text(qr_text(d["uri"]), style="white on black")
            t.append(f"\n\nScan with Claude Lock on the phone · {', '.join(d['hosts'])} : {d['port']}", style="dim")
        except Exception as e:
            t = Text(f"✗ {e}", style="red")
        self.app.call_from_thread(self.query_one("#ph-qr", Static).update, t)

    def key_escape(self) -> None:
        self.dismiss(True)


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
    #sessions, #stability { margin: 0 1; height: auto; }
    #busy { dock: top; height: 1; background: #3584e4; color: white; text-style: bold; padding: 0 2; display: none; }
    #busy.on { display: block; }
    Confirm, ProfilePicker, SessionPicker, TelegramSetup, PhonePair { align: center middle; }
    #tgdlg { width: 80; max-width: 95%; height: 90%; border: thick $accent; background: $panel; padding: 1 2; }
    #tgdlg Input { margin-bottom: 1; }
    #tg-msg { margin-top: 1; height: auto; }
    #dialog { width: 64; height: auto; border: thick $accent; background: $panel; padding: 1 2; }
    #picker { width: 90%; max-width: 110; height: 80%; border: thick $accent; background: $panel; padding: 1 2; }
    #plist { height: 1fr; margin-top: 1; }
    #dlg-title { text-style: bold; margin-bottom: 1; }
    #dlg-hint { margin-top: 1; }
    #dlg-buttons { height: auto; margin-top: 1; align-horizontal: right; }
    #dlg-buttons Button { margin-left: 2; }
    """
    BINDINGS = [
        Binding("C", "connect", "Connect"),
        Binding("l", "toggle_lock", "Lock"),
        Binding("w", "toggle_wifi", "Wi-Fi only"),
        Binding("e", "toggle_lan", "LAN only"),
        Binding("x", "toggle_killswitch", "Kill-switch"),
        Binding("f", "freeze", "Freeze/thaw"),
        Binding("R", "resume", "Resume"),
        Binding("D", "dismiss", "Dismiss interrupted", show=False),
        Binding("K", "kill_one", "Kill one", show=False),
        Binding("g", "telegram", "Telegram"),
        Binding("o", "toggle_tokens", "Token saver"),
        Binding("O", "tokens_mode", "Saver mode", show=False),
        Binding("n", "toggle_learn", "Learning"),
        Binding("N", "learn_mode", "Learning mode", show=False),
        Binding("a", "approve", "Approve", show=False),
        Binding("d", "deny", "Deny", show=False),
        Binding("F", "freeze_one", "Freeze one", show=False),
        Binding("c", "cancel", "Cancel action"),
        Binding("m", "phone", "Pair phone"),
        Binding("p", "profile", "Profile"),
        Binding("b", "best", "Best route"),
        Binding("B", "smart", "Smart route", show=False),
        Binding("s", "sync", "Sync"),
        Binding("t", "restart_throne", "Restart Throne"),
        Binding("k", "kill", "Kill sessions"),
        Binding("r", "refresh", "Refresh"),
        Binding("question_mark", "help", "Help"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self):
        super().__init__()
        self.ctl = Controller()
        self.snap: Snapshot | None = None
        self.pending: dict = {}
        self.opened = False            # the first status was seen (and Throne started, if it was not running)
        self.intent: dict = {}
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
                    with Horizontal(classes="switchrow"):
                        yield Switch(id="sw-lan")
                        yield Static("[b]LAN only[/]  [dim](e)[/]", classes="sw-text", id="t-lan")
                    with Horizontal(classes="switchrow"):
                        yield Switch(id="sw-ks")
                        yield Static(f"[b]{system.KS_LABEL}[/]  [dim](x)[/]", classes="sw-text", id="t-ks")
                    with Horizontal(classes="switchrow"):
                        yield Switch(id="sw-tok")
                        yield Static("[b]Token saver[/]  [dim](o · O mode)[/]", classes="sw-text", id="t-tok")
                    with Horizontal(classes="switchrow"):
                        yield Switch(id="sw-learn")
                        yield Static("[b]Learning[/]  [dim](n · N mode)[/]", classes="sw-text", id="t-learn")
                    yield Static("", id="profile")
                with Vertical(classes="card", id="live"):
                    yield Static("", id="live-body")
            with Vertical(classes="card", id="sessions"):
                yield Static("", id="sessions-body")
            with Vertical(classes="card", id="stability"):
                yield Static("", id="stability-body")
            with Vertical(classes="card", id="activity"):
                yield Static("", id="activity-body")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#protection").border_title = "Protection"
        self.query_one("#live").border_title = "Live"
        self.query_one("#activity").border_title = "Activity"
        self.query_one("#sessions").border_title = ("Claude sessions  (F freeze one · f all · R resume · K kill one · "
                                                    "k all · a/d approve/deny)")
        self.query_one("#stability").border_title = "Stability, last 24 h"
        self.stab_at = 0.0
        self.sub_title = f"v{__version__}"
        self.poll()
        self.set_interval(POLL, self._tick)
        self.set_interval(1, self._clock)
        self.set_interval(0.4, self._watch_ops)

    # ---------- polling ----------
    def _tick(self) -> None:
        self.poll()

    def _clock(self) -> None:
        if self.snap:
            self.sub_title = f"v{__version__} · updated {ago(self.snap.at)}"
            self.poll_sessions()

    @work(thread=True, exclusive=True, group="sessions")
    def poll_sessions(self) -> None:
        """Only the sessions (milliseconds, no network): freeze, thaw, busy/idle show at once."""
        try:
            live, fz = sessions.live(), sessions.frozen_state()
        except Exception:
            return
        snap = self.snap
        if snap:
            self.call_from_thread(self.render_snap, dataclasses.replace(snap, sessions=live, frozen=fz))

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
        if not self.query("#hero"):          # quitting: a check that was still running comes in late
            return
        self.snap = s
        cfg = self.ctl.cfg
        if not self.opened and s.proxy:          # once, with the first full status
            self.opened = True
            if cfg.auto_connect and s.auto_connect_due and not self.pending:
                self.run_op(self.ctl.lock_on, sudo=False, intent={"lock": True}, kw={"ask": False})
                return
        level, title, detail = s.health
        hero = self.query_one("#hero")
        hero.set_classes(level)
        prof = s.profile
        self.query_one("#hero-title", Static).update(
            Text.assemble((f"{ICONS[level]} ", f"bold {COLORS[level]}"), (title.upper(), f"bold {COLORS[level]}")))
        sub = detail or (f"Claude goes through {prof.name}" if prof else "")
        if s.connect_label:
            sub += f"  [{s.connect_label}: press C]"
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

        bar = self.query_one("#busy", Static)
        if s.busy and not self.pending:
            bar.update(f"⟳ {s.busy.get('msg', 'Working')} (from elsewhere) · c to cancel")
            bar.add_class("on")
        elif not self.pending:
            bar.remove_class("on")
        it = self.intent

        sl, sw = self.query_one("#sw-lock", Switch), self.query_one("#sw-wifi", Switch)
        se, sk = self.query_one("#sw-lan", Switch), self.query_one("#sw-ks", Switch)
        with self.prevent(Switch.Changed):
            link = it.get("link", s.link_kind if s.wifi_lock else None)
            sl.value = it.get("lock", s.lock_state != "off")
            sw.value = link == "wifi"
            se.value = link == "ethernet"
            sk.value = it.get("ks", bool(s.killswitch))
            self.query_one("#sw-tok", Switch).value = it.get("tok", bool(s.tokens.get("enabled")))
            self.query_one("#sw-learn", Switch).value = it.get("learn", bool(s.learn.get("enabled")))
        sl.disabled = not s.throne_installed
        sw.disabled = not (sl.value or s.wifi_lock)
        se.disabled = not (sl.value or s.wifi_lock)
        ks = (f"[green]on[/] · {system.KS_BY} rejects any packet that tries to reach Anthropic directly" if s.killswitch
              else "[yellow]missing[/] · press x to load it again" if s.ks_wanted and s.killswitch is False
              else f"[dim]off · {system.KS_TOOL} rule that blocks leaks even if an app ignores the proxy[/]")
        self.query_one("#t-ks", Static).update(f"[b]{system.KS_LABEL}[/]  [dim](x)[/]\n{ks}")
        tk = s.tokens or {}
        if tk.get("enabled"):
            tsub = f"[green]on[/] · {tk['mode']}" + (f" (now {tk['profile']})" if tk["mode"] == "auto" and tk.get("profile")
                                                    else "")
            if tk.get("requests"):
                tsub += f" · saving ~{tk['saved']}% · mean context {tok(tk['mean'])}"
                if tk.get("baseline"):
                    tsub += f" (before {tok(tk['baseline'])})"
        else:
            tsub = "[dim]off · tool loading on demand and compaction between tasks for Claude Code[/]"
        self.query_one("#t-tok", Static).update(f"[b]Token saver[/]  [dim](o · O mode)[/]\n{tsub}")
        ln = s.learn or {}
        if ln.get("enabled"):
            t = ln.get("trend")
            lsub = f"[green]on[/] · {ln['mode']} · {ln['in_use']} rules in use"
            lsub += f" · corrections {t['first']} → {t['lately']} per 10 messages" if t else \
                f" · {ln['sessions']} sessions read" if ln.get("sessions") else ""
        else:
            lsub = "[dim]off · learns your corrections and preferences, opens each conversation with them[/]"
        self.query_one("#t-learn", Static).update(f"[b]Learning[/]  [dim](n · N mode)[/]\n{lsub}")
        lock_sub = {"on": "[green]on[/] · pinned, blocked direct, watchdog armed",
                    "partial": "[yellow]partly on[/] · toggle off and on to repair",
                    "off": "[dim]off · Claude uses any route[/]"}[s.lock_state]
        self.query_one("#t-lock", Static).update(f"[b]Claude lock[/]  [dim](l)[/]\n{lock_sub}")
        for kind, wid, key, idle in (("wifi", "#t-wifi", "w", "keep LAN for downloads, Wi-Fi for Claude"),
                                     ("ethernet", "#t-lan", "e", "Claude on the cable, everything else on Wi-Fi")):
            name = "Wi-Fi" if kind == "wifi" else "LAN"
            if s.wifi_lock and s.link_kind == kind:
                w = s.wifi
                other = s.link(s.default_iface)
                o = ("LAN" if other.kind == "ethernet" else "Wi-Fi") if other and other.iface != s.wifi_lock \
                    else f"{name} too"
                wsub = f"[green]on[/] · Claude → {w.name if w and w.connected else '[red]not connected[/]'} · rest → {o}"
                if not s.wifi_bound_ok:
                    wsub += " [yellow]· binding not on profile, press s[/]"
            elif not s.rule:
                wsub = "[dim]turn the lock on first[/]"
            elif not s.first(kind):
                wsub = f"[dim]no {name} card[/]"
            else:
                wsub = f"[dim]off · {idle}[/]"
            self.query_one(wid, Static).update(f"[b]{name} only[/]  [dim]({key})[/]\n{wsub}")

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
            rows.append(line("off", "Claude traffic", "no open connections now" + system.no_conns_note(prof)))
        else:
            parts = ", ".join(f"{n} via {k or 'default route'}" for k, n in s.claude_conns.items())
            if s.wifi_lock:
                good = set(s.claude_conns) == {s.wifi_lock}
                rows.append(line("ok" if good else "warn", "Claude traffic",
                                 parts + (f" · verified {s.link_name} only" if good else f" · not all on {s.link_name}")))
            else:
                rows.append(line("ok", "Claude traffic", parts))
        if s.direct:
            rows.append(line("bad", "Direct", f"{s.direct} connection(s) to Anthropic bypass the proxy"))
        ex = s.exit or {}
        if ex.get("ip"):
            rows.append(line("bad" if ex.get("bad") else "ok", "Exit",
                             f"{ex.get('country')} · {ex.get('ip')} · via {ex.get('colo')} · {ago(ex.get('at', 0))}"
                             + (" · BLOCKED REGION" if ex.get("bad") else "")))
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
        self.query_one("#live-body", Static).update(grid(rows))
        self.render_sessions(s)
        if time.time() - self.stab_at > 60:
            self.stab_at = time.time()
            self.render_stability()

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

    def render_sessions(self, s: Snapshot) -> None:
        out: list[Text] = []
        for i, p in enumerate(s.prompts):
            t = Text()
            t.append(f" ❓ {p['label']} is waiting for your approval  (a approve · d deny)\n", style=f"bold {COLORS['warn']}")
            t.append("   " + p["question"].replace("\n", "\n   ") + "\n", style="")
            out.append(t)
        for x in s.sessions:
            t = Text()
            if x.frozen:
                t.append(" ❄ frozen   ", style=f"bold {COLORS['busy']}")
            elif x.status == "busy":
                t.append(" ● working  ", style=f"bold {COLORS['warn']}")
            elif x.status == "idle":
                t.append(" ● idle     ", style=COLORS["ok"])
            else:
                t.append(" ● running  ", style="dim")
            t.append(x.label, style="bold")
            t.append(f"\n   {x.short_cwd} · {x.where} · PID {x.pid} · started {ago(x.started)}", style="dim")
            if x.model or x.context:
                t.append(f"\n   {x.model} · context {tok(x.context)} · {tok(x.tokens_out)} tokens out", style="dim")
            if x.last_prompt:
                t.append(f"\n   › {x.last_prompt[:140]}", style="italic dim")
            out.append(t)
        rest = s.interrupted + [{"id": o.id, "label": o.label, "cwd": o.cwd, "why": "died while working",
                                 "killed": o.updated, "working": True} for o in s.orphans]
        if rest:
            out.append(Text("\n Interrupted  (R to resume, D to dismiss)", style="bold"))
            for d in rest[:8]:
                t = Text()
                t.append(" ⏸ ", style=COLORS["warn"] if d.get("working") else "dim")
                t.append(d.get("label") or d["id"][:8], style="bold")
                t.append(f"  {'mid-task · ' if d.get('working') else ''}{d.get('why', '')} · {ago(d.get('killed', 0))}"
                         + (" · resumes by itself" if d.get("auto") else ""), style="dim")
                out.append(t)
        self.query_one("#sessions-body", Static).update(
            Text("\n").join(out) if out else Text(" No Claude sessions running.", style="dim"))

    @work(thread=True, group="stab")
    def render_stability(self) -> None:
        h = self.ctl.history(24)
        body = self.query_one("#stability-body", Static)
        if not h:
            self.call_from_thread(body.update, Text(" No history yet: the watchdog records one line per minute.", style="dim"))
            return
        ok = sum(d["ok"] for d in h)
        fail = sum(d["fail"] for d in h)
        up = ok / max(1, ok + fail)
        ms = sorted(d["ms"] for d in h if d.get("ms"))
        drops = sum(1 for e in events(500) if e["kind"] == "down" and time.time() - e["t"] < 86400)
        lv = "ok" if up >= 0.99 else "warn" if up >= 0.9 else "bad"
        t = Text(" ")
        t.append(f"{100 * up:.2f}%", style=f"bold {COLORS[lv]}")
        t.append(" up   ", style="dim")
        if ms:
            t.append(f"{ms[len(ms) // 2]} ms", style="bold")
            t.append(" median   ", style="dim")
            t.append(f"{ms[min(len(ms) - 1, int(len(ms) * .95))]} ms", style="bold")
            t.append(" p95   ", style="dim")
        t.append(str(drops), style=f"bold {COLORS['ok' if not drops else 'warn']}")
        t.append(" drops\n\n ", style="dim")
        blocks = "▁▂▃▄▅▆▇█"
        for b in self.ctl.hourly(h, 24):
            if b["up"] is None:
                t.append("· ", style="dim")
            else:
                l2 = "ok" if b["up"] >= 0.99 else "warn" if b["up"] >= 0.9 else "bad"
                t.append(blocks[max(0, min(7, round((b["up"] - 0.8) / 0.2 * 7)))] + " ", style=COLORS[l2])
        t.append("\n 24 h ago" + " " * 34 + "now", style="dim")
        per = self.ctl.per_profile(h)
        if per:
            t.append("\n\n Profiles", style="bold")
            cur = self.snap.profile.id if self.snap and self.snap.profile else None
            for x in per[:5]:
                l3 = "ok" if x["up"] >= 0.99 else "warn" if x["up"] >= 0.9 else "bad"
                t.append(f"\n  {'●' if x['id'] == cur else ' '} ", style=COLORS["busy"])
                t.append(f"{x['name'][:34]:<34} ")
                t.append(f"{100 * x['up']:6.2f}%", style=COLORS[l3])
                t.append(f"  {(str(round(x['ms'])) + ' ms') if x['ms'] else '—':>8}  {x['checks']} checks", style="dim")
        b = routes.brief(self.ctl.cfg)
        t.append(f"\n\n {routes.TITLE}", style="bold")
        t.append("  on" if b["on"] else "  off (B)", style="dim")
        if x := b["suggest"]:
            t.append(f"\n  {x['drops']} drops within an hour. Better: {x['name']} (b)", style=COLORS["warn"])
        self.call_from_thread(body.update, t)

    # ---------- actions ----------
    def _sudo_ready(self) -> bool:
        """Ask for the sudo password on the real terminal once, before an action needs it."""
        if system.WINDOWS:                   # Windows asks by itself, in its own dialog
            return True
        if subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0:
            return True
        with self.suspend():
            print("\nClaude Lock needs your sudo password (for /etc/hosts and Throne's core).")
            ok = subprocess.run(["sudo", "-v"]).returncode == 0
        return ok

    def run_op(self, fn, *args, sudo: bool = True, intent: dict | None = None,
               kw: dict | None = None) -> None:
        """Start the action as a background process; the UI stays live. A newer Throne action
        replaces the running one; c cancels."""
        if sudo and not self._sudo_ready():
            self.notify("sudo was refused", severity="error")
            return self._reset_switches()
        try:
            oid = self.ctl.start_op(fn.__name__, args, kw, new_session=False)   # keeps the terminal's sudo ticket
        except OpError as e:
            self.notify(str(e), severity="error")
            return
        self.pending[oid] = intent or {}
        if intent:
            self.intent.update(intent)
        bar = self.query_one("#busy", Static)
        bar.update("⟳ Starting…  · c to cancel")
        bar.add_class("on")
        if self.snap:
            self.render_snap(self.snap)

    def _watch_ops(self) -> None:
        from .core import _op_busy
        bar = self.query_one("#busy", Static)
        b = _op_busy()
        if b:
            bar.update(f"⟳ {b.get('msg', 'Working…')}  · c to cancel")
            bar.add_class("on")
        changed = False
        for oid in list(self.pending):
            r = self.ctl.op_result(oid)
            if r and r.get("state") == "done":
                intent = self.pending.pop(oid)
                for k in intent:
                    if not any(k in i for i in self.pending.values()):
                        self.intent.pop(k, None)
                if not r.get("cancelled"):
                    self.notify(r["msg"], title="Done" if r["ok"] else "Failed",
                                severity="information" if r["ok"] else "error", timeout=6 if r["ok"] else 12)
                changed = True
        if not b and not self.pending:
            bar.remove_class("on")
        if changed:
            from . import config
            self.ctl.cfg = config.load()
            self.ctl.throne.cfg = self.ctl.cfg
            self.poll()

    def action_cancel(self) -> None:
        if self.ctl.cancel_op():
            self.intent.clear()
            self.query_one("#busy", Static).update("⟳ Cancelling… (Throne is put back up)")
            if self.snap:
                self.render_snap(self.snap)
        elif self.ctl.tailscale_cancel():
            self.query_one("#busy", Static).update("⟳ Cancelling…")
        else:
            self.notify("Nothing to cancel")

    @on(Switch.Changed, "#sw-lock")
    def lock_switch(self, e: Switch.Changed) -> None:
        self.action_toggle_lock(e.value)

    @on(Switch.Changed, "#sw-wifi")
    def wifi_switch(self, e: Switch.Changed) -> None:
        self.action_toggle_wifi(e.value)

    @on(Switch.Changed, "#sw-lan")
    def lan_switch(self, e: Switch.Changed) -> None:
        self.action_toggle_lan(e.value)

    @on(Switch.Changed, "#sw-ks")
    def ks_switch(self, e: Switch.Changed) -> None:
        self.action_toggle_killswitch(e.value)

    @on(Switch.Changed, "#sw-tok")
    def tok_switch(self, e: Switch.Changed) -> None:
        self.action_toggle_tokens(e.value)

    def action_toggle_tokens(self, want: bool | None = None) -> None:
        s = self.snap
        if not s:
            return self._reset_switches()
        on = self.intent.get("tok", bool(s.tokens.get("enabled")))
        want = (not on) if want is None else want
        if want == on:
            return
        self.run_op(self.ctl.tokens_on if want else self.ctl.tokens_off, sudo=False, intent={"tok": want})

    def action_tokens_mode(self) -> None:
        """Cycle auto → quality → balanced → saver → off."""
        from .tokens import MODES
        cur = (self.snap.tokens.get("mode") if self.snap else None) or "auto"
        nxt = MODES[(MODES.index(cur) + 1) % len(MODES)] if cur in MODES else "auto"
        self.run_op(self.ctl.tokens_mode, nxt, sudo=False)

    @on(Switch.Changed, "#sw-learn")
    def learn_switch(self, e: Switch.Changed) -> None:
        self.action_toggle_learn(e.value)

    def action_toggle_learn(self, want: bool | None = None) -> None:
        s = self.snap
        if not s:
            return self._reset_switches()
        on = self.intent.get("learn", bool(s.learn.get("enabled")))
        want = (not on) if want is None else want
        if want == on:
            return
        self.run_op(self.ctl.learn_on if want else self.ctl.learn_off, sudo=False, intent={"learn": want})

    def action_learn_mode(self) -> None:
        """Cycle on → frozen → off."""
        from .learn import MODES
        cur = (self.snap.learn.get("mode") if self.snap else None) or "on"
        nxt = MODES[(MODES.index(cur) + 1) % len(MODES)] if cur in MODES else "on"
        self.run_op(self.ctl.learn_mode, nxt, sudo=False)

    def _reset_switches(self) -> None:
        if self.snap:
            self.render_snap(self.snap)

    def action_help(self) -> None:
        self.push_screen(Help())

    def action_connect(self) -> None:
        s = self.snap
        if not s or not s.connect_label:
            return self.notify("Nothing to do: Claude is locked and live" if s and s.throne_installed else f"Throne was not found. Get it here: {helptext.LINKS['throne']}")
        if "lock" in self.intent:
            return
        if not s.profile:
            self.push_screen(ProfilePicker(self.ctl, -1), lambda pid: pid is not None and self.run_op(
                self.ctl.lock_on, intent={"lock": True}, kw={"pid": pid}))
            return
        self.run_op(self.ctl.lock_on, intent={"lock": True})

    def action_toggle_lock(self, want: bool | None = None) -> None:
        s = self.snap
        if not s:
            return self._reset_switches()
        on = self.intent.get("lock", s.lock_state != "off")
        want = (not on) if want is None else want
        if want == on and s.lock_state != "partial":
            return
        if want:
            self.run_op(self.ctl.lock_on, intent={"lock": True})
        else:
            def go(yes):
                if yes:
                    self.run_op(self.ctl.lock_off, intent={"lock": False})
                else:
                    self._reset_switches()
            self.push_screen(Confirm("Turn the Claude lock off?",
                                     f"Claude will use any route again, {system.HOSTS_NAME} is restored and the watchdog stops.",
                                     "Turn off", danger=True), go)

    def action_toggle_wifi(self, want: bool | None = None) -> None:
        self._toggle_link("wifi", want)

    def action_toggle_lan(self, want: bool | None = None) -> None:
        self._toggle_link("ethernet", want)

    def _toggle_link(self, kind: str, want: bool | None) -> None:
        s = self.snap
        if not s:
            return self._reset_switches()
        on = self.intent.get("link", s.link_kind if s.wifi_lock else None) == kind
        want = (not on) if want is None else want
        if want == on:
            return
        name = "Wi-Fi" if kind == "wifi" else "LAN"
        if want and not s.rule:
            self.notify("Turn the Claude lock on first", severity="warning")
            return self._reset_switches()
        if want and not s.first(kind):
            self.notify(f"No {name} card found", severity="warning")
            return self._reset_switches()
        if want:
            self.run_op(self.ctl.link_on, kind, intent={"link": kind})
        else:
            self.run_op(self.ctl.link_off, intent={"link": None})

    def action_toggle_killswitch(self, want: bool | None = None) -> None:
        s = self.snap
        if not s:
            return self._reset_switches()
        on = self.intent.get("ks", bool(s.killswitch))
        want = (not on) if want is None else want
        if want == on:
            return
        self.run_op(self.ctl.killswitch_on if want else self.ctl.killswitch_off, intent={"ks": want})

    def action_freeze(self) -> None:
        s = self.snap
        if not s:
            return
        if any(x.frozen for x in s.sessions):
            self.run_op(self.ctl.thaw_sessions, sudo=False)
        elif s.sessions:
            self.push_screen(Confirm("Freeze every Claude session?",
                                     "They stop on the spot and send nothing. Press f again to let them carry on.",
                                     "Freeze"), lambda yes: yes and self.run_op(self.ctl.freeze_sessions, sudo=False))
        else:
            self.notify("No Claude sessions running")

    def action_resume(self) -> None:
        self._interrupted("Resume a session (Claude is told to continue)", "▶ Resume all", self.ctl.resume_session, self.ctl.resume_all)

    def action_dismiss(self) -> None:
        self._interrupted("Dismiss a session (off this list; the conversation stays)", "✕ Dismiss all",
                          self.ctl.dismiss_session, self.ctl.dismiss_all)

    def _interrupted(self, title: str, every: str, one, all_) -> None:
        s = self.snap
        if not s:
            return
        rest = s.interrupted + [{"id": o.id, "label": o.label, "why": "died while working", "working": True,
                                 "killed": o.updated} for o in s.orphans]
        if not rest:
            self.notify("Nothing is interrupted")
            return
        items = [("all", Text(every, style="bold"))] if len(rest) > 1 else []
        for d in rest:
            t = Text()
            t.append(f"{d.get('label') or d['id'][:8]}", style="bold")
            t.append(f"   {'mid-task · ' if d.get('working') else ''}{d.get('why', '')} · {ago(d.get('killed', 0))}",
                     style="dim")
            items.append((d["id"], t))

        def picked(v):
            if v == "all":
                self.run_op(all_, sudo=False)
            elif v:
                self.run_op(one, v, sudo=False)
        self.push_screen(SessionPicker(title, items), picked)

    def action_phone(self) -> None:
        self.push_screen(PhonePair(self.ctl), lambda what: self.run_op(self.ctl.tailscale_on) if what == "tailscale" else None)

    def action_telegram(self) -> None:
        self.push_screen(TelegramSetup(self.ctl), lambda changed: changed and self.poll())

    def _prompt_pick(self, yes: bool) -> None:
        ps = self.snap.prompts if self.snap else []
        if not ps:
            self.notify("No session is waiting for an approval")
            return
        if len(ps) == 1:
            return self.run_op(self.ctl.answer_prompt, ps[0]["id"], yes, sudo=False)
        items = [(p["id"], Text(f"{p['label']}: {p['question'].splitlines()[-1][:90]}")) for p in ps]
        self.push_screen(SessionPicker("Approve which one?" if yes else "Deny which one?", items),
                         lambda v: v and self.run_op(self.ctl.answer_prompt, v, yes, sudo=False))

    def action_approve(self) -> None:
        self._prompt_pick(True)

    def action_deny(self) -> None:
        self._prompt_pick(False)

    def action_freeze_one(self) -> None:
        s = self.snap
        if not s or not s.sessions:
            self.notify("No Claude sessions running")
            return
        items = [(str(x.pid), Text(("❄ unfreeze  " if x.frozen else "freeze  ") + x.label)) for x in s.sessions]

        def picked(v):
            if not v:
                return
            x = next(y for y in s.sessions if str(y.pid) == v)
            self.run_op(self.ctl.thaw_session if x.frozen else self.ctl.freeze_session, x.pid, sudo=False)
        self.push_screen(SessionPicker("Freeze or unfreeze one session", items), picked)

    def action_kill_one(self) -> None:
        s = self.snap
        if not s or not s.sessions:
            self.notify("No Claude sessions running")
            return
        items = []
        for x in s.sessions:
            t = Text()
            t.append(x.label, style="bold")
            t.append(f"   {x.short_cwd} · {x.where} · PID {x.pid}", style="dim")
            items.append((str(x.pid), t))
        self.push_screen(SessionPicker("Kill one session (it stays resumable)", items),
                         lambda v: v and self.run_op(self.ctl.kill_session, int(v), sudo=False))

    def action_profile(self) -> None:
        if not self.snap:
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

    def action_best(self) -> None:
        if not self.snap or not self.snap.rule:
            return self.notify("The lock is off")
        self.push_screen(Confirm("Go to the healthiest profile?", "All profiles are measured first. If another one is better, Throne restarts for a few "
                                 "seconds; the watchdog holds fire meanwhile.", "Go"), lambda yes: yes and self.run_op(self.ctl.route_best))

    def action_smart(self) -> None:
        on = not self.ctl.cfg.smart_route
        self.ctl.cfg.smart_route = on
        self.run_op(self.ctl.set_option, sudo=False, kw={"smart_route": on})
        self.notify(f"{routes.TITLE}: {'on' if on else 'off'}")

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
                                 "They stop immediately. You can resume them later with R.", "Kill all", danger=True),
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
