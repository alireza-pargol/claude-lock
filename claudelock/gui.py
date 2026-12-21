"""Claude Lock desktop app (GTK 4 + libadwaita)."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from collections import deque

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import __version__  # noqa: E402
from .config import CONFIG_FILE  # noqa: E402
from .core import Controller, Snapshot, events  # noqa: E402
from .system import OpError  # noqa: E402

APP_ID = "io.github.alirezapargol.ClaudeLock"
POLL = 3  # seconds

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
                                subtitle=GLib.markup_escape_text(f"{p.proto} · {p.core} · {p.server or '—'}"))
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


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title="Claude Lock", default_width=500,
                         default_height=int(os.environ.get("CLAUDE_LOCK_SHOT_H", 860)))
        self.ctl = Controller()
        self.snap: Snapshot | None = None
        self.updating = False
        self.acting = False
        self.last_poll = 0.0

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
        menu.append("Open config file", "win.config")
        menu.append("Watchdog log", "win.journal")
        menu.append("About Claude Lock", "win.about")
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True))
        tv.add_top_bar(hb)

        self.banner = Adw.Banner(revealed=False)
        tv.add_top_bar(self.banner)

        for name, cb in (("restart-throne", lambda *_: self.act(self.ctl.restart_throne)),
                         ("sync", lambda *_: self.act(self.ctl.sync)),
                         ("config", lambda *_: self.open_config()),
                         ("journal", lambda *_: self.open_journal()),
                         ("about", lambda *_: self.about())):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22,
                       margin_top=12, margin_bottom=24, margin_start=14, margin_end=14)
        page.append(self.build_hero())
        page.append(self.build_protection())
        page.append(self.build_profile())
        page.append(self.build_live())
        page.append(self.build_activity())

        clamp = Adw.Clamp(maximum_size=600)
        clamp.set_child(page)
        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(clamp)
        self.scroller = sw
        tv.set_content(sw)
        self.toasts.set_child(tv)
        self.set_content(self.toasts)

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
        self.hero.append(top)
        self.chips = Gtk.Box(spacing=6)
        self.hero.append(self.chips)
        self.spark = Sparkline()
        self.hero.append(self.spark)
        return self.hero

    def build_protection(self) -> Gtk.Widget:
        g = Adw.PreferencesGroup(title="Protection")
        self.sw_lock = Adw.SwitchRow(title="Claude lock",
                                     subtitle="Pin Claude to one Throne profile, block direct access, kill sessions when it drops")
        self.sw_lock.add_prefix(Gtk.Image(icon_name="system-lock-screen-symbolic"))
        self.sw_lock.connect("notify::active", self.on_lock)
        g.add(self.sw_lock)
        self.sw_wifi = Adw.SwitchRow(title="Wi-Fi only")
        self.sw_wifi.add_prefix(Gtk.Image(icon_name="network-wireless-symbolic"))
        self.sw_wifi.connect("notify::active", self.on_wifi)
        g.add(self.sw_wifi)
        return g

    def build_profile(self) -> Gtk.Widget:
        g = Adw.PreferencesGroup(title="Profile")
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
        g = Adw.PreferencesGroup(title="Live")
        self.r_proxy = StatusRow("Proxy", "network-transmit-receive-symbolic")
        self.r_traffic = StatusRow("Claude traffic", "mail-send-receive-symbolic")
        self.r_lan = StatusRow("LAN", "network-wired-symbolic")
        self.r_wifi = StatusRow("Wi-Fi", "network-wireless-signal-excellent-symbolic")
        self.r_throne = StatusRow("Throne", "applications-system-symbolic")
        self.r_watchdog = StatusRow("Watchdog", "security-high-symbolic")
        for r in (self.r_proxy, self.r_traffic, self.r_lan, self.r_wifi, self.r_throne, self.r_watchdog):
            g.add(r)
        self.r_sessions = Adw.ExpanderRow(title="Claude sessions")
        self.r_sessions.add_prefix(Gtk.Image(icon_name="utilities-terminal-symbolic"))
        kill = Gtk.Button(label="Kill all", valign=Gtk.Align.CENTER)
        kill.add_css_class("destructive-action")
        kill.connect("clicked", lambda *_: self.confirm_kill())
        self.r_sessions.add_suffix(kill)
        self.session_rows: list = []
        g.add(self.r_sessions)
        return g

    def build_activity(self) -> Gtk.Widget:
        self.g_activity = Adw.PreferencesGroup(title="Activity")
        self.activity_rows: list = []
        return self.g_activity

    # ---------- polling ----------
    def poll_now(self):
        threading.Thread(target=self._poll, daemon=True).start()

    def _tick(self):
        if not self.acting:
            self.poll_now()
        return True

    def _poll(self):
        try:
            s = self.ctl.snapshot()
        except Exception as e:      # keep the UI alive whatever happens
            GLib.idle_add(self.toast, f"Status failed: {e}")
            return
        GLib.idle_add(self.render, s)

    def _clock(self):
        if self.snap:
            self.wtitle.set_subtitle(f"Updated {ago(self.snap.at)}")
        return True

    # ---------- rendering ----------
    def render(self, s: Snapshot):
        self.snap = s
        self.updating = True
        try:
            self._render(s)
        finally:
            self.updating = False
        return False

    def _render(self, s: Snapshot):
        level, title, detail = s.health
        if self.acting:
            level, title = "busy", "Working…"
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
        busy = self.acting or bool(s.busy)
        self.sw_lock.set_active(s.lock_state != "off")
        self.sw_lock.set_sensitive(not busy and s.throne_installed)
        if s.lock_state == "partial":
            self.sw_lock.set_subtitle("⚠ Partly on. Switch off and on again to repair")
        else:
            self.sw_lock.set_subtitle("Pin Claude to one Throne profile, block direct access, kill sessions when it drops")
        self.sw_wifi.set_active(bool(s.wifi_lock))
        self.sw_wifi.set_sensitive(not busy and (s.rule or bool(s.wifi_lock)))
        w = s.wifi
        if s.wifi_lock:
            other = s.link(s.default_iface)
            o = "LAN" if other and other.kind == "ethernet" else "Wi-Fi too"
            self.sw_wifi.set_subtitle(f"Claude → Wi-Fi ({w.name if w and w.connected else 'not connected'})  ·  "
                                      f"everything else → {o}")
        elif not s.rule:
            self.sw_wifi.set_subtitle("Turn the Claude lock on first")
        else:
            self.sw_wifi.set_subtitle("Send Claude over any connected Wi-Fi, keep the LAN for downloads and video")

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
            self.row_sync.set_subtitle("⚠ The Wi-Fi binding is not on this profile. Sync to fix it")
        else:
            self.row_sync.set_subtitle("Picked a profile in Throne's own window? Adopt it here")
        self.row_sync.set_sensitive(s.rule and not busy)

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
                                   f"{parts}  ·  {'verified: Wi-Fi only' if good else 'not all on Wi-Fi yet'}")
            else:
                self.r_traffic.set("ok", parts)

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

        n = len(s.sessions)
        self.r_sessions.set_subtitle(f"{n} running" if n else "None running")
        for r in self.session_rows:
            self.r_sessions.remove(r)
        self.session_rows = []
        for ses in s.sessions:
            r = Adw.ActionRow(title=GLib.markup_escape_text(ses["cwd"]),
                              subtitle=f"PID {ses['pid']} · started {ago(ses['since'])}")
            self.r_sessions.add_row(r)
            self.session_rows.append(r)

        # activity
        for r in self.activity_rows:
            self.g_activity.remove(r)
        self.activity_rows = []
        icons = {"down": "dialog-error-symbolic", "kill": "process-stop-symbolic", "up": "emblem-ok-symbolic",
                 "lock": "system-lock-screen-symbolic", "unlock": "changes-allow-symbolic",
                 "wifi": "network-wireless-symbolic", "profile": "network-vpn-symbolic",
                 "sync": "emblem-synchronizing-symbolic", "throne": "view-refresh-symbolic"}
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

        if s.busy and not self.acting:
            self.banner.set_title(f"{s.busy.get('msg', 'Working')} (from another window)")
            self.banner.set_revealed(True)
        elif not self.acting:
            self.banner.set_revealed(False)

    # ---------- actions ----------
    def toast(self, msg: str, timeout: int = 4):
        t = Adw.Toast(title=GLib.markup_escape_text(msg), timeout=timeout)
        self.toasts.add_toast(t)
        return False

    def act(self, fn, *args):
        if self.acting:
            return
        self.acting = True
        self.banner.set_title("Working…")
        self.banner.set_revealed(True)
        if self.snap:
            self.render(self.snap)

        def progress(msg):
            GLib.idle_add(self.banner.set_title, msg)

        def work():
            try:
                res, ok = fn(*args, progress=progress), True
            except OpError as e:
                res, ok = str(e), False
            except Exception as e:
                res, ok = f"Unexpected error: {e}", False
            GLib.idle_add(done, res, ok)

        def done(res, ok):
            self.acting = False
            self.banner.set_revealed(False)
            self.toast(("✓ " if ok else "✗ ") + res, 5 if ok else 9)
            self.poll_now()
            return False

        threading.Thread(target=work, daemon=True).start()

    def on_lock(self, sw, _p):
        if self.updating or not self.snap:
            return
        want = sw.get_active()
        if want == (self.snap.lock_state != "off"):
            return
        self.act(self.ctl.lock_on if want else self.ctl.lock_off)

    def on_wifi(self, sw, _p):
        if self.updating or not self.snap:
            return
        want = sw.get_active()
        if want == bool(self.snap.wifi_lock):
            return
        if want and not self.snap.wifi:
            self.toast("No Wi-Fi card found")
            self.updating = True
            sw.set_active(False)
            self.updating = False
            return
        self.act(self.ctl.wifi_on if want else self.ctl.wifi_off)

    def pick_profile(self):
        if self.acting:
            return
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

    def confirm_kill(self):
        n = len(self.snap.sessions) if self.snap else 0
        if not n:
            self.toast("No Claude sessions running")
            return
        dlg = Adw.AlertDialog(heading=f"Kill {n} Claude session{'s' if n != 1 else ''}?",
                              body="Unsaved conversations in them end immediately.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("kill", "Kill all")
        dlg.set_response_appearance("kill", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.connect("response", lambda _d, r: r == "kill" and self._kill())
        dlg.present(self)

    def _kill(self):
        def work():
            msg = self.ctl.kill_sessions()
            GLib.idle_add(self.toast, msg)
            self.poll_now()
        threading.Thread(target=work, daemon=True).start()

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
                                     "everything else, and stop every session the moment the route drops.",
                            license_type=Gtk.License.MIT_X11)
        a.present(self)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.connect("activate", self.on_activate)

    def on_activate(self, app):
        win = self.get_active_window()
        if not win:
            prov = Gtk.CssProvider()
            prov.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            win = Window(self)
            for key, cb in (("<primary>r", lambda *_: win.poll_now()), ("<primary>q", lambda *_: self.quit()),
                            ("<primary>w", lambda *_: win.close())):
                sc = Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(key),
                                  action=Gtk.CallbackAction.new(lambda *a, f=cb: (f(), True)[1]))
                ctrl = Gtk.ShortcutController(scope=Gtk.ShortcutScope.GLOBAL)
                ctrl.add_shortcut(sc)
                win.add_controller(ctrl)
        win.present()
        shot = os.environ.get("CLAUDE_LOCK_SHOT")      # dev aid: save the window as PNG, then quit
        if shot:
            def save():
                if os.environ.get("CLAUDE_LOCK_SHOT_SCROLL"):
                    adj = win.scroller.get_vadjustment()
                    adj.set_value(adj.get_upper())
                    win.r_sessions.set_expanded(True)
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
