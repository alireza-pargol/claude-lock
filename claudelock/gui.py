"""Claude Lock desktop app (GTK 4 + libadwaita)."""
from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import __version__  # noqa: E402
from . import config  # noqa: E402
from .config import CONFIG_FILE  # noqa: E402
from . import helptext, remote, review, routes, sessions, system, tailnet, tasks, usage  # noqa: E402
from . import traymenu  # noqa: E402
from .core import Controller, Snapshot, events  # noqa: E402
from .system import OpError  # noqa: E402

APP_ID = "io.github.alirezapargol.ClaudeLock"
POLL = 3  # seconds
POLL_HIDDEN = 15  # with the window closed and only the icon showing


def _code_stamp() -> float:
    """Newest change to Claude Lock's own code: tells a long-running window it was updated."""
    try:
        return max(f.stat().st_mtime for f in Path(__file__).parent.glob("*.py"))
    except (OSError, ValueError):
        return 0.0

CSS = """
.hero {
  border-radius: 22px;
  padding: 22px 22px 14px 22px;
  color: white;
  background-image: linear-gradient(135deg, #3d3846, #5e5c64);
  box-shadow: 0 6px 18px alpha(black, 0.18);
}
.hero.ok   { background-image: linear-gradient(135deg, #1a7f4b, #2ec27e); }
.hero.bad  { background-image: linear-gradient(135deg, #a51d2d, #e66100); }
.hero.warn { background-image: linear-gradient(135deg, #b5651d, #e5a50a); }
.hero.busy { background-image: linear-gradient(135deg, #1a5fb4, #3584e4); }
.hero .title-1 { font-weight: 800; }
.hero .sub { opacity: 0.92; }
.hero .connect { background: white; color: #1a5fb4; font-weight: 800; font-size: 1.12em; padding: 10px 26px; }
.hero .connect:hover { background: #eef4fc; }
.hero .chip {
  background: alpha(white, 0.18);
  border-radius: 99px;
  padding: 3px 11px;
  font-size: 0.86em;
  font-weight: 600;
}
.ring {
  border-radius: 99px;
  min-width: 68px; min-height: 68px;
  background: alpha(white, 0.18);
}
.hero.ok .ring { animation: breathe 2.6s ease-in-out infinite; }
.hero.bad .ring { animation: alarm 1.1s ease-in-out infinite; }
@keyframes breathe {
  0%   { box-shadow: 0 0 0 0 alpha(white, 0.45); }
  70%  { box-shadow: 0 0 0 14px alpha(white, 0); }
  100% { box-shadow: 0 0 0 0 alpha(white, 0); }
}
@keyframes alarm {
  0%   { background: alpha(white, 0.15); }
  50%  { background: alpha(white, 0.38); }
  100% { background: alpha(white, 0.15); }
}
.dot { border-radius: 99px; min-width: 10px; min-height: 10px; margin: 0 4px; }
.dot.ok   { background: #2ec27e; box-shadow: 0 0 6px alpha(#2ec27e, 0.7); }
.dot.bad  { background: #e01b24; box-shadow: 0 0 6px alpha(#e01b24, 0.7); }
.dot.warn { background: #e5a50a; }
.dot.off  { background: alpha(currentColor, 0.25); }
.dot.busy { background: #3584e4; box-shadow: 0 0 6px alpha(#3584e4, 0.7); }
.badge {
  border-radius: 6px; padding: 1px 7px; font-size: 0.8em; font-weight: 700;
  background: alpha(@accent_bg_color, 0.15); color: @accent_color;
}
.badge.green { background: alpha(#2ec27e, 0.16); color: #26a269; }
.event-time { font-feature-settings: "tnum"; }
.badge.blue { background: alpha(#3584e4, 0.16); color: #1c71d8; }
.badge.amber { background: alpha(#e5a50a, 0.18); color: #9c6e03; }
.badge.red { background: alpha(#e01b24, 0.16); color: #c01c28; }
.prompt { font-style: italic; opacity: 0.75; }
.stat { padding: 10px 12px; }
.stat .stat-value { font-size: 1.35em; font-weight: 800; font-feature-settings: "tnum"; }
.stat .stat-label { font-size: 0.82em; opacity: 0.65; }
.stat.ok .stat-value { color: #26a269; }
.stat.warn .stat-value { color: #c88800; }
.stat.bad .stat-value { color: #e01b24; }
.axis { font-size: 0.78em; opacity: 0.55; font-feature-settings: "tnum"; }
.help { font-weight: 800; opacity: 0.75; min-width: 26px; min-height: 26px; padding: 0; border: 1.5px solid alpha(currentColor, 0.45); }
.help:hover { opacity: 1; }
.legend-dot { border-radius: 99px; min-width: 8px; min-height: 8px; }
"""


def ago(t: float) -> str:
    d = max(0, time.time() - t)
    if d < 5:
        return "just now"
    if d < 60:
        return f"{int(d)} s ago"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    return time.strftime("%b %d", time.localtime(t))


def dot(level: str) -> Gtk.Widget:
    w = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
    w.add_css_class("dot")
    w.add_css_class(level)
    return w


class StatusRow(Adw.ActionRow):
    """A row with a colored live dot in front."""

    def __init__(self, title: str, icon: str):
        super().__init__(title=title)
        self.add_prefix(Gtk.Image(icon_name=icon))
        self._dot = dot("off")
        self.add_suffix(self._dot)
        self.set_subtitle_lines(2)

    def set(self, level: str, subtitle: str) -> None:
        for c in ("ok", "bad", "warn", "off", "busy"):
            self._dot.remove_css_class(c)
        self._dot.add_css_class(level)
        self.set_subtitle(GLib.markup_escape_text(subtitle))


class Sparkline(Gtk.DrawingArea):
    def __init__(self):
        super().__init__(content_height=34, hexpand=True)
        self.values: deque[float | None] = deque(maxlen=60)
        self.set_draw_func(self._draw)

    def push(self, v: float | None) -> None:
        self.values.append(v)
        self.queue_draw()

    def _draw(self, _a, cr, w, h):
        vals = list(self.values)
        good = [v for v in vals if v is not None]
        if len(vals) < 2 or not good:
            return
        hi = max(max(good) * 1.15, 300)
        step = w / (self.values.maxlen - 1)
        x0 = w - step * (len(vals) - 1)
        pts = [(x0 + i * step, None if v is None else h - 3 - (h - 6) * min(v, hi) / hi) for i, v in enumerate(vals)]
        # failed checks: red ticks
        cr.set_source_rgba(1, 0.85, 0.85, 0.9)
        for x, y in pts:
            if y is None:
                cr.rectangle(x - 1.5, 0, 3, h)
                cr.fill()
        # line + soft fill, broken at failures
        seg: list = []
        for p in pts + [(0, None)]:
            if p[1] is not None:
                seg.append(p)
                continue
            if len(seg) >= 2:
                cr.move_to(seg[0][0], h)
                for x, y in seg:
                    cr.line_to(x, y)
                cr.line_to(seg[-1][0], h)
                cr.close_path()
                cr.set_source_rgba(1, 1, 1, 0.16)
                cr.fill()
                cr.move_to(*seg[0])
                for x, y in seg[1:]:
                    cr.line_to(x, y)
                cr.set_source_rgba(1, 1, 1, 0.9)
                cr.set_line_width(2)
                cr.stroke()
            seg = []
        last = pts[-1]
        if last[1] is not None:
            cr.arc(last[0] - 2, last[1], 3.2, 0, 6.3)
            cr.set_source_rgba(1, 1, 1, 1)
            cr.fill()


def tok(n: int) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


def badge(text: str, color: str = "") -> Gtk.Label:
    b = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    b.add_css_class("badge")
    if color:
        b.add_css_class(color)
    return b


class UptimeChart(Gtk.DrawingArea):
    """24 hourly bars (height and color = uptime) with the median latency drawn over them."""

    def __init__(self):
        super().__init__(content_height=92, hexpand=True, has_tooltip=True)
        self.hours: list[dict] = []
        self.set_draw_func(self._draw)
        self.connect("query-tooltip", self._tip)

    def set(self, hours: list[dict]) -> None:
        self.hours = hours
        self.queue_draw()

    def _geom(self, w):
        n = len(self.hours) or 24
        gap = 4
        return n, gap, (w - gap * (n - 1)) / n

    def _draw(self, _a, cr, w, h):
        n, gap, bw = self._geom(w)
        fg = self.get_color()
        top, base = 6, h - 2
        # faint guide lines
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.08)
        for y in (top, (top + base) / 2):
            cr.rectangle(0, y, w, 1)
        cr.fill()
        for i, b in enumerate(self.hours):
            x = i * (bw + gap)
            up = b["up"]
            if up is None:
                cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.10)
                self._rr(cr, x, base - 4, bw, 4, 2)
                cr.fill()
                continue
            if up >= 0.99:
                cr.set_source_rgba(0.18, 0.76, 0.49, 0.85)
            elif up >= 0.9:
                cr.set_source_rgba(0.90, 0.65, 0.04, 0.9)
            else:
                cr.set_source_rgba(0.88, 0.11, 0.14, 0.9)
            bh = max(6, (base - top) * (0.12 + 0.88 * max(0.0, (up - 0.8) / 0.2)))
            self._rr(cr, x, base - bh, bw, bh, min(4, bw / 2))
            cr.fill()
        # latency line
        pts = [(i * (bw + gap) + bw / 2, b["ms"]) for i, b in enumerate(self.hours) if b.get("ms")]
        if pts:
            hi = max(max(v for _x, v in pts) * 1.2, 300)
            xy = [(x, base - (base - top) * min(v, hi) / hi) for x, v in pts]
            cr.set_source_rgba(0.21, 0.52, 0.89, 0.95)
            cr.set_line_width(2)
            cr.move_to(*xy[0])
            for p in xy[1:]:
                cr.line_to(*p)
            cr.stroke()
            for x, y in xy:
                cr.arc(x, y, 2.6, 0, 6.3)
                cr.fill()

    @staticmethod
    def _rr(cr, x, y, w, h, r):
        r = min(r, w / 2, h / 2)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -1.5708, 0)
        cr.line_to(x + w, y + h)
        cr.line_to(x, y + h)
        cr.arc(x + r, y + r, r, 3.1416, 4.7124)
        cr.close_path()

    def _tip(self, _w, x, _y, _kb, tip):
        if not self.hours:
            return False
        n, gap, bw = self._geom(self.get_width())
        i = min(n - 1, max(0, int(x // (bw + gap))))
        b = self.hours[i]
        t = time.strftime("%H:00", time.localtime(b["t"])) + "–" + time.strftime("%H:00", time.localtime(b["t"] + 3600))
        if b["up"] is None:
            tip.set_text(f"{t}  ·  no data")
        else:
            tip.set_text(f"{t}  ·  {100 * b['up']:.2f}% up" + (f"  ·  {round(b['ms'])} ms" if b.get("ms") else ""))
        return True


class DayBars(Gtk.DrawingArea):
    """Tokens per day, one bar each. Everything a bar says is in its tooltip too."""

    def __init__(self):
        super().__init__(content_height=92, hexpand=True, has_tooltip=True)
        self.days: list[str] = []
        self.values: list[int] = []
        self.set_draw_func(self._draw)
        self.connect("query-tooltip", self._tip)

    def set(self, days: list[str], values: list[int]) -> None:
        self.days, self.values = days, values
        self.queue_draw()

    def _draw(self, _a, cr, w, h):
        fg = self.get_color()
        top, base = 6, h - 2
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.08)
        for y in (top, (top + base) / 2):
            cr.rectangle(0, y, w, 1)
        cr.fill()
        if not self.values:
            return
        slot, hi = w / len(self.values), max(max(self.values), 1)
        bw = min(28, slot - 8)
        for i, v in enumerate(self.values):
            bh = max(3, (base - top) * v / hi)
            cr.set_source_rgba(*((0.21, 0.52, 0.89, 1) if v else (fg.red, fg.green, fg.blue, 0.10)))
            UptimeChart._rr(cr, slot * i + (slot - bw) / 2, base - bh, bw, bh, 4)
            cr.fill()

    def _tip(self, _w, x, _y, _kb, tip):
        if not self.values:
            return False
        i = min(len(self.values) - 1, max(0, int(x * len(self.values) // max(1, self.get_width()))))
        tip.set_text(f"{usage.day_name(self.days[i])}  ·  {usage.short(self.values[i])} tokens")
        return True


def stat_tile(label: str) -> tuple[Gtk.Widget, Gtk.Label]:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
    box.add_css_class("card")
    box.add_css_class("stat")
    v = Gtk.Label(label="—", xalign=0)
    v.add_css_class("stat-value")
    l = Gtk.Label(label=label, xalign=0)
    l.add_css_class("stat-label")
    box.append(v)
    box.append(l)
    return box, v


def open_link(win: Gtk.Widget, url: str) -> None:
    Gtk.UriLauncher(uri=url).launch(win.get_root(), None, None)


class HelpDialog(Adw.Dialog):
    """What a section is, what it shows, what its switches do."""

    def __init__(self, key: str):
        t = helptext.TOPICS[key]
        super().__init__(title=t["title"], content_width=460)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=8, margin_bottom=24, margin_start=20, margin_end=20)
        box.append(Gtk.Label(label=t["what"], wrap=True, xalign=0))
        if t["items"]:
            g = Adw.PreferencesGroup()
            for name, text in t["items"]:
                g.add(Adw.ActionRow(title=GLib.markup_escape_text(name), subtitle=GLib.markup_escape_text(text)))
            box.append(g)
        more = Gtk.Button(label="Read more in the guide", halign=Gtk.Align.CENTER)
        more.add_css_class("pill")
        more.connect("clicked", lambda b: open_link(b, helptext.doc_url(key)))
        box.append(more)
        tv.set_content(Gtk.ScrolledWindow(child=box, propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.set_child(tv)


def help_button(key: str) -> Gtk.Button:
    text = f"What is this? {helptext.TOPICS[key]['title']}"
    b = Gtk.Button(label="?", valign=Gtk.Align.CENTER, tooltip_text=text)
    b.update_property([Gtk.AccessibleProperty.LABEL], [text])
    b.add_css_class("flat")
    b.add_css_class("circular")
    b.add_css_class("help")
    b.connect("clicked", lambda b: HelpDialog(key).present(b))
    return b


def helped(g: Adw.PreferencesGroup, key: str, *suffix: Gtk.Widget) -> Adw.PreferencesGroup:
    """The group with its "?" at the right end of the title, after its own buttons."""
    box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
    for w in (*suffix, help_button(key)):
        box.append(w)
    g.set_header_suffix(box)
    return g


class ProfileDialog(Adw.Dialog):
    def __init__(self, ctl: Controller, current: int, on_pick):
        super().__init__(title="Choose a profile", content_width=460, content_height=620)
        self.on_pick = on_pick
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        tv.add_top_bar(hb)
        self.search = Gtk.SearchEntry(placeholder_text="Search profiles", hexpand=True)
        sbox = Gtk.Box(margin_start=12, margin_end=12, margin_bottom=6)
        sbox.append(self.search)
        tv.add_top_bar(sbox)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("boxed-list")
        self.rows = []
        for p in ctl.throne.profiles():
            row = Adw.ActionRow(title=GLib.markup_escape_text(p.name), activatable=True,
                                subtitle=GLib.markup_escape_text(f"{p.proto} · {p.core} · {p.server or '—'}" + (f" · {p.tested}" if p.tested else "")))
            row.profile = p
            if p.bound:
                b = Gtk.Label(label="Wi-Fi", valign=Gtk.Align.CENTER)
                b.add_css_class("badge")
                row.add_suffix(b)
            if p.id == current:
                row.add_suffix(Gtk.Image(icon_name="object-select-symbolic"))
                b = Gtk.Label(label="in use", valign=Gtk.Align.CENTER)
                b.add_css_class("badge")
                b.add_css_class("green")
                row.add_suffix(b)
            else:
                row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", self._picked)
            self.list.append(row)
            self.rows.append(row)
        self.list.set_header_func(self._header)
        self.list.set_filter_func(self._filter)
        self.search.connect("search-changed", lambda *_: (self.list.invalidate_filter(), self.list.invalidate_headers()))

        clamp = Adw.Clamp(maximum_size=520, margin_top=6, margin_bottom=18, margin_start=12, margin_end=12)
        clamp.set_child(self.list)
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(clamp)
        tv.set_content(sw)
        self.set_child(tv)

    def _filter(self, row) -> bool:
        q = self.search.get_text().strip().lower()
        p = row.profile
        return not q or q in f"{p.name} {p.group} {p.proto} {p.server} {p.id}".lower()

    def _header(self, row, before):
        g = row.profile.group
        if before is None or before.profile.group != g:
            lbl = Gtk.Label(label=g or "Ungrouped", xalign=0, margin_top=14, margin_bottom=6, margin_start=6)
            lbl.add_css_class("heading")
            lbl.add_css_class("dim-label")
            row.set_header(lbl)
        else:
            row.set_header(None)

    def _picked(self, row):
        self.close()
        self.on_pick(row.profile)


class Window(traymenu.Actions, Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title="Claude Lock", default_width=500,
                         default_height=int(os.environ.get("CLAUDE_LOCK_SHOT_H", 860)))
        self.ctl = Controller()
        self.snap: Snapshot | None = None
        self.updating = False
        self.pending: dict = {}        # background action id → the switch values it is bringing about
        self.session_ops: dict[str, tuple[int, str]] = {}   # action id → (pid, "Freezing…")
        self.sessions_busy = False
        self.intent: dict = {}         # what the user asked for while it runs (shown at once)
        self.opened = False            # the first status was seen
        self.watching = False
        self.last_poll = 0.0
        self.tray = None
        self.leaving = False

        self.toasts = Adw.ToastOverlay()
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        self.wtitle = Adw.WindowTitle(title="Claude Lock", subtitle="Starting…")
        hb.set_title_widget(self.wtitle)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh now")
        refresh.connect("clicked", lambda *_: self.poll_now())
        hb.pack_start(refresh)
        menu = Gio.Menu()
        menu.append("Restart Throne", "win.restart-throne")
        menu.append("Sync from Throne", "win.sync")
        menu.append("Check exit IP now", "win.exit")
        menu.append("Open config file", "win.config")
        menu.append("Watchdog log", "win.journal")
        menu.append("Quick start and guide", "win.guide")
        menu.append("About Claude Lock", "win.about")
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True))
        tv.add_top_bar(hb)

        self.banner = Adw.Banner(revealed=False, button_label="Cancel")
        self.banner.connect("button-clicked", self.cancel)
        tv.add_top_bar(self.banner)

        for name, cb in (("restart-throne", lambda *_: self.act(self.ctl.restart_throne)),
                         ("sync", lambda *_: self.act(self.ctl.sync)),
                         ("config", lambda *_: self.open_config()),
                         ("exit", lambda *_: self.act(self.ctl.check_exit_msg)),
                         ("journal", lambda *_: self.open_journal()),
                         ("guide", lambda *_: open_link(self, helptext.QUICK_START)),
                         ("about", lambda *_: self.about())):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22,
                       margin_top=12, margin_bottom=24, margin_start=14, margin_end=14)
        page.append(self.build_hero())
        page.append(self.build_protection())
        page.append(self.build_profile())
        page.append(self.build_sessions())
        page.append(self.build_live())
        page.append(self.build_smart())
        page.append(self.build_tokens())
        page.append(self.build_learn())
        page.append(self.build_stability())
        page.append(self.build_usage())
        page.append(self.build_phone())
        page.append(self.build_telegram())
        page.append(self.build_activity())

        clamp = Adw.Clamp(maximum_size=600)
        clamp.set_child(page)
        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(clamp)
        self.scroller = sw
        tv.set_content(sw)
        self.toasts.set_child(tv)
        self.set_content(self.toasts)

        self.code_stamp = _code_stamp()
        self.connect("close-request", self._closing)
        self.connect("notify::visible", lambda *_: self.poll_now())
        self.set_tray()
        self.poll_now()
        GLib.timeout_add_seconds(POLL, self._tick)
        GLib.timeout_add_seconds(1, self._clock)

    # ---------- layout ----------
    def build_hero(self) -> Gtk.Widget:
        self.hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.hero.add_css_class("hero")
        top = Gtk.Box(spacing=18)
        ring = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        ring.add_css_class("ring")
        self.hero_icon = Gtk.Image(icon_name="security-high-symbolic", pixel_size=34, hexpand=True,
                                   halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        ring.append(self.hero_icon)
        top.append(ring)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER, hexpand=True)
        self.hero_title = Gtk.Label(label="Checking…", xalign=0)
        self.hero_title.add_css_class("title-1")
        self.hero_sub = Gtk.Label(label="", xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.hero_sub.add_css_class("sub")
        texts.append(self.hero_title)
        texts.append(self.hero_sub)
        top.append(texts)
        self.hero_spin = Gtk.Spinner(valign=Gtk.Align.START)
        top.append(self.hero_spin)
        about = help_button("status")
        about.set_valign(Gtk.Align.START)
        top.append(about)
        self.hero.append(top)
        self.b_connect = Gtk.Button(label="Connect", visible=False, hexpand=True)
        self.b_connect.add_css_class("pill")
        self.b_connect.add_css_class("connect")
        self.b_connect.connect("clicked", lambda *_: self.connect_now())
        self.hero.append(self.b_connect)
        self.chips = Gtk.Box(spacing=6)
        self.hero.append(self.chips)
        self.spark = Sparkline()
        self.hero.append(self.spark)
        return self.hero

    def build_protection(self) -> Gtk.Widget:
        g = helped(Adw.PreferencesGroup(title="Protection"), "protection")
        self.sw_lock = Adw.SwitchRow(title="Claude lock",
                                     subtitle="Pin Claude to one Throne profile, block direct access, pause sessions when it drops")
        self.sw_lock.add_prefix(Gtk.Image(icon_name="system-lock-screen-symbolic"))
        self.sw_lock.connect("notify::active", self.on_lock)
        g.add(self.sw_lock)
        self.sw_wifi = Adw.SwitchRow(title="Wi-Fi only")
        self.sw_wifi.add_prefix(Gtk.Image(icon_name="network-wireless-symbolic"))
        self.sw_wifi.connect("notify::active", lambda sw, _p: self.on_link(sw, "wifi"))
        g.add(self.sw_wifi)
        self.sw_lan = Adw.SwitchRow(title="LAN only")
        self.sw_lan.add_prefix(Gtk.Image(icon_name="network-wired-symbolic"))
        self.sw_lan.connect("notify::active", lambda sw, _p: self.on_link(sw, "ethernet"))
        g.add(self.sw_lan)
        self.sw_ks = Adw.SwitchRow(title="Kernel kill-switch")
        self.sw_ks.add_prefix(Gtk.Image(icon_name="security-medium-symbolic"))
        self.sw_ks.connect("notify::active", self.on_ks)
        g.add(self.sw_ks)
        self.sw_auto = Adw.SwitchRow(title="Connect automatically",
                                     subtitle="Starts Throne when it is not running, while the lock is on")
        self.sw_auto.add_prefix(Gtk.Image(icon_name="media-playback-start-symbolic"))
        self.sw_auto.connect("notify::active", lambda sw, _p: self.set_opt(auto_connect=sw.get_active()))
        g.add(self.sw_auto)
        self.sw_tray = Adw.SwitchRow(title="Icon beside the clock",
                                     subtitle="Colored by state, with Connect. Closing the window keeps the app there")
        self.sw_tray.add_prefix(Gtk.Image(icon_name="view-pin-symbolic"))
        self.sw_tray.connect("notify::active", lambda sw, _p: self.on_tray(sw.get_active()))
        g.add(self.sw_tray)
        return g

    def build_sessions(self) -> Gtk.Widget:
        self.g_sessions = Adw.PreferencesGroup(title="Claude sessions")
        self.b_freeze = Gtk.Button(label="Freeze all", valign=Gtk.Align.CENTER)
        self.b_freeze.add_css_class("flat")
        self.b_freeze.connect("clicked", lambda *_: self.toggle_freeze())
        kill = Gtk.Button(label="Kill all", valign=Gtk.Align.CENTER)
        kill.add_css_class("flat")
        kill.add_css_class("error")
        kill.connect("clicked", lambda *_: self.confirm_kill())
        helped(self.g_sessions, "sessions", self.b_freeze, kill)
        self.session_rows: list = []
        self.session_key = None
        self.g_interrupted = Adw.PreferencesGroup(title="Interrupted",
                                                  description="Killed or crashed while working. Resume reopens the "
                                                              "conversation in a terminal and tells Claude to carry on.")
        self.b_resume_all = Gtk.Button(label="Resume all", valign=Gtk.Align.CENTER)
        self.b_resume_all.add_css_class("flat")
        self.b_resume_all.connect("clicked", lambda *_: self.act(self.ctl.resume_all))
        self.b_dismiss_all = Gtk.Button(label="Dismiss all", valign=Gtk.Align.CENTER)
        self.b_dismiss_all.add_css_class("flat")
        self.b_dismiss_all.connect("clicked", lambda *_: self.confirm_dismiss())
        helped(self.g_interrupted, "interrupted", self.b_dismiss_all, self.b_resume_all)
        self.int_rows: list = []
        self.int_key = None
        self.g_prompts = Adw.PreferencesGroup(
            title="Waiting for your approval",
            description="A session asks before it goes on. Answer here, on the phone or in Telegram.")
        helped(self.g_prompts, "approvals")
        self.g_prompts.set_visible(False)
        self.prompt_rows: list = []
        self.prompt_key = None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22)
        box.append(self.g_prompts)
        box.append(self.g_sessions)
        box.append(self.g_interrupted)
        return box

    def build_smart(self) -> Gtk.Widget:
        g = helped(Adw.PreferencesGroup(title="When the route drops"), "drop")
        self.row_drop = Adw.ComboRow(title="Action", model=Gtk.StringList.new(
            ["Freeze, then continue", "Kill, then reopen"]))
        self.row_drop.add_prefix(Gtk.Image(icon_name="media-playback-pause-symbolic"))
        self.row_drop.connect("notify::selected", self.on_drop_mode)
        g.add(self.row_drop)
        self.row_fmax = Adw.SpinRow.new_with_range(1, 120, 1)
        self.row_fmax.set_title("Kill after frozen for (minutes)")
        self.row_fmax.set_subtitle("Then the sessions working on a task reopen when the route is back")
        self.row_fmax.connect("notify::value", self.on_fmax)
        g.add(self.row_fmax)
        self.sw_resume = Adw.SwitchRow(title="Auto-resume", subtitle="Reopen sessions that were killed in the middle "
                                                                     "of a task and tell Claude to continue")
        self.sw_resume.add_prefix(Gtk.Image(icon_name="media-playlist-repeat-symbolic"))
        self.sw_resume.connect("notify::active", lambda sw, _p: self.set_opt(auto_resume=sw.get_active()))
        g.add(self.sw_resume)
        self.sw_smart = Adw.SwitchRow(title=routes.TITLE, subtitle=routes.HELP)
        self.sw_smart.add_prefix(Gtk.Image(icon_name="starred-symbolic"))
        self.sw_smart.connect("notify::active", lambda sw, _p: self.set_opt(smart_route=sw.get_active()))
        g.add(self.sw_smart)
        self.r_best = Adw.ActionRow(visible=False, title_lines=2, subtitle_lines=3)
        go = Gtk.Button(label="Switch", valign=Gtk.Align.CENTER)
        go.add_css_class("suggested-action")
        go.connect("clicked", lambda *_: self.act(self.ctl.set_profile, self.best["id"]))
        self.best: dict = {}
        self.r_best.add_suffix(go)
        g.add(self.r_best)
        self.r_failover = Adw.ExpanderRow(title="Backup profiles",
                                          subtitle="Tried in order when the pinned profile stays down")
        self.r_failover.add_prefix(Gtk.Image(icon_name="network-vpn-symbolic"))
        best = Gtk.Button(label="Suggest", valign=Gtk.Align.CENTER,
                          tooltip_text="The fastest ones in Throne's last test, same country first")
        best.add_css_class("flat")
        best.connect("clicked", lambda *_: self.act(self.ctl.backups_auto))
        self.r_failover.add_suffix(best)
        add = Gtk.Button(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Add a backup profile")
        add.add_css_class("flat")
        add.connect("clicked", lambda *_: self.add_failover())
        self.r_failover.add_suffix(add)
        self.fo_rows: list = []
        self.fo_key = None
        g.add(self.r_failover)
        self.sw_report = Adw.SwitchRow(title="Daily report")
        self.sw_report.add_prefix(Gtk.Image(icon_name="x-office-calendar-symbolic"))
        self.sw_report.connect("notify::active", lambda sw, _p: self.set_opt(daily_report=sw.get_active()))
        g.add(self.sw_report)
        return g

    def build_tokens(self) -> Gtk.Widget:
        from .tokens import MODES
        g = Adw.PreferencesGroup(title="Token saver", description="A mod for Claude Code in the terminal, the desktop "
                                                                  "app's Code tab and VS Code: rarely used tools load on "
                                                                  "demand, long conversations compact between tasks")
        helped(g, "tokens")
        self.sw_tok = Adw.SwitchRow(title="Token saver")
        self.sw_tok.add_prefix(Gtk.Image(icon_name="power-profile-power-saver-symbolic"))
        self.sw_tok.connect("notify::active", self.on_tokens)
        g.add(self.sw_tok)
        self.row_tmode = Adw.ComboRow(title="Mode", model=Gtk.StringList.new([m.capitalize() for m in MODES]))
        self.row_tmode.add_prefix(Gtk.Image(icon_name="speedometer-symbolic"))
        self.row_tmode.connect("notify::selected", self.on_tokens_mode)
        g.add(self.row_tmode)
        self.r_tok = Adw.ActionRow(title="Usage")
        self.r_tok.add_prefix(Gtk.Image(icon_name="utilities-system-monitor-symbolic"))
        g.add(self.r_tok)
        return g

    def render_tokens(self, s: Snapshot):
        from .tokens import MODE_HELP, MODES
        tk = s.tokens or {}
        on = self.intent.get("tok", bool(tk.get("enabled")))
        self.sw_tok.set_active(on)
        self.sw_tok.set_subtitle(("On · new sessions load it, running ones after /reload-plugins" if on else
                                  f"Off · {', '.join(tk['others'])} is on instead" if tk.get("others") else "Off"))
        mode = self.intent.get("tmode", tk.get("mode") or "auto")
        self.row_tmode.set_selected(MODES.index(mode) if mode in MODES else 0)
        self.row_tmode.set_subtitle(MODE_HELP.get(mode, "") + (f" · now {tk['profile']}" if mode == "auto"
                                                              and tk.get("profile") else ""))
        if not on:
            self.r_tok.set_visible(False)
            return
        bits = []
        if tk.get("fresh") and (tk.get("five_hour") is not None or tk.get("seven_day") is not None):
            bits.append(f"5-hour {round(tk.get('five_hour') or 0)}% · weekly {round(tk.get('seven_day') or 0)}%")
        if tk.get("requests"):
            bits.append(f"saving ~{tk['saved']}% · mean context {tok(tk['mean'])}"
                        + (f" (before {tok(tk['baseline'])})" if tk.get("baseline") else "")
                        + f" · {tk['compactions']} compactions")
        self.r_tok.set_subtitle(" · ".join(bits) or "Shows up after the first answer in a new session")
        self.r_tok.set_visible(True)

    def on_tokens(self, sw, _p):
        if self.updating or not self.snap:
            return
        want = sw.get_active()
        if want == self.intent.get("tok", bool(self.snap.tokens.get("enabled"))):
            return
        self.act(self.ctl.tokens_on if want else self.ctl.tokens_off, intent={"tok": want})

    def on_tokens_mode(self, row, _p):
        from .tokens import MODES
        if self.updating or not self.snap:
            return
        mode = MODES[row.get_selected()]
        if mode != self.intent.get("tmode", self.snap.tokens.get("mode") or "auto"):
            self.act(self.ctl.tokens_mode, mode, intent={"tmode": mode})

    def build_learn(self) -> Gtk.Widget:
        from .learn import MODES
        g = Adw.PreferencesGroup(title="Learning", description="A mod for Claude Code: it learns your corrections and "
                                                               "preferences from each session and opens every new "
                                                               "conversation with them")
        helped(g, "learn")
        self.sw_learn = Adw.SwitchRow(title="Learning")
        self.sw_learn.add_prefix(Gtk.Image(icon_name="emblem-favorite-symbolic"))
        self.sw_learn.connect("notify::active", self.on_learn)
        g.add(self.sw_learn)
        self.row_lmode = Adw.ComboRow(title="Mode", model=Gtk.StringList.new([m.capitalize() for m in MODES]))
        self.row_lmode.add_prefix(Gtk.Image(icon_name="speedometer-symbolic"))
        self.row_lmode.connect("notify::selected", self.on_learn_mode)
        g.add(self.row_lmode)
        self.r_learn = Adw.ActionRow(title="What it learned")
        self.r_learn.add_prefix(Gtk.Image(icon_name="dialog-information-symbolic"))
        forget = Gtk.Button(label="Forget everything", valign=Gtk.Align.CENTER)
        forget.add_css_class("flat")
        forget.add_css_class("error")
        forget.connect("clicked", lambda _b: self.confirm_learn_reset())
        self.r_learn.add_suffix(forget)
        g.add(self.r_learn)
        return g

    def render_learn(self, s: Snapshot):
        from .learn import MODE_HELP, MODES
        ln = s.learn or {}
        on = self.intent.get("learn", bool(ln.get("enabled")))
        self.sw_learn.set_active(on)
        self.sw_learn.set_subtitle(("On · new sessions load it, running ones after /reload-plugins" if on else
                                    f"Off · {', '.join(ln['others'])} is on instead" if ln.get("others") else "Off"))
        mode = self.intent.get("lmode", ln.get("mode") or "on")
        self.row_lmode.set_selected(MODES.index(mode) if mode in MODES else 0)
        self.row_lmode.set_subtitle(MODE_HELP.get(mode, ""))
        self.row_lmode.set_visible(on)
        self.r_learn.set_visible(on)
        if not on:
            return
        bits = [f"{ln.get('in_use', 0)} rules in use" + (f", {ln['waiting']} waiting" if ln.get("waiting") else "")]
        if ln.get("sessions"):
            bits.append(f"from {ln['sessions']} sessions")
        t = ln.get("trend")
        if t:
            bits.append(f"corrections per 10 messages {t.get('first')} → {t.get('lately')}")
        top = [r["text"] for r in (ln.get("rules") or []) if r.get("inUse")][:3]
        text = " · ".join(bits) + ("\n" + "\n".join(f"• {x}" for x in top) if top else
                                  "\nNothing yet: corrections, stops and what you ask Claude to remember turn into rules")
        self.r_learn.set_subtitle(GLib.markup_escape_text(text))

    def on_learn(self, sw, _p):
        if self.updating or not self.snap:
            return
        want = sw.get_active()
        if want == self.intent.get("learn", bool(self.snap.learn.get("enabled"))):
            return
        self.act(self.ctl.learn_on if want else self.ctl.learn_off, intent={"learn": want})

    def on_learn_mode(self, row, _p):
        from .learn import MODES
        if self.updating or not self.snap:
            return
        mode = MODES[row.get_selected()]
        if mode != self.intent.get("lmode", self.snap.learn.get("mode") or "on"):
            self.act(self.ctl.learn_mode, mode, intent={"lmode": mode})

    def confirm_learn_reset(self):
        dlg = Adw.AlertDialog(heading="Forget everything it learned?",
                              body="Every rule goes, including the ones you set. Running sessions drop them at their "
                                   "next message. This cannot be undone.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("forget", "Forget")
        dlg.set_response_appearance("forget", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.connect("response", lambda _d, r: r == "forget" and self.act(self.ctl.learn_reset))
        dlg.present(self)

    def build_stability(self) -> Gtk.Widget:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22)
        self.g_stab = helped(Adw.PreferencesGroup(title="Stability", description="Last 24 hours"), "stability")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        tiles = Gtk.Box(spacing=8, homogeneous=True)
        self.st_tiles = {}
        for key, label in (("up", "Uptime"), ("med", "Median latency"), ("p95", "p95 latency"), ("drops", "Drops")):
            box, val = stat_tile(label)
            self.st_tiles[key] = (box, val)
            tiles.append(box)
        inner.append(tiles)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=0)
        card.add_css_class("card")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                       margin_top=12, margin_bottom=10, margin_start=14, margin_end=14)
        legend = Gtk.Box(spacing=14)
        for color, text in (("#2ec27e", "uptime per hour"), ("#3584e4", "latency")):
            item = Gtk.Box(spacing=6)
            d = Gtk.Box(valign=Gtk.Align.CENTER)
            d.add_css_class("legend-dot")
            prov = Gtk.CssProvider()
            prov.load_from_string(f"box {{ background: {color}; }}")
            d.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            item.append(d)
            lb = Gtk.Label(label=text)
            lb.add_css_class("axis")
            item.append(lb)
            legend.append(item)
        body.append(legend)
        self.chart = UptimeChart()
        body.append(self.chart)
        axis = Gtk.Box()
        for text, align, exp in (("24 h ago", Gtk.Align.START, True), ("12 h", Gtk.Align.CENTER, True),
                                 ("now", Gtk.Align.END, True)):
            lb = Gtk.Label(label=text, halign=align, hexpand=exp)
            lb.add_css_class("axis")
            axis.append(lb)
        body.append(axis)
        card.append(body)
        inner.append(card)
        self.g_stab.add(inner)
        outer.append(self.g_stab)

        self.g_profiles = helped(
            Adw.PreferencesGroup(title="Profiles", description="Uptime of each profile Claude used"), "profiles")
        self.g_profiles.set_visible(False)
        outer.append(self.g_profiles)
        self.stab_rows: list = []
        self.stab_at = 0.0
        return outer

    def build_usage(self) -> Gtk.Widget:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.g_usage = helped(Adw.PreferencesGroup(title="Token use", description="Counting…"), "usage")
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("card")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                       margin_top=12, margin_bottom=10, margin_start=14, margin_end=14)
        self.day_bars = DayBars()
        body.append(self.day_bars)
        self.day_axis = Gtk.Box(homogeneous=True)
        body.append(self.day_axis)
        card.append(body)
        self.g_usage.add(card)
        outer.append(self.g_usage)
        self.g_projects = Adw.PreferencesGroup(visible=False)
        outer.append(self.g_projects)
        self.usage_rows: list = []
        self.usage_at, self.usage_shown = 0.0, None
        return outer

    def _load_usage(self):
        try:
            u = usage.report()
        except Exception as e:
            u = {"error": str(e)}
        GLib.idle_add(self._show_usage, u)

    def _show_usage(self, u):
        if u == self.usage_shown:
            return False
        self.usage_shown = u
        self.g_usage.set_description(GLib.markup_escape_text(usage.summary(u)))
        if "error" in u:
            return False
        self.day_bars.set(u["days"], u["daily"])
        while (c := self.day_axis.get_first_child()) is not None:
            self.day_axis.remove(c)
        for d in u["days"]:
            lb = Gtk.Label(label=usage.day_name(d, brief=True))
            lb.add_css_class("axis")
            self.day_axis.append(lb)
        for r in self.usage_rows:
            self.g_projects.remove(r)
        self.usage_rows = []
        self.g_projects.set_visible(bool(u["projects"]))
        for x in u["projects"][:6]:
            r = Adw.ActionRow(title=GLib.markup_escape_text(x["name"]), tooltip_text=x["path"],
                              subtitle=f"{usage.short(x['cached'])} more read from the cache")
            r.add_prefix(Gtk.Image(icon_name="folder-symbolic"))
            r.add_suffix(badge(usage.short(x["used"]), "blue"))
            self.g_projects.add(r)
            self.usage_rows.append(r)
        return False

    def build_phone(self) -> Gtk.Widget:
        self.g_phone = Adw.PreferencesGroup(title="Phone",
                                            description="Watch and control this lock from the Claude Lock app on your "
                                                        "phone. Direct and encrypted: no cloud, no website.")
        helped(self.g_phone, "phone")
        self.sw_phone = Adw.SwitchRow(title="Phone access")
        self.sw_phone.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
        self.sw_phone.connect("notify::active", self.on_phone)
        self.g_phone.add(self.sw_phone)
        self.r_pair = Adw.ActionRow(title="Pair a phone", subtitle="Shows a QR code to scan with the app",
                                    activatable=True)
        self.r_pair.add_prefix(Gtk.Image(icon_name="list-add-symbolic"))
        self.r_pair.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        self.r_pair.connect("activated", lambda *_: self.pair_dialog())
        self.g_phone.add(self.r_pair)
        self.sw_control = Adw.SwitchRow(title=remote.TITLE, subtitle=remote.HELP)
        self.sw_control.add_prefix(Gtk.Image(icon_name="utilities-terminal-symbolic"))
        self.sw_control.connect("notify::active", lambda sw, _p: self.updating or self.act(
            self.ctl.phone_control, sw.get_active(), intent={"control": sw.get_active()}))
        self.g_phone.add(self.sw_control)
        self.r_tail = Adw.ActionRow(title=tailnet.TITLE, subtitle=tailnet.HELP, activatable=True)
        self.r_tail.add_prefix(Gtk.Image(icon_name="network-vpn-symbolic"))
        self.b_tail = badge("…")
        self.b_tail.set_visible(False)
        self.r_tail.add_suffix(self.b_tail)
        self.r_tail.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        self.r_tail.connect("activated", lambda *_: self.tailscale_dialog())
        self.g_phone.add(self.r_tail)
        self.tail_at = 0.0
        self.r_tasks = Adw.ActionRow(title=tasks.TITLE, subtitle=tasks.HELP, activatable=True)
        self.r_tasks.add_prefix(Gtk.Image(icon_name="folder-symbolic"))
        self.r_tasks.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        self.r_tasks.connect("activated", lambda *_: self.tasks_dialog())
        self.g_phone.add(self.r_tasks)
        self.dev_rows: list = []
        self.dev_key = None
        return self.g_phone

    def render_phone(self):
        threading.Thread(target=lambda: GLib.idle_add(self._show_phone, self.ctl.phone_status()), daemon=True).start()

    def render_tailscale(self, then=None):
        """Asks Tailscale itself, so not with every refresh of the window."""
        self.tail_at = time.monotonic()

        def work():
            d = self.ctl.tailscale_status()
            GLib.idle_add(self._show_tailscale, d)
            if then:
                GLib.idle_add(then, d)
        threading.Thread(target=work, daemon=True).start()

    def _show_tailscale(self, d):
        self.r_tail.set_subtitle(GLib.markup_escape_text(d["busy"] or d["summary"]))
        self.b_tail.set_visible(d["state"] == "on")
        self.b_tail.set_label("ready" if d["ready"] else "connected")
        self.b_tail.set_css_classes(["badge", "green" if d["ready"] else "blue"])
        return False

    def render_tasks(self, then=None):
        def work():
            try:
                d = self.ctl.tasks_status()
            except (OSError, OpError):
                return
            GLib.idle_add(lambda: self.r_tasks.set_subtitle(GLib.markup_escape_text(tasks.summary(d))) and False)
            if then:
                GLib.idle_add(then, d)
        threading.Thread(target=work, daemon=True).start()

    def tasks_dialog(self):
        dlg = Adw.Dialog(title=tasks.TITLE, content_width=520, content_height=640)
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage()
        g_line = Adw.PreferencesGroup(title="Tasks", description="Given on the phone: Sessions → Task for a project")
        halt = Gtk.Button(label="Stop all", valign=Gtk.Align.CENTER, visible=False)
        halt.add_css_class("destructive-action")
        halt.connect("clicked", lambda *_: (halt.set_sensitive(False), self.act(self.ctl.tasks_stop)))
        rest = Gtk.Button(label="Pause", valign=Gtk.Align.CENTER, visible=False)
        rest.connect("clicked", lambda *_: (rest.set_sensitive(False), self.act(self.ctl.tasks_pause, not have["paused"])))
        helped(g_line, "tasks", rest, halt)
        g_dirs = Adw.PreferencesGroup(title="Look for projects in", description="The folders you trust in Claude Code are always searched. "
                                      "A project outside them has to be trusted once: start Claude there")
        add = Gtk.Button(label="Add folder", valign=Gtk.Align.CENTER)
        add.connect("clicked", lambda *_: pick())
        g_dirs.set_header_suffix(add)
        page.add(g_line)
        page.add(g_dirs)
        tv.set_content(page)
        dlg.set_child(tv)
        have = {"key": None, "rows": [], "open": True, "paused": False}

        def pick():
            def chosen(fd, res):
                try:
                    f = fd.select_folder_finish(res)
                except GLib.Error:                     # closed without choosing
                    return
                if f and f.get_path():
                    self.act(self.ctl.projects_add, f.get_path())
            Gtk.FileDialog(title="A folder with projects in it").select_folder(self, None, chosen)

        def show(d):
            if not have["open"]:
                return False
            have["paused"] = d["paused"]
            rest.set_visible(d["on"] and (d["paused"] or any(t["state"] == "waiting" for t in d["tasks"])))
            rest.set_label("Go on" if d["paused"] else "Pause")
            halt.set_visible(any(t["state"] == "running" for t in d["tasks"]))
            rest.set_sensitive(True)
            halt.set_sensitive(True)
            key = (d["on"], d["dirs"], [(t["id"], t["now"], t["why"], t["note"], t["review"]) for t in d["tasks"]])
            if have["key"] == key:
                return False
            have["key"] = key
            for g, r in have["rows"]:
                g.remove(r)
            have["rows"] = []

            def put(g, title, sub="", *suffix):
                r = Adw.ActionRow(title=GLib.markup_escape_text(title), subtitle=GLib.markup_escape_text(sub), title_lines=2, subtitle_lines=2)
                for w in suffix:
                    r.add_suffix(w)
                g.add(r)
                have["rows"].append((g, r))
                return r
            for t in d["tasks"][:12]:
                word, tint = tasks.badge(t)
                r = put(g_line, t["title"], f"{t['name']} · {t['why'] or t['note'] or t['branch'] or t['text']}".splitlines()[0], badge(word, tint))
                if t["review"]:
                    r.set_activatable(True)
                    r.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
                    r.connect("activated", lambda _r, t=t: self.review_dialog(t))
            if not d["tasks"]:
                put(g_line, "No task", "" if d["on"] else f"Switch on “{remote.TITLE}” first")
            for x in d["dirs"]:
                b = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="No longer search here")
                b.add_css_class("flat")
                b.connect("clicked", lambda _b, x=x: self.act(self.ctl.projects_remove, x))
                put(g_dirs, os.path.basename(x) or x, x, b)
            if not d["dirs"]:
                put(g_dirs, "No other folder", f"{d['found']} project{'s' if d['found'] != 1 else ''} found")
            return False

        def refresh():
            if have["open"]:
                self.render_tasks(show)
            return have["open"]

        dlg.connect("closed", lambda *_: have.update(open=False))
        dlg.present(self)
        refresh()
        GLib.timeout_add_seconds(2, refresh)

    def review_dialog(self, t: dict):
        """What a finished task did, and your judgement."""
        def work():
            try:
                d, err = self.ctl.task_review(t["id"]), ""
            except (OSError, OpError) as e:
                d, err = None, str(e)
            GLib.idle_add(show, d, err)

        def show(d, err):
            if not d:
                self.toast(f"✗ {err}")
                return False
            dlg = Adw.AlertDialog(heading=t["title"], body="\n".join(review.lines(d)))
            dlg.add_response("close", "Close")
            say = Gtk.Entry(placeholder_text="What should be different? (to send it back)")
            if d["review"] == "open":
                dlg.set_extra_child(say)
                dlg.add_response("reject", "Reject")
                dlg.add_response("back", "Send back")
                dlg.add_response("accept", "Accept and merge" if d["own"] else "Accept")
                dlg.set_response_appearance("reject", Adw.ResponseAppearance.DESTRUCTIVE)
                dlg.set_response_appearance("accept", Adw.ResponseAppearance.SUGGESTED)
                dlg.set_response_enabled("accept", not d["why"])
                dlg.set_response_enabled("back", False)
                say.connect("changed", lambda e: dlg.set_response_enabled("back", bool(e.get_text().strip())))
            else:
                dlg.add_response("reopen", "Take it back")
                dlg.set_response_enabled("reopen", not d["undo"])
            dlg.set_close_response("close")

            def answer(_d, r):
                if r == "accept":
                    self.act(self.ctl.task_accept, t["id"], d["head"], d["into"])
                elif r == "back":
                    self.act(self.ctl.task_back, t["id"], say.get_text())
                elif r in ("reject", "reopen"):
                    self.act(getattr(self.ctl, f"task_{r}"), t["id"])
            dlg.connect("response", answer)
            dlg.present(self)
            return False
        threading.Thread(target=work, daemon=True).start()

    def tailscale_dialog(self):
        dlg = Adw.Dialog(title=tailnet.TITLE, content_width=480, content_height=720)   # the steps arrive later: it would open too small
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        hb.pack_start(help_button("tailscale"))
        tv.add_top_bar(hb)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=8, margin_bottom=24, margin_start=20, margin_end=20)
        info = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, label="Checking…")
        box.append(info)
        group = Adw.PreferencesGroup()
        box.append(group)
        go = Gtk.Button(label="Set up", halign=Gtk.Align.CENTER, visible=False)
        go.add_css_class("suggested-action")
        go.add_css_class("pill")
        go.connect("clicked", lambda *_: start())
        box.append(go)
        off = Gtk.Button(label="Stop sending the phone through this computer", halign=Gtk.Align.CENTER, visible=False)
        off.add_css_class("flat")
        off.connect("clicked", lambda *_: (off.set_sensitive(False), self.act(self.ctl.tailscale_off)))
        box.append(off)
        tv.set_content(Gtk.ScrolledWindow(child=box, propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        dlg.set_child(tv)
        have = {"key": None, "rows": [], "open": True, "busy": False}

        def start():
            if have["busy"]:
                self.ctl.tailscale_cancel()
            else:
                self.act(self.ctl.tailscale_on)
            go.set_sensitive(False)
            GLib.timeout_add(700, lambda: refresh() and False)

        def show(d):
            if not have["open"]:
                return False
            have["busy"] = bool(d["busy"])
            info.set_label(d["busy"] or d["summary"])
            go.set_visible(bool(d["button"] or d["busy"]))
            go.set_label("Cancel" if d["busy"] else d["button"] or "Set up")
            go.set_sensitive(True)
            off.set_visible(d["offered"] and not d["busy"])
            off.set_sensitive(True)
            if have["key"] != d["steps"]:
                have["key"] = d["steps"]
                for r in have["rows"]:
                    group.remove(r)
                have["rows"] = []
                for s in d["steps"]:
                    r = Adw.ActionRow(title=GLib.markup_escape_text(s["title"]), subtitle=GLib.markup_escape_text(s["text"]))
                    icon = Gtk.Image(icon_name="object-select-symbolic" if s["done"] else "content-loading-symbolic",
                                     tooltip_text="Done" if s["done"] else "Still to do")
                    icon.add_css_class("success" if s["done"] else "dim-label")
                    r.add_prefix(icon)
                    if s["url"] and s["key"] != "install":
                        b = Gtk.Button(label="Open", valign=Gtk.Align.CENTER)
                        b.connect("clicked", lambda _b, u=s["url"]: Gtk.UriLauncher(uri=u).launch(self, None, None))
                        r.add_suffix(b)
                    group.add(r)
                    have["rows"].append(r)
            return False

        def refresh():
            if have["open"]:
                self.render_tailscale(show)
            return have["open"]                        # the ticks set themselves while the browser is in front

        dlg.connect("closed", lambda *_: have.update(open=False))
        dlg.present(self)
        refresh()
        GLib.timeout_add_seconds(3, refresh)

    def _show_phone(self, d):
        if time.monotonic() - self.tail_at > 60:
            self.render_tailscale()
        self.render_tasks()
        self.updating = True
        try:
            self.sw_phone.set_active(d["enabled"])
            self.sw_control.set_active(self.intent.get("control", d["control"]["on"]))
        finally:
            self.updating = False
        self.sw_control.set_subtitle(remote.MISSING if d["control"]["on"] and not d["control"]["ready"] else remote.HELP)
        self.sw_phone.set_subtitle(
            (f"Running · port {d['port']} · {', '.join(d['addresses'])}" if d["running"] else
             "On, but the service is not running") if d["enabled"] else "Off: nothing listens for the phone")
        key = [(x["id"], int(x["last_seen"] // 60)) for x in d["devices"]]
        if key == self.dev_key:
            return False
        self.dev_key = key
        for r in self.dev_rows:
            self.g_phone.remove(r)
        self.dev_rows = []
        for x in d["devices"]:
            seen = f"last seen {ago(x['last_seen'])}" + (f" from {x['last_ip']}" if x.get("last_ip") else "") \
                if x["last_seen"] else "not connected yet"
            r = Adw.ActionRow(title=GLib.markup_escape_text(x["name"]),
                              subtitle=GLib.markup_escape_text(f"Paired {ago(x['created'])} · {seen}"))
            r.add_prefix(Gtk.Image(icon_name="smartphone-symbolic"))
            b = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Remove this phone")
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, i=x["id"]: self.act(self.ctl.phone_unpair, i))
            r.add_suffix(b)
            self.g_phone.add(r)
            self.dev_rows.append(r)
        return False

    def on_phone(self, sw, _p):
        if self.updating:
            return
        self.act(self.ctl.phone_enable, sw.get_active())

    def pair_dialog(self):
        dlg = Adw.Dialog(title="Pair a phone", content_width=420)
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        hb.pack_start(help_button("pair"))
        tv.add_top_bar(hb)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_top=12, margin_bottom=24,
                      margin_start=24, margin_end=24)
        grp = Adw.PreferencesGroup()
        name = Adw.EntryRow(title="Name of the phone", text="My phone")
        grp.add(name)
        box.append(grp)
        go = Gtk.Button(label="Show QR code", halign=Gtk.Align.CENTER)
        go.add_css_class("suggested-action")
        go.add_css_class("pill")
        box.append(go)
        pic = Gtk.Picture(visible=False, can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)
        pic.set_size_request(300, 300)
        box.append(pic)
        hint = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, visible=False)
        hint.add_css_class("dim-label")
        box.append(hint)
        tv.set_content(box)
        dlg.set_child(tv)

        def make(*_):
            go.set_sensitive(False)

            def work():
                try:
                    from .api import qr_png
                    d = self.ctl.phone_pair(name.get_text())
                    png = qr_png(d["uri"])
                    GLib.idle_add(show, d, png, None)
                except Exception as e:
                    GLib.idle_add(show, None, None, str(e))
            threading.Thread(target=work, daemon=True).start()

        def show(d, png, err):
            if err:
                go.set_sensitive(True)
                self.toast(f"✗ {err}")
                return False
            go.set_visible(False)
            grp.set_sensitive(False)
            pic.set_paintable(Gdk.Texture.new_from_bytes(GLib.Bytes.new(png)))
            pic.set_visible(True)
            hint.set_label("Open Claude Lock on the phone → Pair → scan this.\n"
                           f"It reaches this computer at {', '.join(d['hosts'])}, port {d['port']}.\n"
                           "The code works once per phone; close this window when done.")
            hint.set_visible(True)
            self.dev_key = None
            self.render_phone()
            return False
        go.connect("clicked", make)
        name.connect("entry-activated", make)
        dlg.present(self)

    def build_telegram(self) -> Gtk.Widget:
        g = Adw.PreferencesGroup(title="Telegram",
                                 description="Your own bot: alerts on your phone and /cl commands. "
                                             "Create one with @BotFather; the bot stays yours for anything else.")
        self.tg_badge = badge("not set up")
        helped(g, "telegram", self.tg_badge)

        self.r_bot = Adw.ExpanderRow(title="Bot", subtitle="Not set up")
        self.r_bot.add_prefix(Gtk.Image(icon_name="mail-send-symbolic"))
        self.e_token = Adw.PasswordEntryRow(title="Bot token (from @BotFather)")
        chk = Gtk.Button(label="Check", valign=Gtk.Align.CENTER)
        chk.add_css_class("flat")
        chk.connect("clicked", lambda *_: self.tg_check())
        self.e_token.add_suffix(chk)
        self.r_bot.add_row(self.e_token)
        self.e_chats = Adw.EntryRow(title="Chat IDs (comma separated)")
        det = Gtk.Button(label="Detect", valign=Gtk.Align.CENTER,
                         tooltip_text="Send /start to your bot from Telegram, then press this")
        det.add_css_class("flat")
        det.connect("clicked", lambda *_: self.tg_detect())
        self.e_chats.add_suffix(det)
        self.r_bot.add_row(self.e_chats)
        self.e_tgproxy = Adw.EntryRow(title="Proxy for Telegram (optional, e.g. http://127.0.0.1:2080)")
        self.r_bot.add_row(self.e_tgproxy)
        self.e_forward = Adw.EntryRow(title="Command for other messages (optional, gets $TG_TEXT, $TG_CHAT)")
        self.r_bot.add_row(self.e_forward)
        btns = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_top=8, margin_bottom=8, margin_end=12)
        self.b_tg_forget = Gtk.Button(label="Remove")
        self.b_tg_forget.add_css_class("flat")
        self.b_tg_forget.add_css_class("error")
        self.b_tg_forget.connect("clicked", lambda *_: self.act(self.ctl.telegram_forget))
        self.b_tg_test = Gtk.Button(label="Send test")
        self.b_tg_test.connect("clicked", lambda *_: self.act(self.ctl.telegram_test))
        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        save.connect("clicked", lambda *_: self.tg_save())
        for b in (self.b_tg_forget, self.b_tg_test, save):
            btns.append(b)
        self.r_bot.add_row(btns)
        g.add(self.r_bot)

        self.sw_tg = Adw.SwitchRow(title="Alerts", subtitle="Drops, freezes, kills, resumes, failovers, exit country")
        self.sw_tg.add_prefix(Gtk.Image(icon_name="preferences-system-notifications-symbolic"))
        self.sw_tg.connect("notify::active", lambda sw, _p: self.tg_switch(alerts=sw.get_active()))
        g.add(self.sw_tg)
        self.sw_tglisten = Adw.SwitchRow(title="Answer /cl commands",
                                         subtitle="Only one program can read a bot's messages: leave this off if "
                                                  "another one does, and let it call 'claude-lock tg'")
        self.sw_tglisten.add_prefix(Gtk.Image(icon_name="utilities-terminal-symbolic"))
        self.sw_tglisten.connect("notify::active", lambda sw, _p: self.tg_switch(listen=sw.get_active()))
        g.add(self.sw_tglisten)
        self.tg_key = None
        return g

    def build_profile(self) -> Gtk.Widget:
        g = helped(Adw.PreferencesGroup(title="Profile"), "profile")
        self.row_profile = Adw.ActionRow(title="—", activatable=True)
        self.row_profile.add_prefix(Gtk.Image(icon_name="network-vpn-symbolic"))
        self.prof_badges = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self.row_profile.add_suffix(self.prof_badges)
        change = Gtk.Button(label="Change", valign=Gtk.Align.CENTER)
        change.connect("clicked", lambda *_: self.pick_profile())
        self.row_profile.add_suffix(change)
        self.row_profile.connect("activated", lambda *_: self.pick_profile())
        g.add(self.row_profile)
        self.row_sync = Adw.ActionRow(title="Sync from Throne",
                                      subtitle="Picked a profile in Throne's own window? Adopt it here")
        self.row_sync.add_prefix(Gtk.Image(icon_name="emblem-synchronizing-symbolic"))
        b = Gtk.Button(icon_name="emblem-synchronizing-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Sync")
        b.add_css_class("flat")
        b.connect("clicked", lambda *_: self.act(self.ctl.sync))
        self.row_sync.add_suffix(b)
        g.add(self.row_sync)
        return g

    def build_live(self) -> Gtk.Widget:
        g = helped(Adw.PreferencesGroup(title="Live"), "live")
        self.r_proxy = StatusRow("Proxy", "network-transmit-receive-symbolic")
        self.r_traffic = StatusRow("Claude traffic", "mail-send-receive-symbolic")
        self.r_lan = StatusRow("LAN", "network-wired-symbolic")
        self.r_wifi = StatusRow("Wi-Fi", "network-wireless-signal-excellent-symbolic")
        self.r_throne = StatusRow("Throne", "applications-system-symbolic")
        self.r_watchdog = StatusRow("Watchdog", "security-high-symbolic")
        self.r_exit = StatusRow("Exit", "mark-location-symbolic")
        self.r_ks = StatusRow("Kill-switch", "security-medium-symbolic")
        for r in (self.r_proxy, self.r_traffic, self.r_exit, self.r_ks, self.r_lan, self.r_wifi, self.r_throne,
                  self.r_watchdog):
            g.add(r)
        return g

    def build_activity(self) -> Gtk.Widget:
        self.g_activity = helped(Adw.PreferencesGroup(title="Activity"), "activity")
        self.activity_rows: list = []
        return self.g_activity

    # ---------- polling ----------
    def poll_now(self):
        self.last_poll = time.time()
        threading.Thread(target=self._poll, daemon=True).start()

    # ---------- the icon beside the clock ----------
    def set_tray(self):
        want = self.ctl.cfg.tray and not os.environ.get("CLAUDE_LOCK_SHOT")
        if want and not self.tray:
            try:
                from .tray import Tray
                self.tray = Tray(self.front, self.tray_pick, self._tray_shown, self.tray_opened)
            except Exception as e:                  # no session bus, no pycairo: a window like any other
                print(f"no icon beside the clock: {e}", file=sys.stderr)
        elif not want and self.tray:
            self.tray.close()
            self.tray = None
        self.render_tray()

    def render_tray(self):
        if self.tray:
            self.tray.set(*traymenu.menu(self.snap, self.ctl.cfg, bool(self.intent.get("lock"))))

    def tray_opened(self):
        if time.time() - self.last_poll > 3:        # what it shows may be as old as POLL_HIDDEN
            self.poll_now()

    def _tray_shown(self, on: bool):
        if not on and not self.get_visible():       # nothing left to click on: do not become invisible
            self.present()

    def front(self):
        self.present()

    def leave(self):
        self.leaving = True
        self.close()

    def _closing(self, *_):
        if self.leaving or not (self.tray and self.tray.shown):
            if self.tray:
                self.tray.close()
                self.tray = None
            return False
        self.set_visible(False)
        hint = config.STATE_DIR / "tray-hint"
        if not hint.exists():
            hint.parent.mkdir(parents=True, exist_ok=True)
            hint.touch()
            system.notify("Claude Lock is still here", "Its icon is beside the clock: Quit is in its menu. "
                          "Protection → Icon beside the clock turns this off.", urgent=False)
        return True

    def _tick(self):
        if _code_stamp() != self.code_stamp and not self.pending:
            # Claude Lock was updated under us: an old window would misread what the new code does
            # (e.g. a cgroup-frozen session shown as working). Start again on the new code.
            os.environ["CLAUDE_LOCK_HIDDEN"] = "" if self.get_visible() else "1"
            os.execv(sys.executable, [sys.executable, *sys.argv])
        if self.get_visible() or self.pending or time.time() - self.last_poll > POLL_HIDDEN:
            self.poll_now()
        return True

    def refresh_sessions(self):
        """Re-read only the sessions (milliseconds, no network) and redraw: freeze, thaw, busy/idle
        show up at once instead of waiting for the next full status check."""
        if self.sessions_busy or not self.snap:
            return
        self.sessions_busy = True

        def work():
            try:
                live, fz = sessions.live(), sessions.frozen_state()
            except Exception:
                live = None
            GLib.idle_add(done, live, fz if live is not None else None)

        def done(live, fz):
            self.sessions_busy = False
            if live is not None and self.snap:
                self.render(dataclasses.replace(self.snap, sessions=live, frozen=fz))
            return False
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            s = self.ctl.snapshot()
        except Exception as e:      # keep the UI alive whatever happens
            GLib.idle_add(self.toast, f"Status failed: {e}")
            return
        GLib.idle_add(self.show_poll, s)

    def show_poll(self, s: Snapshot):
        self.render(s)
        self.connect_on_open(s)
        return False

    def _clock(self):
        if self.snap:
            self.wtitle.set_subtitle(f"Updated {ago(self.snap.at)}")
        if self.get_visible():
            self.refresh_sessions()
        return True

    # ---------- rendering ----------
    def render(self, s: Snapshot):
        self.snap = s
        self.updating = True
        try:
            self._render(s)
        finally:
            self.updating = False
        self.render_tray()
        return False

    def _render(self, s: Snapshot):
        level, title, detail = s.health
        for c in ("ok", "bad", "warn", "busy", "off"):
            self.hero.remove_css_class(c)
        self.hero.add_css_class(level)
        self.hero_icon.set_from_icon_name({
            "ok": "security-high-symbolic", "bad": "dialog-error-symbolic", "warn": "dialog-warning-symbolic",
            "busy": "emblem-synchronizing-symbolic", "off": "security-low-symbolic"}[level])
        self.hero_title.set_label(title)
        prof = s.profile
        sub = detail or (f"Claude goes through {prof.name}" if prof else "")
        self.hero_sub.set_label(sub)
        self.hero_spin.set_spinning(level == "busy")
        self.hero_spin.set_visible(level == "busy")

        todo = s.connect_label if s.throne_installed else helptext.GET_THRONE
        self.b_connect.set_visible(bool(todo))
        self.b_connect.set_sensitive("lock" not in self.intent)
        self.b_connect.set_label("Connecting…" if self.intent.get("lock") else todo)

        while (c := self.chips.get_first_child()) is not None:
            self.chips.remove(c)
        chips = []
        if s.proxy:
            chips.append(f"● {s.proxy.ms:.0f} ms" if s.proxy.ok else "● proxy down")
        if s.wifi_lock:
            w = s.wifi
            chips.append(f"Wi-Fi · {w.name}" if w and w.connected else "Wi-Fi offline")
        d = s.link(s.default_iface)
        if d:
            chips.append(("LAN" if d.kind == "ethernet" else "Wi-Fi") + " for the rest")
        if s.sessions:
            chips.append(f"{len(s.sessions)} session{'s' if len(s.sessions) != 1 else ''}")
        for t in chips:
            l = Gtk.Label(label=t, ellipsize=Pango.EllipsizeMode.END, max_width_chars=22)
            l.add_css_class("chip")
            self.chips.append(l)
        self.spark.push(s.proxy.ms if s.proxy and s.proxy.ok else None)

        # protection
        it = self.intent
        lock_on = it.get("lock", s.lock_state != "off")
        self.sw_lock.set_active(lock_on)
        self.sw_lock.set_sensitive(s.throne_installed)
        link = it.get("link", s.link_kind if s.wifi_lock else None)
        if s.lock_state == "partial":
            self.sw_lock.set_subtitle("⚠ Partly on. Repair puts the missing parts back")
        else:
            self.sw_lock.set_subtitle("Pin Claude to one Throne profile, block direct access, pause sessions when it drops")
        for sw, kind, idle in ((self.sw_wifi, "wifi", "Claude over Wi-Fi, the LAN for downloads and video"),
                               (self.sw_lan, "ethernet", "Claude on the cable, everything else over Wi-Fi")):
            name = "Wi-Fi" if kind == "wifi" else "LAN"
            mine = link == kind
            sw.set_active(mine)
            sw.set_sensitive((lock_on or mine) and bool(s.first(kind)))
            if mine:
                w = s.wifi
                other = s.link(s.default_iface)
                o = ("LAN" if other.kind == "ethernet" else "Wi-Fi") if other and other.iface != s.wifi_lock \
                    else f"{name} too"
                sw.set_subtitle(f"Claude → {name} ({w.name if w and w.connected else 'not connected'})  ·  "
                                f"everything else → {o}")
            elif not s.first(kind):
                sw.set_subtitle(f"No {name} card")
            elif not s.rule:
                sw.set_subtitle("Turn the Claude lock on first")
            else:
                sw.set_subtitle(idle)
        self.sw_ks.set_active(it.get("ks", bool(s.killswitch)))
        self.sw_ks.set_subtitle("On: the kernel rejects any packet that tries to reach Anthropic directly"
                                if s.killswitch else "⚠ Missing. Switch it on again to repair"
                                if s.ks_wanted and s.killswitch is False else
                                "nftables rule that blocks leaks even if an app ignores the proxy")
        cfg = self.ctl.cfg
        self.row_drop.set_selected(0 if cfg.on_drop != "kill" else 1)
        self.row_fmax.set_value(max(1, cfg.freeze_max // 60))
        self.row_fmax.set_visible(cfg.on_drop != "kill")
        self.sw_resume.set_active(cfg.auto_resume)
        self.sw_smart.set_active(cfg.smart_route)
        self.best = routes.brief(cfg)["suggest"] or {}
        if self.best and s.profile and s.profile.id != self.best["from"]:
            self.best = {}
        self.r_best.set_visible(bool(self.best))
        if self.best:
            self.r_best.set_title(GLib.markup_escape_text(f"{self.best['drops']} drops within an hour. Better: {self.best['name']}"))
            self.r_best.set_subtitle(GLib.markup_escape_text(self.best["text"]))
        self.sw_auto.set_active(cfg.auto_connect)
        self.sw_tray.set_active(cfg.tray)
        self.sw_report.set_active(cfg.daily_report)
        self.sw_report.set_subtitle(f"Uptime, drops and latency every day at {cfg.daily_report_hour}:00, here and in Telegram")
        self.render_tokens(s)
        self.render_learn(s)
        self.render_telegram(s)
        if time.time() - getattr(self, "phone_at", 0) > 15:
            self.phone_at = time.time()
            self.render_phone()
        self.render_failover()

        # profile
        if prof:
            self.row_profile.set_title(GLib.markup_escape_text(prof.name))
            self.row_profile.set_subtitle(GLib.markup_escape_text(
                f"#{prof.id} · {prof.group} · {prof.server}" + (f":{prof.port}" if prof.port else "")))
        while (c := self.prof_badges.get_first_child()) is not None:
            self.prof_badges.remove(c)
        if prof:
            for t in (prof.proto, prof.core):
                b = Gtk.Label(label=t)
                b.add_css_class("badge")
                self.prof_badges.append(b)
        if s.wifi_lock and not s.wifi_bound_ok:
            self.row_sync.set_subtitle(f"⚠ The {s.link_name} binding is not on this profile. Sync to fix it")
        else:
            self.row_sync.set_subtitle("Picked a profile in Throne's own window? Adopt it here")
        self.row_sync.set_sensitive(s.rule)

        # live
        if s.proxy is None:
            self.r_proxy.set("off", "Checking…")
        elif s.proxy.ok:
            self.r_proxy.set("ok", f"Live · {s.proxy.ms:.0f} ms to {self.ctl.cfg.check_url.split('/')[2]}")
        else:
            self.r_proxy.set("bad", f"Down · {s.proxy.error}")

        total = sum(s.claude_conns.values())
        if not total:
            self.r_traffic.set("off", "No open connections to the Claude server right now")
        else:
            parts = ", ".join(f"{n} via {k or 'default route'}" for k, n in s.claude_conns.items())
            if s.wifi_lock:
                good = set(s.claude_conns) == {s.wifi_lock}
                self.r_traffic.set("ok" if good else "warn",
                                   f"{parts}  ·  {f'verified: {s.link_name} only' if good else f'not all on {s.link_name} yet'}")
            else:
                self.r_traffic.set("ok", parts)
        if s.direct:
            self.r_traffic.set("bad", f"{s.direct} connection(s) reach Anthropic without the proxy!")
        ex = s.exit or {}
        if ex.get("ip"):
            self.r_exit.set("bad" if ex.get("bad") else "ok",
                            f"{ex.get('country')} · {ex.get('ip')} · Cloudflare {ex.get('colo')} · {ago(ex.get('at', 0))}"
                            + ("  ·  BLOCKED REGION" if ex.get("bad") else ""))
        else:
            self.r_exit.set("off", "Not checked yet (menu → Check exit IP now)")
        self.r_ks.set("ok" if s.killswitch else "warn" if s.ks_wanted and s.killswitch is False else "off",
                      "Active: direct packets to Anthropic rejected" if s.killswitch else
                      "Cannot tell right now" if s.killswitch is None else "Not loaded")

        for row, kind in ((self.r_lan, "ethernet"), (self.r_wifi, "wifi")):
            l = next((x for x in s.links if x.kind == kind), None)
            if not l:
                row.set("off", "No device")
                continue
            if not l.connected:
                row.set("off", f"Disconnected · {l.iface}")
                continue
            bits = [l.name]
            if l.signal is not None:
                bits.append(f"{l.signal}%")
            bits.append(l.ip)
            if l.iface == s.default_iface:
                bits.append("default route")
            if s.wifi_lock == l.iface:
                bits.append("carries Claude")
            row.set("ok", " · ".join(bits))
        if not s.throne_installed:
            self.r_throne.set("off", "Not installed")
        else:
            self.r_throne.set("ok" if s.throne_running else "bad",
                              ("Running" if s.throne_running else "Stopped") + f" · route profile {s.route_profile}")
        self.r_watchdog.set(*s.watchdog_view(self.ctl.cfg.interval))

        self.render_prompts(s)
        self.render_sessions(s)
        if time.time() - self.stab_at > 60:
            self.stab_at = time.time()
            threading.Thread(target=self._load_stability, daemon=True).start()
        if time.time() - self.usage_at > 60:
            self.usage_at = time.time()
            threading.Thread(target=self._load_usage, daemon=True).start()

        # activity
        for r in self.activity_rows:
            self.g_activity.remove(r)
        self.activity_rows = []
        icons = {"down": "dialog-error-symbolic", "kill": "process-stop-symbolic", "up": "emblem-ok-symbolic",
                 "freeze": "media-playback-pause-symbolic", "resume": "media-playback-start-symbolic",
                 "failover": "network-vpn-symbolic", "exit": "mark-location-symbolic", "link": "network-wired-symbolic",
                 "telegram": "mail-send-symbolic", "phone": "phone-symbolic",
                 "prompt": "dialog-question-symbolic",
                 "lock": "system-lock-screen-symbolic", "unlock": "changes-allow-symbolic",
                 "wifi": "network-wireless-symbolic", "profile": "network-vpn-symbolic",
                 "sync": "emblem-synchronizing-symbolic", "throne": "view-refresh-symbolic",
                 "report": "x-office-calendar-symbolic"}
        evs = events(8)
        if not evs:
            r = Adw.ActionRow(title="Nothing yet", subtitle="Actions and watchdog alerts show up here")
            self.g_activity.add(r)
            self.activity_rows.append(r)
        for e in evs:
            r = Adw.ActionRow(title=GLib.markup_escape_text(e["msg"]), title_lines=2)
            r.add_prefix(Gtk.Image(icon_name=icons.get(e["kind"], "dialog-information-symbolic")))
            t = Gtk.Label(label=ago(e["t"]), tooltip_text=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["t"])))
            t.add_css_class("dim-label")
            t.add_css_class("event-time")
            r.add_suffix(t)
            self.g_activity.add(r)
            self.activity_rows.append(r)

        if s.busy and not self.pending:              # started from another window, the TUI or the phone
            self.banner.set_title(GLib.markup_escape_text(f"{s.busy.get('msg', 'Working')} (from elsewhere)"))
            self.banner.set_revealed(True)
        elif not self.pending:
            self.banner.set_revealed(False)

    def render_prompts(self, s: Snapshot):
        key = [p["key"] for p in s.prompts]
        self.g_prompts.set_visible(bool(s.prompts))
        if key == self.prompt_key:
            return
        self.prompt_key = key
        for r in self.prompt_rows:
            self.g_prompts.remove(r)
        self.prompt_rows = []
        for p in s.prompts:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12, margin_bottom=12,
                           margin_start=14, margin_end=14)
            t = Gtk.Label(label=p["label"], xalign=0)
            t.add_css_class("heading")
            card.append(t)
            q = Gtk.Label(label=p["question"], xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True)
            q.add_css_class("monospace")
            card.append(q)
            if p.get("options"):
                o = Gtk.Label(label="Approve = " + p["options"][0], xalign=0, wrap=True)
                o.add_css_class("dim-label")
                card.append(o)
            btns = Gtk.Box(spacing=8, halign=Gtk.Align.END)
            no = Gtk.Button(label="Deny")
            no.add_css_class("destructive-action")
            no.connect("clicked", lambda _b, k=p["id"]: self.act(self.ctl.answer_prompt, k, False))
            yes = Gtk.Button(label="Approve")
            yes.add_css_class("suggested-action")
            yes.connect("clicked", lambda _b, k=p["id"]: self.act(self.ctl.answer_prompt, k, True))
            btns.append(no)
            btns.append(yes)
            card.append(btns)
            frame = Gtk.Frame()
            frame.add_css_class("card")
            frame.set_child(card)
            self.g_prompts.add(frame)
            self.prompt_rows.append(frame)

    def render_sessions(self, s: Snapshot):
        doing = {pid: what for pid, what in self.session_ops.values()}
        key = [(x.pid, x.status, x.frozen, x.label, x.context, x.last_prompt, doing.get(x.pid)) for x in s.sessions]
        frozen = any(x.frozen for x in s.sessions)
        self.b_freeze.set_label("Unfreeze all" if frozen else "Freeze all")
        self.b_freeze.set_sensitive(bool(s.sessions))
        n = len(s.sessions)
        self.g_sessions.set_description(f"{n} running" if n else "None running")
        if key != self.session_key:
            self.session_key = key
            for r in self.session_rows:
                self.g_sessions.remove(r)
            self.session_rows = []
            for x in s.sessions:
                r = Adw.ExpanderRow(title=GLib.markup_escape_text(x.label),
                                    subtitle=GLib.markup_escape_text(f"{x.short_cwd} · {x.where}"))
                r.add_prefix(Gtk.Image(icon_name="utilities-terminal-symbolic" if x.where == "terminal"
                                       else "text-editor-symbolic"))
                r.add_suffix(badge(doing[x.pid].lower().rstrip("…") + "…", "blue") if x.pid in doing
                             else badge("frozen", "blue") if x.frozen else badge("working", "amber")
                             if x.status == "busy" else badge("idle", "green") if x.status == "idle" else badge("?"))
                det = [("Folder", x.short_cwd), ("Where", f"{x.where} · PID {x.pid}"),
                       ("Session", x.id or "—"), ("Started", ago(x.started) if x.started else "—")]
                if x.model:
                    det.append(("Model", x.model))
                if x.context:
                    det.append(("Context", f"{tok(x.context)} tokens now · {tok(x.tokens_out)} written so far"))
                for k, v in det:
                    rr = Adw.ActionRow(title=k, subtitle=GLib.markup_escape_text(v))
                    rr.add_css_class("property")
                    r.add_row(rr)
                if x.last_prompt:
                    rr = Adw.ActionRow(title="Last prompt", subtitle=GLib.markup_escape_text(x.last_prompt),
                                       subtitle_lines=3)
                    rr.add_css_class("property")
                    r.add_row(rr)
                acts = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_top=6, margin_bottom=6, margin_end=12)
                fz = Gtk.Button(label=doing.get(x.pid) or ("Unfreeze" if x.frozen else "Freeze"))
                fz.set_sensitive(x.pid not in doing)
                fz.connect("clicked", lambda _b, pid=x.pid, f=x.frozen: self.session_act(
                    self.ctl.thaw_session if f else self.ctl.freeze_session, pid,
                    "Unfreezing…" if f else "Freezing…"))
                acts.append(fz)
                op = Gtk.Button(label="Open folder")
                op.connect("clicked", lambda _b, c=x.cwd: Gio.AppInfo.launch_default_for_uri(
                    Gio.File.new_for_path(c).get_uri(), None))
                kl = Gtk.Button(label="Kill")
                kl.add_css_class("destructive-action")
                kl.connect("clicked", lambda _b, pid=x.pid: self.session_act(self.ctl.kill_session, pid, "Killing…"))
                acts.append(op)
                acts.append(kl)
                r.add_row(acts)
                self.g_sessions.add(r)
                self.session_rows.append(r)

        rest = s.interrupted + [{"id": o.id, "label": o.label, "cwd": o.cwd, "why": "died while working",
                                 "killed": o.updated, "working": True} for o in s.orphans]
        ikey = [(d["id"], d.get("killed")) for d in rest]
        self.g_interrupted.set_visible(bool(rest))
        self.b_resume_all.set_visible(len(rest) > 1)
        self.b_dismiss_all.set_visible(len(rest) > 1)
        if ikey != self.int_key:
            self.int_key = ikey
            for r in self.int_rows:
                self.g_interrupted.remove(r)
            self.int_rows = []
            for d in rest:
                sub = f"{d.get('cwd', '').replace(os.path.expanduser('~'), '~', 1)} · {d.get('why', '')} · {ago(d.get('killed', 0))}"
                r = Adw.ActionRow(title=GLib.markup_escape_text(d.get("label") or d["id"][:8]),
                                  subtitle=GLib.markup_escape_text(sub))
                r.add_prefix(Gtk.Image(icon_name="media-playback-pause-symbolic"))
                if d.get("working"):
                    r.add_suffix(badge("mid-task", "amber"))
                if d.get("auto"):
                    r.add_suffix(badge("auto", "blue"))
                x = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.CENTER,
                               tooltip_text="Dismiss: off this list, the conversation stays")
                x.add_css_class("flat")
                x.connect("clicked", lambda _b, sid=d["id"]: self.act(self.ctl.dismiss_session, sid))
                r.add_suffix(x)
                b = Gtk.Button(label="Resume", valign=Gtk.Align.CENTER)
                b.add_css_class("suggested-action")
                b.connect("clicked", lambda _b, sid=d["id"]: self.act(self.ctl.resume_session, sid))
                r.add_suffix(b)
                self.g_interrupted.add(r)
                self.int_rows.append(r)

    def render_failover(self):
        cfg = self.ctl.cfg
        key = (tuple(cfg.failover_profiles), cfg.failover_after)
        if key == self.fo_key:
            return
        self.fo_key = key
        for r in self.fo_rows:
            self.r_failover.remove(r)
        self.fo_rows = []
        names = {p.id: p for p in self.ctl.throne.profiles()}
        lst = cfg.failover_profiles
        self.r_failover.set_subtitle(f"{len(lst)} backup(s), switch after {cfg.failover_after} s down" if lst
                                     else "None. Add profiles to try when the pinned one stays down")
        for i, pid in enumerate(lst):
            p = names.get(pid)
            r = Adw.ActionRow(title=GLib.markup_escape_text(f"{i + 1}. {p.name if p else pid}"),
                              subtitle=GLib.markup_escape_text(f"{p.proto} · {p.server}" if p else "missing in Throne"))
            b = Gtk.Button(icon_name="list-remove-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Remove")
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, pid=pid: self.set_opt(
                failover_profiles=[x for x in self.ctl.cfg.failover_profiles if x != pid]))
            r.add_suffix(b)
            self.r_failover.add_row(r)
            self.fo_rows.append(r)

    def _load_stability(self):
        h = self.ctl.history(24)
        hours = self.ctl.hourly(h, 24)
        per = self.ctl.per_profile(h) if h else []
        drops = sum(1 for e in events(500) if e["kind"] == "down" and time.time() - e["t"] < 86400)
        GLib.idle_add(self._show_stability, h, hours, per, drops)

    def _tile(self, key: str, text: str, level: str = "") -> None:
        box, val = self.st_tiles[key]
        val.set_label(text)
        for c in ("ok", "warn", "bad"):
            box.remove_css_class(c)
        if level:
            box.add_css_class(level)

    def _show_stability(self, h, hours, per, drops):
        self.chart.set(hours)
        for r in self.stab_rows:
            self.g_profiles.remove(r)
        self.stab_rows = []
        if not h:
            self.g_stab.set_description("No history yet: the watchdog records one line per minute")
            for k in self.st_tiles:
                self._tile(k, "—")
            self.g_profiles.set_visible(False)
            return False
        ok = sum(d["ok"] for d in h)
        fail = sum(d["fail"] for d in h)
        up = ok / max(1, ok + fail)
        ms = sorted(d["ms"] for d in h if d.get("ms"))
        covered = sum(1 for b in hours if b["up"] is not None)
        self.g_stab.set_description(f"Last 24 hours · {covered} h with data · hover a bar for details")
        self._tile("up", f"{100 * up:.2f}%" if up < 1 else "100%", "ok" if up >= 0.99 else "warn" if up >= 0.9 else "bad")
        if ms:
            self._tile("med", f"{ms[len(ms) // 2]} ms")
            p95 = ms[min(len(ms) - 1, int(len(ms) * .95))]
            self._tile("p95", f"{p95} ms", "ok" if p95 < 1000 else "warn" if p95 < 2500 else "bad")
        self._tile("drops", str(drops), "ok" if not drops else "warn" if drops < 3 else "bad")
        self.g_profiles.set_visible(bool(per))
        cur = self.snap.profile.id if self.snap and self.snap.profile else None
        for x in per[:6]:
            r = Adw.ActionRow(title=GLib.markup_escape_text(x["name"]),
                              subtitle=f"{x['checks']} checks" + (f" · {round(x['ms'])} ms average" if x["ms"] else ""))
            r.add_prefix(Gtk.Image(icon_name="network-vpn-symbolic"))
            if x["id"] == cur:
                r.add_suffix(badge("in use", "blue"))
            pu = x["up"]
            r.add_suffix(badge(f"{100 * pu:.2f}%" if pu < 1 else "100%",
                               "green" if pu >= 0.99 else "amber" if pu >= 0.9 else "red"))
            self.g_profiles.add(r)
            self.stab_rows.append(r)
        return False

    # ---------- Telegram ----------
    def render_telegram(self, s: Snapshot):
        t = s.telegram or {}
        key = (t.get("token"), tuple(t.get("chats", [])), t.get("forward"), t.get("proxy"))
        if key != self.tg_key:           # refill the fields only when the saved values changed
            self.tg_key = key
            self.e_token.set_text("")
            self.e_chats.set_text(", ".join(t.get("chats", [])))
            self.e_forward.set_text(t.get("forward", ""))
            self.e_tgproxy.set_text(t.get("proxy", ""))
        self.e_token.set_title("Bot token (from @BotFather)" + (f"  ·  saved: {t['token']}" if t.get("token") else ""))
        setup = t.get("has_token") and t.get("chats")
        bits = []
        if t.get("bot"):
            bits.append("@" + t["bot"])
        if t.get("chats"):
            bits.append(f"{len(t['chats'])} chat(s)")
        self.r_bot.set_subtitle(GLib.markup_escape_text(" · ".join(bits) if bits else
                                                        "Not set up: paste the token from @BotFather"))
        self.b_tg_forget.set_visible(bool(t.get("has_token")))
        self.b_tg_test.set_sensitive(bool(setup))
        self.sw_tg.set_active(bool(t.get("alerts")))
        self.sw_tg.set_sensitive(bool(setup))
        self.sw_tglisten.set_active(bool(t.get("listen")))
        self.sw_tglisten.set_sensitive(bool(setup))
        for c in ("green", "amber", "red", "blue"):
            self.tg_badge.remove_css_class(c)
        if t.get("error"):
            self.tg_badge.set_label("error")
            self.tg_badge.add_css_class("red")
            self.sw_tglisten.set_subtitle("✗ " + t["error"])
        else:
            self.sw_tglisten.set_subtitle("Only one program can read a bot's messages: leave this off if another "
                                          "one does, and let it call 'claude-lock tg'")
            if not setup:
                self.tg_badge.set_label("not set up")
            elif t.get("listening"):
                self.tg_badge.set_label("listening")
                self.tg_badge.add_css_class("green")
            elif t.get("alerts"):
                self.tg_badge.set_label("alerts on")
                self.tg_badge.add_css_class("blue")
            else:
                self.tg_badge.set_label("off")

    def _chat_list(self) -> list[str]:
        return [c.strip() for c in self.e_chats.get_text().replace(" ", ",").split(",") if c.strip()]

    def tg_save(self):
        tok = self.e_token.get_text().strip() or None
        self.act(self.ctl.telegram_setup, tok, self._chat_list(), None, None, self.e_forward.get_text(),
                 self.e_tgproxy.get_text())

    def tg_switch(self, **kw):
        if self.updating:
            return
        t = (self.snap.telegram if self.snap else {}) or {}
        if all(bool(t.get(k)) == v for k, v in kw.items()):
            return
        self.act(self.ctl.telegram_setup, **kw)

    def tg_check(self):
        tok = self.e_token.get_text().strip()
        if not tok:
            self.toast("Paste the token first (or Save to keep the current one)")
            return

        def work():
            try:
                msg = f"✓ Token works: @{self.ctl.telegram_check(tok)}. Now send /start to it and press Detect"
            except OpError as e:
                msg = f"✗ {e}"
            GLib.idle_add(self.toast, msg, 7)
        threading.Thread(target=work, daemon=True).start()

    def tg_detect(self):
        tok = self.e_token.get_text().strip() or None

        def work():
            try:
                found = self.ctl.telegram_detect(tok)
            except OpError as e:
                GLib.idle_add(self.toast, f"✗ {e}", 7)
                return
            GLib.idle_add(done, found)

        def done(found):
            if not found:
                self.toast("Nobody wrote to the bot yet: send it /start from Telegram, then press Detect again", 8)
                return False
            have = self._chat_list()
            add = [f["id"] for f in found if f["id"] not in have]
            self.e_chats.set_text(", ".join(have + add))
            self.toast("Found " + ", ".join(f"{f['name'] or f['id']}" for f in found) + ". Press Save", 7)
            return False
        threading.Thread(target=work, daemon=True).start()

    # ---------- actions ----------
    def toast(self, msg: str, timeout: int = 4):
        t = Adw.Toast(title=GLib.markup_escape_text(msg), timeout=timeout)
        self.toasts.add_toast(t)
        return False

    def act(self, fn, *args, intent: dict | None = None, **kw):
        """Start the action in its own background process; the window stays usable. A newer
        Throne action replaces a running one, and the banner's Cancel stops it."""
        try:
            oid = self.ctl.start_op(fn.__name__, args, kw)
        except OpError as e:
            self.toast(f"✗ {e}")
            return
        self.pending[oid] = intent or {}
        if intent:
            self.intent.update(intent)
        if self.snap:
            self.render(self.snap)
        if not self.watching:
            self.watching = True
            GLib.timeout_add(400, self._watch_ops)

    def session_act(self, fn, pid: int, what: str):
        """A per-session action: say what is happening on that row at once, then run it."""
        before = set(self.pending)
        self.act(fn, pid)
        for oid in set(self.pending) - before:
            self.session_ops[oid] = (pid, what)
        self.session_key = None
        if self.snap:
            self.render(self.snap)

    def _watch_ops(self):
        from .core import _op_busy
        b = _op_busy()
        if b:
            self.banner.set_title(GLib.markup_escape_text(b.get("msg", "Working…")))
            self.banner.set_revealed(True)
        elif not any(not (self.ctl.op_result(o) or {}).get("state") == "done" for o in self.pending):
            self.banner.set_revealed(False)
        changed = False
        for oid in list(self.pending):
            r = self.ctl.op_result(oid)
            if r and r.get("state") == "done":
                intent = self.pending.pop(oid)
                for k in intent:
                    if not any(k in i for i in self.pending.values()):
                        self.intent.pop(k, None)
                if not r.get("cancelled"):
                    self.toast(("✓ " if r["ok"] else "✗ ") + r["msg"], 5 if r["ok"] else 9)
                    self.tray_result(r["ok"], r["msg"], self.get_visible())
                if self.session_ops.pop(oid, None):
                    self.session_key = None
                changed = True
        if changed:
            self.refresh_sessions()
            self.ctl.cfg = config.load()                 # the action may have changed settings
            self.ctl.throne.cfg = self.ctl.cfg
            self.fo_key = None
            self.phone_at = 0
            self.poll_now()
        if not self.pending and not b:
            self.banner.set_revealed(False)
            self.watching = False
            return False
        return True

    def cancel(self, *_):
        if self.ctl.cancel_op():
            self.banner.set_title("Cancelling… (Throne is put back up)")
            self.intent.clear()
            if self.snap:
                self.render(self.snap)

    def connect_now(self):
        """The big button: everything between here and a locked, working route."""
        s = self.snap
        if not s or "lock" in self.intent:
            return
        if not s.throne_installed:
            open_link(self, helptext.LINKS["throne"])
        elif s.profile:
            self.act(self.ctl.lock_on, intent={"lock": True})
        else:
            ProfileDialog(self.ctl, -1, lambda p: self.act(self.ctl.lock_on, intent={"lock": True}, pid=p.id)).present(self)

    def connect_on_open(self, s: Snapshot):
        """Once, with the first status: Throne was closed or never started, and the user left the lock on."""
        if self.opened:
            return
        self.opened = True
        if self.ctl.cfg.auto_connect and s.auto_connect_due and not os.environ.get("CLAUDE_LOCK_SHOT"):
            self.act(self.ctl.lock_on, intent={"lock": True}, ask=False)

    def on_lock(self, sw, _p):
        if self.updating or not self.snap:
            return
        want = sw.get_active()
        if want == self.intent.get("lock", self.snap.lock_state != "off") and self.snap.lock_state != "partial":
            return
        self.act(self.ctl.lock_on if want else self.ctl.lock_off, intent={"lock": want})

    def _undo(self, sw, value: bool):
        self.updating = True
        sw.set_active(value)
        self.updating = False

    def on_link(self, sw, kind: str):
        if self.updating or not self.snap:
            return
        want = sw.get_active()
        cur = self.intent.get("link", self.snap.link_kind if self.snap.wifi_lock else None)
        if want == (cur == kind):
            return
        if want and not self.snap.first(kind):
            self.toast(f"No {'Wi-Fi' if kind == 'wifi' else 'LAN'} card found")
            return self._undo(sw, False)
        if want:
            self.act(self.ctl.link_on, kind, intent={"link": kind})
        else:
            self.act(self.ctl.link_off, intent={"link": None})

    def on_ks(self, sw, _p):
        if self.updating or not self.snap:
            return
        want = sw.get_active()
        if want == self.intent.get("ks", bool(self.snap.killswitch)):
            return
        self.act(self.ctl.killswitch_on if want else self.ctl.killswitch_off, intent={"ks": want})

    def set_opt(self, **kw):
        if self.updating:
            return
        if all(getattr(self.ctl.cfg, k) == v for k, v in kw.items()):
            return
        for k, v in kw.items():                     # show it at once; the background action saves it
            setattr(self.ctl.cfg, k, v)
        self.fo_key = None
        if self.snap:
            self.render(self.snap)
        self.act(self.ctl.set_option, **kw)

    def on_tray(self, on: bool):
        if not self.updating:
            self.set_opt(tray=on)
            self.set_tray()

    def on_drop_mode(self, row, _p):
        self.set_opt(on_drop="kill" if row.get_selected() == 1 else "freeze")

    def on_fmax(self, row, _p):
        self.set_opt(freeze_max=int(row.get_value()) * 60)

    def add_failover(self):
        cur = self.snap.profile.id if self.snap and self.snap.profile else -1

        def picked(p):
            lst = self.ctl.cfg.failover_profiles
            if p.id == cur or p.id in lst:
                self.toast(f"{p.name} is already in the list" if p.id in lst else "That is the pinned profile")
                return
            self.set_opt(failover_profiles=lst + [p.id])
        ProfileDialog(self.ctl, cur, picked).present(self)

    def toggle_freeze(self):
        if self.snap and any(x.frozen for x in self.snap.sessions):
            self.act(self.ctl.thaw_sessions)
        else:
            self.act(self.ctl.freeze_sessions)

    def pick_profile(self):
        cur = self.snap.profile.id if self.snap and self.snap.profile else -1

        def picked(p):
            if p.id == cur:
                self.toast(f"{p.name} is already in use")
                return
            restart = bool(self.snap and self.snap.rule)
            dlg = Adw.AlertDialog(heading=f"Switch Claude to {p.name}?",
                                  body="Throne restarts for a few seconds; the watchdog holds fire meanwhile."
                                  + (" The Wi-Fi lock moves with it." if self.snap and self.snap.wifi_lock else "")
                                  if restart else "The lock is off, so this only takes effect when you turn it on.")
            dlg.add_response("cancel", "Cancel")
            dlg.add_response("go", "Switch")
            dlg.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
            dlg.set_default_response("go")
            dlg.connect("response", lambda _d, r: r == "go" and self.act(self.ctl.set_profile, p.id))
            dlg.present(self)

        ProfileDialog(self.ctl, cur, picked).present(self)

    def confirm_off(self):
        dlg = Adw.AlertDialog(heading="Turn the lock off?", body="Claude is no longer kept on its profile, and nothing blocks "
                              "a direct connection.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("off", "Turn off")
        dlg.set_response_appearance("off", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.connect("response", lambda _d, r: r == "off" and self.act(self.ctl.lock_off, intent={"lock": False}))
        dlg.present(self)

    def confirm_kill(self):
        n = len(self.snap.sessions) if self.snap else 0
        if not n:
            self.toast("No Claude sessions running")
            return
        dlg = Adw.AlertDialog(heading=f"Kill {n} Claude session{'s' if n != 1 else ''}?",
                              body="They stop immediately. They stay in the Interrupted list so you can resume them.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("kill", "Kill all")
        dlg.set_response_appearance("kill", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.connect("response", lambda _d, r: r == "kill" and self._kill())
        dlg.present(self)

    def confirm_dismiss(self):
        dlg = Adw.AlertDialog(heading="Dismiss all interrupted sessions?",
                              body="They leave this list and are not resumed by themselves. Their conversations stay in Claude Code.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("dismiss", "Dismiss all")
        dlg.set_response_appearance("dismiss", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.connect("response", lambda _d, r: r == "dismiss" and self.act(self.ctl.dismiss_all))
        dlg.present(self)

    def _kill(self):
        self.act(self.ctl.kill_sessions)

    def open_config(self):
        Gio.AppInfo.launch_default_for_uri(CONFIG_FILE.as_uri(), None)

    def open_journal(self):
        for term in (["gnome-terminal", "--"], ["kgx", "-e"], ["x-terminal-emulator", "-e"]):
            try:
                subprocess.Popen(term + ["journalctl", "--user", "-u", self.ctl.cfg.service, "-f", "-n", "100"],
                                 start_new_session=True)
                return
            except FileNotFoundError:
                continue
        self.toast("No terminal found")

    def about(self):
        a = Adw.AboutDialog(application_name="Claude Lock", application_icon=APP_ID, version=__version__,
                            developer_name="Alireza Pargol",
                            comments="Pin Claude to one proxy profile, keep it on Wi-Fi while the LAN carries "
                                     "everything else, and stop every session the moment the route drops. "
                                     "For Linux and Windows.",
                            license_type=Gtk.License.MIT_X11,
                            website="https://github.com/alireza-pargol/claude-lock")
        a.add_credit_section("Windows version", ["Alireza Fazlollahi https://github.com/arkanzasfeziiii"])
        a.present(self)


class App(Adw.Application):
    def __init__(self):
        flags = Gio.ApplicationFlags.NON_UNIQUE if os.environ.get("CLAUDE_LOCK_SHOT") else Gio.ApplicationFlags.DEFAULT_FLAGS
        super().__init__(application_id=APP_ID, flags=flags)
        self.connect("activate", self.on_activate)

    def on_activate(self, app):
        win = self.get_active_window() or next(iter(self.get_windows()), None)
        if not win:
            prov = Gtk.CssProvider()
            prov.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            win = Window(self)
            for key, cb in (("<primary>r", lambda *_: win.poll_now()), ("<primary>q", lambda *_: win.leave()),
                            ("<primary>w", lambda *_: win.close())):
                sc = Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(key),
                                  action=Gtk.CallbackAction.new(lambda *a, f=cb: (f(), True)[1]))
                ctrl = Gtk.ShortcutController(scope=Gtk.ShortcutScope.GLOBAL)
                ctrl.add_shortcut(sc)
                win.add_controller(ctrl)
            if os.environ.pop("CLAUDE_LOCK_HIDDEN", ""):   # started again on new code, with only its icon showing
                GLib.timeout_add_seconds(3, lambda: win._tray_shown(bool(win.tray and win.tray.shown)))
                return
        win.present()
        shot = os.environ.get("CLAUDE_LOCK_SHOT")      # dev aid: save the window as PNG, then quit
        if shot:
            def save():
                if os.environ.get("CLAUDE_LOCK_SHOT_EXPAND"):
                    win.r_bot.set_expanded(True)
                if os.environ.get("CLAUDE_LOCK_SHOT_SCROLL"):
                    adj = win.scroller.get_vadjustment()
                    frac = float(os.environ["CLAUDE_LOCK_SHOT_SCROLL"])
                    frac = 1.0 if frac == 1 else frac
                    adj.set_value((adj.get_upper() - adj.get_page_size()) * frac)
                    GLib.timeout_add(600, save2)
                    return False
                return save2()

            def save2():
                paint = Gtk.WidgetPaintable.new(win)
                w, h = win.get_width(), win.get_height()
                snap = Gtk.Snapshot()
                paint.snapshot(snap, w, h)
                node = snap.to_node()
                tex = win.get_native().get_renderer().render_texture(node, None)
                tex.save_to_png(shot)
                self.quit()
                return False
            GLib.timeout_add_seconds(int(os.environ.get("CLAUDE_LOCK_SHOT_DELAY", "6")), save)


def main():
    os.environ["CLAUDE_LOCK_GUI"] = "1"
    App().run([])
