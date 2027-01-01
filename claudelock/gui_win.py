"""Claude Lock desktop app for Windows (Qt). The same window as gui.py: same sections, same words, same
background actions, so whoever knows one knows the other."""
from __future__ import annotations

import ctypes
import dataclasses
import os
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QKeySequence, QPalette, QPixmap, QShortcut
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu,
                               QScrollArea, QSystemTrayIcon, QToolButton, QVBoxLayout, QWidget)

from . import __version__, config, helptext, remote, review, routes, sessions, system, tailnet, tasks, traymenu, usage
from .config import CONFIG_FILE, STATE_DIR
from .core import Controller, Snapshot, _op_busy, events
from .qt_widgets import (C, DARK, EVENT_ICON, LIGHT, Badge, Combo, DayBars, Expander, Glyph, Group, Hero, Row, Rows, Spin, StatusRow, Stepper,
                         SwitchRow, UptimeChart, button, help_button, icon_button, label, qss, tray_icon)
from .system import OpError
from .winproc import popen_detached
from .winsys import AUMID, SYS32

POLL = 3  # seconds
POLL_HIDDEN = 15  # with the window closed and only the icon showing


def _code_stamp() -> float:
    """Newest change to Claude Lock's own code: tells a long-running window it was updated."""
    try:
        return max(f.stat().st_mtime for f in Path(__file__).parent.glob("*.py"))
    except (OSError, ValueError):
        return 0.0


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


def tok(n: int) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(n)


def scroll(page: QWidget) -> QScrollArea:
    sa = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sa.setWidget(page)
    return sa


# ---------- dialogs ----------
class Ask(QDialog):
    """A question with Cancel and one action."""

    def __init__(self, parent, heading: str, body: str, go: str, kind: str = "go"):
        super().__init__(parent)
        self.setWindowTitle("Claude Lock")
        self.setFixedWidth(400)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        v.addWidget(label(heading, "heading", True))
        v.addWidget(label(body, "", True))
        b = QHBoxLayout()
        b.addStretch()
        no, yes = button("Cancel", self.reject), button(go, self.accept, kind)
        b.addWidget(no)
        b.addWidget(yes)
        v.addLayout(b)
        first = no if kind == "red" else yes
        first.setDefault(True)
        first.setFocus()


class ProfileDialog(QDialog):
    def __init__(self, win: Window, current: int, on_pick):
        super().__init__(win)
        self.setWindowTitle("Choose a profile")
        self.resize(460, 620)
        self.on_pick = on_pick
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 4, 0)
        self.search = QLineEdit(placeholderText="Search profiles", clearButtonEnabled=True)
        self.search.textChanged.connect(self.filter)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 10, 4)
        top.addWidget(self.search)
        v.addLayout(top)
        page = QWidget(objectName="page")
        pv = QVBoxLayout(page)
        pv.setContentsMargins(0, 4, 10, 14)
        pv.setSpacing(14)
        kinds = {x.iface: "LAN" if x.kind == "ethernet" else "Wi-Fi" for x in (win.snap.links if win.snap else [])}
        self.groups: list[tuple[str, Group, list]] = []
        for p in win.ctl.throne.profiles():
            if not self.groups or self.groups[-1][0] != p.group:
                g = Group(p.group or "Ungrouped")
                pv.addWidget(g)
                self.groups.append((p.group, g, []))
            tags = [Badge(kinds.get(p.bound, p.bound))] if p.bound else []
            tags += [Badge("in use", "green"), Glyph("check", 14)] if p.id == current else [Glyph("next", 12)]
            r = Row(p.name, f"{p.proto} · {p.core} · {p.server or '—'}" + (f" · {p.tested}" if p.tested else ""), "", *tags, on_click=lambda p=p: self.picked(p))
            self.groups[-1][1].rows.add(r)
            self.groups[-1][2].append((r, f"{p.name} {p.group} {p.proto} {p.server} {p.id}".lower()))
        self.empty = label("No profile found", "dim")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setVisible(not self.groups)
        pv.addWidget(self.empty)
        pv.addStretch()
        v.addWidget(scroll(page))
        self.search.setFocus()

    def filter(self, text: str) -> None:
        q, some = text.strip().lower(), False
        for _name, g, rows in self.groups:
            n = 0
            for r, hay in rows:
                r.setVisible(q in hay)
                n += q in hay
            g.rows.lines()
            g.setVisible(bool(n))
            some = some or bool(n)
        self.empty.setVisible(not some)

    def picked(self, p) -> None:
        self.accept()
        QTimer.singleShot(0, lambda: self.on_pick(p))


class TailscaleDialog(QDialog):
    """The steps of tailnet.py; they tick themselves off while the browser is in front."""

    def __init__(self, win: Window):
        super().__init__(win)
        self.win, self.steps, self.busy = win, None, False
        self.setWindowTitle(tailnet.TITLE)
        self.setFixedWidth(480)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(24, 18, 24, 22)
        self.v.setSpacing(14)
        self.info = label("Checking…", "", True)
        self.v.addWidget(self.info)
        self.group: Group | None = None
        self.go = button("Set up", self.start, "go")
        self.go.hide()
        self.v.addWidget(self.go, 0, Qt.AlignmentFlag.AlignCenter)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(3000)
        self.refresh()

    def refresh(self) -> None:
        self.win.render_tailscale(self.show_state)

    def start(self) -> None:
        self.go.setEnabled(False)
        if self.busy:
            self.win.ctl.tailscale_cancel()
        else:
            self.win.act(self.win.ctl.tailscale_on)
        QTimer.singleShot(700, self.refresh)

    def show_state(self, d: dict) -> None:
        self.busy = bool(d["busy"])
        self.info.setText(d["busy"] or d["summary"])
        self.go.setVisible(bool(d["button"] or d["busy"]))
        self.go.setText("Cancel" if d["busy"] else d["button"])
        self.go.setEnabled(True)
        if self.steps == d["steps"]:
            return
        self.steps = d["steps"]
        if self.group:
            self.v.removeWidget(self.group)
            self.group.deleteLater()
        self.group = Group("Steps", about="tailscale")
        for s in d["steps"]:
            more = [button("Open", lambda _c=False, u=s["url"]: system.open_url(u), "flat")] if s["url"] and s["key"] != "install" else []
            self.group.rows.add(Row(s["title"], s["text"], "", *more, Badge("done", "green") if s["done"] else Badge("to do", "amber")))
        self.v.insertWidget(1, self.group)
        self.adjustSize()

    def done(self, r: int) -> None:
        self.timer.stop()
        super().done(r)


class ReviewDialog(QDialog):
    """What a finished task did, and your judgement."""

    def __init__(self, win: Window, t: dict, d: dict):
        super().__init__(win)
        self.setWindowTitle("Review")
        self.setFixedWidth(480)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        v.addWidget(label(t["title"], "heading", True))
        v.addWidget(label("\n".join(review.lines(d)), "", True))
        b = QHBoxLayout()
        b.addStretch()
        b.addWidget(button("Close", self.reject))

        def does(fn, *args):
            return lambda: (self.accept(), win.act(fn, *args))
        if d["review"] == "open":
            say = QLineEdit(placeholderText="What should be different? (to send it back)")
            v.addWidget(say)
            b.addWidget(button("Reject", does(win.ctl.task_reject, t["id"]), "red"))
            back = button("Send back", lambda: (self.accept(), win.act(win.ctl.task_back, t["id"], say.text())))
            back.setEnabled(False)
            say.textChanged.connect(lambda x: back.setEnabled(bool(x.strip())))
            b.addWidget(back)
            go = button("Accept and merge" if d["own"] else "Accept", does(win.ctl.task_accept, t["id"], d["head"], d["into"]), "go")
            go.setEnabled(not d["why"])
            b.addWidget(go)
        else:
            undo = button("Take it back", does(win.ctl.task_reopen, t["id"]))
            undo.setEnabled(not d["undo"])
            b.addWidget(undo)
        v.addLayout(b)


class TasksDialog(QDialog):
    """The line of tasks from the phone, and the folders its projects are looked for in."""

    def __init__(self, win: Window):
        super().__init__(win)
        self.win, self.key, self.paused = win, None, False
        self.setWindowTitle(tasks.TITLE)
        self.setFixedWidth(540)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(24, 18, 24, 22)
        self.v.setSpacing(16)
        self.rest = button("Pause", lambda: self.win.act(self.win.ctl.tasks_pause, not self.paused))
        self.halt = button("Stop all", lambda: self.win.act(self.win.ctl.tasks_stop), "red")
        self.rest.hide()
        self.halt.hide()
        self.line = Group("Tasks", "Given on the phone: Sessions → Task for a project", self.rest, self.halt, about="tasks")
        self.dirs = Group("Look for projects in", "The folders you trust in Claude Code are always searched. A project outside them has to "
                          "be trusted once: start Claude there", button("Add folder", self.pick))
        self.v.addWidget(self.line)
        self.v.addWidget(self.dirs)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self.refresh()

    def refresh(self) -> None:
        self.win.render_tasks(self.show_state)

    def judge(self, t: dict) -> None:
        try:
            ReviewDialog(self.win, t, self.win.ctl.task_review(t["id"])).exec()
        except (OSError, OpError) as e:
            self.win.toast(f"✗ {e}")

    def pick(self) -> None:
        if d := QFileDialog.getExistingDirectory(self, "A folder with projects in it"):
            self.win.act(self.win.ctl.projects_add, os.path.normpath(d))

    def show_state(self, d: dict) -> None:
        self.paused = d["paused"]
        self.rest.setVisible(d["on"] and (d["paused"] or any(t["state"] == "waiting" for t in d["tasks"])))
        self.rest.setText("Go on" if d["paused"] else "Pause")
        self.halt.setVisible(any(t["state"] == "running" for t in d["tasks"]))
        key = (d["on"], d["dirs"], [(t["id"], t["now"], t["why"], t["note"], t["review"]) for t in d["tasks"]])
        if key == self.key:
            return
        self.key = key
        self.line.rows.clear()
        self.dirs.rows.clear()
        for t in d["tasks"][:8]:
            self.line.rows.add(Row(t["title"], f"{t['name']} · {t['why'] or t['note'] or t['branch'] or t['text']}".splitlines()[0][:140], "",
                                   Badge(*tasks.badge(t)), **({"on_click": lambda t=t: self.judge(t)} if t["review"] else {})))
        if not d["tasks"]:
            self.line.rows.add(Row("No task", "" if d["on"] else f"Switch on “{remote.TITLE}” first"))
        for x in d["dirs"]:
            self.dirs.rows.add(Row(os.path.basename(x) or x, x, "", icon_button("trash", lambda x=x: self.win.act(self.win.ctl.projects_remove, x), "No longer search here")))
        if not d["dirs"]:
            self.dirs.rows.add(Row("No other folder", f"{d['found']} project{'s' if d['found'] != 1 else ''} found"))
        self.adjustSize()

    def done(self, r: int) -> None:
        self.timer.stop()
        super().done(r)


class PairDialog(QDialog):
    def __init__(self, win: Window):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Pair a phone")
        self.setFixedWidth(420)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 18, 24, 22)
        v.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("Name of the phone", "dim"), 1)
        top.addWidget(help_button("pair"))
        v.addLayout(top)
        self.name = QLineEdit("My phone", maxLength=60)
        self.name.setAccessibleName("Name of the phone")
        v.addWidget(self.name)
        self.go = button("Show QR code", self.make, "go")
        self.go.setDefault(True)
        v.addWidget(self.go, 0, Qt.AlignmentFlag.AlignCenter)
        self.pic = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.pic.hide()
        v.addWidget(self.pic, 0, Qt.AlignmentFlag.AlignCenter)
        self.hint = label("", "dim", True)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.hide()
        v.addWidget(self.hint)

    def make(self) -> None:
        self.go.setEnabled(False)
        self.go.setText("One moment…")
        name = self.name.text()

        def work():
            try:
                from .api import qr_png
                d = self.win.ctl.phone_pair(name)
                self.win.later(self.show_code, d, qr_png(d["uri"]))
            except Exception as e:  # noqa: BLE001  (say it in the window)
                self.win.later(self.failed, str(e))
        threading.Thread(target=work, daemon=True).start()

    def failed(self, err: str) -> None:
        self.go.setEnabled(True)
        self.go.setText("Show QR code")
        self.hint.setText(f"✗ {err}")
        self.hint.show()

    def show_code(self, d: dict, png: bytes) -> None:
        self.go.hide()
        self.name.setEnabled(False)
        px = QPixmap()
        px.loadFromData(QByteArray(png))
        k = self.devicePixelRatioF()
        px = px.scaled(QSize(round(300 * k), round(300 * k)), Qt.AspectRatioMode.KeepAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
        px.setDevicePixelRatio(k)
        self.pic.setPixmap(px)
        self.pic.show()
        self.hint.setText("Open Claude Lock on the phone → Pair → scan this.\n"
                          f"It reaches this computer at {', '.join(d['hosts'])}, port {d['port']}.\n"
                          "The code works once per phone; close this window when done.")
        self.hint.show()
        self.adjustSize()
        self.win.dev_key = None
        self.win.render_phone()


# ---------- the window ----------
class Window(traymenu.Actions, QMainWindow):
    _call = Signal(object)

    LOCK_SUB = "Pin Claude to one Throne profile, block direct access, pause sessions when it drops"
    SYNC_SUB = "Picked a profile in Throne's own window? Adopt it here"
    LISTEN_SUB = ("Only one program can read a bot's messages: leave this off if another one does, and let it call "
                  "'claude-lock tg'")

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Claude Lock")
        self._call.connect(lambda fn: fn())            # from any thread to this one
        self.ctl = Controller()
        self.snap: Snapshot | None = None
        self.pending: dict = {}        # background action id → the switch values it is bringing about
        self.intent: dict = {}         # what the user asked for while it runs (shown at once)
        self.session_ops: dict[str, tuple[int, str]] = {}   # action id → (pid, "Freezing…")
        self.sessions_busy = False
        self.polling = False
        self.opened = False            # the first status was seen
        self.last_poll = 0.0
        self.tray: QSystemTrayIcon | None = None
        self.tray_view: tuple | None = None
        self.leaving = False
        self.code_stamp = self.code_seen = _code_stamp()
        self.phone_at = self.stab_at = self.usage_at = 0.0
        self.usage_shown: dict | None = None
        self.usage_rows: list = []
        self.session_key = self.int_key = self.prompt_key = self.fo_key = self.dev_key = self.tg_key = self.ev_key = None
        self.session_rows: list = []
        self.int_rows: list = []
        self.prompt_rows: list = []
        self.fo_rows: list = []
        self.dev_rows: list = []
        self.stab_rows: list = []
        self.activity_rows: list = []

        root = QWidget(objectName="page")
        rv = QVBoxLayout(root)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 6, 10, 6)
        bar.addWidget(icon_button("refresh", self.poll_now, "Refresh now"))
        self.wtitle = label("Starting…", "dim")
        self.wtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.addWidget(self.wtitle, 1)
        self.menu = QMenu(self)
        for text, fn in (("Restart Throne", lambda: self.act(self.ctl.restart_throne)),
                         ("Sync from Throne", lambda: self.act(self.ctl.sync)),
                         ("Check exit IP now", lambda: self.act(self.ctl.check_exit_msg)),
                         ("Open config file", self.open_config), ("Watchdog log", self.open_journal),
                         ("Quick start and guide", lambda: QDesktopServices.openUrl(QUrl(helptext.QUICK_START))),
                         ("About Claude Lock", self.about)):
            a = QAction(text, self)
            a.triggered.connect(lambda _c=False, f=fn: f())
            self.menu.addAction(a)
        mb = icon_button("menu", None, "Menu")
        mb.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        mb.setMenu(self.menu)
        bar.addWidget(mb)
        rv.addLayout(bar)

        self.banner = QFrame(objectName="banner")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(16, 7, 12, 7)
        self.banner_text = label("", "", True)
        bl.addWidget(self.banner_text, 1)
        bl.addWidget(button("Cancel", self.cancel))
        self.banner.hide()
        rv.addWidget(self.banner)

        page = QWidget(objectName="page")
        page.setMaximumWidth(620)
        pv = QVBoxLayout(page)
        pv.setContentsMargins(14, 8, 14, 26)
        pv.setSpacing(22)
        for w in (self.build_hero(), self.build_protection(), self.build_profile(), *self.build_sessions(), self.build_live(),
                  self.build_smart(), self.build_tokens(), self.build_learn(), *self.build_stability(), self.build_usage(),
                  self.build_phone(),
                  self.build_telegram(), self.build_activity()):
            pv.addWidget(w)
        pv.addStretch()
        holder = QWidget(objectName="page")
        hh = QHBoxLayout(holder)
        hh.setContentsMargins(0, 0, 0, 0)
        hh.addStretch(1)
        hh.addWidget(page, 100)
        hh.addStretch(1)
        self.scroller = scroll(holder)
        rv.addWidget(self.scroller, 1)
        self.setCentralWidget(root)
        self.scroller.setFocus()                       # arrow keys scroll; no button looks chosen

        self.toast_box = QFrame(root, objectName="toast")
        tl = QHBoxLayout(self.toast_box)
        tl.setContentsMargins(18, 8, 18, 8)
        self.toast_text = label("", "", True)
        tl.addWidget(self.toast_text)
        self.toast_box.hide()
        self.toast_box.mousePressEvent = lambda _e: self._next_toast()
        self.toast_queue: deque = deque()
        self.toast_timer = QTimer(self, singleShot=True)
        self.toast_timer.timeout.connect(self._next_toast)

        for key, fn in (("Ctrl+R", self.poll_now), ("F5", self.poll_now), ("Ctrl+W", self.close), ("Ctrl+Q", self.leave)):
            QShortcut(QKeySequence(key), self, activated=fn)
        self.ops = QTimer(self, interval=400)
        self.ops.timeout.connect(self._watch_ops)
        self.tick = QTimer(self, interval=POLL * 1000)
        self.tick.timeout.connect(self._tick)
        self.tick.start()
        self.clock = QTimer(self, interval=1000)
        self.clock.timeout.connect(self._clock)
        self.clock.start()
        self.setMinimumSize(420, 400)
        room = self.screen().availableGeometry().height() - 60
        self.set_tray()
        self.resize(520, int(os.environ.get("CLAUDE_LOCK_SHOT_H", min(860, room))))
        self.poll_now()

    def later(self, fn, *args) -> None:
        """Run it on the window's own thread (Qt allows nothing else)."""
        try:
            self._call.emit(lambda: fn(*args))
        except RuntimeError:           # the window is gone
            pass

    # ---------- layout ----------
    def build_hero(self) -> QWidget:
        self.hero = Hero(self.connect_now)
        return self.hero

    def build_protection(self) -> QWidget:
        g = Group("Protection", about="protection")
        self.sw_lock = g.rows.add(SwitchRow("Claude lock", self.LOCK_SUB, "lock", self.on_lock))
        self.sw_wifi = g.rows.add(SwitchRow("Wi-Fi only", "", "wifi", lambda on: self.on_link(on, "wifi")))
        self.sw_lan = g.rows.add(SwitchRow("LAN only", "", "lan", lambda on: self.on_link(on, "ethernet")))
        self.sw_ks = g.rows.add(SwitchRow(system.KS_LABEL, "", "shield", self.on_ks))
        self.sw_auto = g.rows.add(SwitchRow("Connect automatically", "Starts Throne when it is not running, while the lock is on",
                                            "play", lambda on: self.set_opt(auto_connect=on)))
        self.sw_tray = g.rows.add(SwitchRow("Icon beside the clock", "Colored by state, with Connect. Closing the window keeps "
                                            "the app there", "pin", self.on_tray))
        return g

    def build_profile(self) -> QWidget:
        g = Group("Profile", about="profile")
        self.badges = [Badge(""), Badge("")]
        self.row_profile = g.rows.add(Row("—", "", "vpn", *self.badges, button("Change", self.pick_profile),
                                          on_click=self.pick_profile))
        self.b_sync = icon_button("sync", lambda: self.act(self.ctl.sync), "Sync")
        self.row_sync = g.rows.add(Row("Sync from Throne", self.SYNC_SUB, "sync", self.b_sync))
        return g

    def build_sessions(self) -> list[QWidget]:
        self.g_prompts = Group("Waiting for your approval",
                               "A session asks before it goes on. Answer here, on the phone or in Telegram.", about="approvals")
        self.g_prompts.hide()
        self.b_freeze = button("Freeze all", self.toggle_freeze, "flat")
        self.g_sessions = Group("Claude sessions", "", self.b_freeze, button("Kill all", self.confirm_kill, "flat-red"),
                                about="sessions")
        self.b_resume_all = button("Resume all", lambda: self.act(self.ctl.resume_all), "flat")
        self.b_dismiss_all = button("Dismiss all", self.confirm_dismiss, "flat")
        self.g_interrupted = Group("Interrupted", "Killed or crashed while working. Resume reopens the conversation in a "
                                                  "terminal and tells Claude to carry on.", self.b_dismiss_all, self.b_resume_all,
                                   about="interrupted")
        self.g_interrupted.hide()
        return [self.g_prompts, self.g_sessions, self.g_interrupted]

    def build_live(self) -> QWidget:
        g = Group("Live", about="live")
        self.r_proxy = g.rows.add(StatusRow("Proxy", "proxy"))
        self.r_traffic = g.rows.add(StatusRow("Claude traffic", "traffic"))
        self.r_exit = g.rows.add(StatusRow("Exit", "pin"))
        self.r_ks = g.rows.add(StatusRow("Kill-switch", "shield"))
        self.r_lan = g.rows.add(StatusRow("LAN", "lan"))
        self.r_wifi = g.rows.add(StatusRow("Wi-Fi", "wifi"))
        self.r_throne = g.rows.add(StatusRow("Throne", "throne"))
        self.r_watchdog = g.rows.add(StatusRow("Watchdog", "bell"))
        return g

    def build_smart(self) -> QWidget:
        g = self.g_smart = Group("When the route drops", about="drop")
        self.c_drop = Combo()
        self.c_drop.addItems(["Freeze, then continue", "Kill, then reopen"])
        self.c_drop.setAccessibleName("Action when the route drops")
        self.c_drop.activated.connect(lambda i: self.set_opt(on_drop="kill" if i == 1 else "freeze"))
        g.rows.add(Row("Action", "", "pause", self.c_drop))
        self.s_fmax = Spin(minimum=1, maximum=120, keyboardTracking=False)
        self.s_fmax.setAccessibleName("Kill after frozen for (minutes)")
        self.fmax_timer = QTimer(self, singleShot=True, interval=700)     # one save for a run of clicks
        self.fmax_timer.timeout.connect(lambda: self.set_opt(freeze_max=self.s_fmax.value() * 60))
        self.s_fmax.valueChanged.connect(lambda _v: self.fmax_timer.start())
        self.row_fmax = g.rows.add(Row("Kill after frozen for (minutes)", "Then the sessions working on a task reopen when "
                                                                          "the route is back", "stop", Stepper(self.s_fmax)))
        self.sw_resume = g.rows.add(SwitchRow("Auto-resume", "Reopen sessions that were killed in the middle of a task and "
                                              "tell Claude to continue", "repeat", lambda on: self.set_opt(auto_resume=on)))
        self.sw_smart = g.rows.add(SwitchRow(routes.TITLE, routes.HELP, "gauge", lambda on: self.set_opt(smart_route=on)))
        self.best: dict = {}
        self.r_best = g.rows.add(Row("", "", "vpn", button("Switch", lambda: self.act(self.ctl.set_profile, self.best["id"]), "go")))
        self.r_best.hide()
        self.r_failover = g.rows.add(Expander("Backup profiles", "Tried in order when the pinned profile stays down", "vpn",
                                              button("Suggest", lambda: self.act(self.ctl.backups_auto), "flat",
                                                     "The fastest ones in Throne's last test, same country first"),
                                              icon_button("add", self.add_failover, "Add a backup profile")))
        self.sw_report = g.rows.add(SwitchRow("Daily report", "", "gauge", lambda on: self.set_opt(daily_report=on)))
        return g

    def build_tokens(self) -> QWidget:
        from .tokens import MODES
        g = Group("Token saver", "A mod for Claude Code in the terminal, the desktop app's Code tab and VS Code: rarely "
                                 "used tools load on demand, long conversations compact between tasks.", about="tokens")
        self.sw_tok = g.rows.add(SwitchRow("Token saver", "", "tokens", self.on_tokens))
        self.c_tmode = Combo()
        self.c_tmode.addItems([m.capitalize() for m in MODES])
        self.c_tmode.setAccessibleName("Token saver mode")
        self.c_tmode.activated.connect(self.on_tokens_mode)
        self.row_tmode = g.rows.add(Row("Mode", "", "gauge", self.c_tmode))
        self.r_tok = g.rows.add(Row("Usage", "", "traffic"))
        self.g_tokens = g
        return g

    def render_tokens(self, s: Snapshot) -> None:
        from .tokens import MODE_HELP, MODES
        tk = s.tokens or {}
        on = self.intent.get("tok", bool(tk.get("enabled")))
        self.sw_tok.set(on)
        self.sw_tok.set_sub("On · new sessions load it, running ones after /reload-plugins" if on else
                            f"Off · {', '.join(tk['others'])} is on instead" if tk.get("others") else "Off")
        mode = self.intent.get("tmode", tk.get("mode") or "auto")
        if not self.c_tmode.view().isVisible():
            self.c_tmode.setCurrentIndex(MODES.index(mode) if mode in MODES else 0)
        self.row_tmode.set_sub(MODE_HELP.get(mode, "") + (f" · now {tk['profile']}" if mode == "auto"
                                                          and tk.get("profile") else ""))
        bits = []
        if tk.get("fresh") and (tk.get("five_hour") is not None or tk.get("seven_day") is not None):
            bits.append(f"5-hour {round(tk.get('five_hour') or 0)}% · weekly {round(tk.get('seven_day') or 0)}%")
        if tk.get("requests"):
            bits.append(f"saving ~{tk['saved']}% · mean context {tok(tk['mean'])}"
                        + (f" (before {tok(tk['baseline'])})" if tk.get("baseline") else "")
                        + f" · {tk['compactions']} compactions")
        self.r_tok.set_sub(" · ".join(bits) or "Shows up after the first answer in a new session")
        self.r_tok.setVisible(on)
        self.g_tokens.rows.lines()

    def on_tokens(self, want: bool) -> None:
        if self.snap:
            self.act(self.ctl.tokens_on if want else self.ctl.tokens_off, intent={"tok": want})

    def on_tokens_mode(self, i: int) -> None:
        from .tokens import MODES
        mode = MODES[i]
        if self.snap and mode != self.intent.get("tmode", self.snap.tokens.get("mode") or "auto"):
            self.act(self.ctl.tokens_mode, mode, intent={"tmode": mode})

    def build_learn(self) -> QWidget:
        from .learn import MODES
        g = Group("Learning", "A mod for Claude Code: it learns your corrections and preferences from each session "
                              "and opens every new conversation with them.", about="learn")
        self.sw_learn = g.rows.add(SwitchRow("Learning", "", "learn", self.on_learn))
        self.c_lmode = Combo()
        self.c_lmode.addItems([m.capitalize() for m in MODES])
        self.c_lmode.setAccessibleName("Learning mode")
        self.c_lmode.activated.connect(self.on_learn_mode)
        self.row_lmode = g.rows.add(Row("Mode", "", "gauge", self.c_lmode))
        self.r_learn = g.rows.add(Row("What it learned", "", "info",
                                      button("Forget everything", self.confirm_learn_reset, "flat-red")))
        self.g_learn = g
        return g

    def render_learn(self, s: Snapshot) -> None:
        from .learn import MODE_HELP, MODES
        ln = s.learn or {}
        on = self.intent.get("learn", bool(ln.get("enabled")))
        self.sw_learn.set(on)
        self.sw_learn.set_sub("On · new sessions load it, running ones after /reload-plugins" if on else
                              f"Off · {', '.join(ln['others'])} is on instead" if ln.get("others") else "Off")
        mode = self.intent.get("lmode", ln.get("mode") or "on")
        if not self.c_lmode.view().isVisible():
            self.c_lmode.setCurrentIndex(MODES.index(mode) if mode in MODES else 0)
        self.row_lmode.set_sub(MODE_HELP.get(mode, ""))
        bits = [f"{ln.get('in_use', 0)} rules in use" + (f", {ln['waiting']} waiting" if ln.get("waiting") else "")]
        if ln.get("sessions"):
            bits.append(f"from {ln['sessions']} sessions")
        t = ln.get("trend")
        if t:
            bits.append(f"corrections per 10 messages {t.get('first')} → {t.get('lately')}")
        top = [r["text"] for r in (ln.get("rules") or []) if r.get("inUse")][:3]
        self.r_learn.set_sub(" · ".join(bits) + ("\n" + "\n".join(f"• {x}" for x in top) if top else
                             "\nNothing yet: corrections, stops and what you ask Claude to remember turn into rules"))
        self.row_lmode.setVisible(on)
        self.r_learn.setVisible(on)
        self.g_learn.rows.lines()

    def on_learn(self, want: bool) -> None:
        if self.snap:
            self.act(self.ctl.learn_on if want else self.ctl.learn_off, intent={"learn": want})

    def on_learn_mode(self, i: int) -> None:
        from .learn import MODES
        mode = MODES[i]
        if self.snap and mode != self.intent.get("lmode", self.snap.learn.get("mode") or "on"):
            self.act(self.ctl.learn_mode, mode, intent={"lmode": mode})

    def confirm_learn_reset(self) -> None:
        if Ask(self, "Forget everything it learned?", "Every rule goes, including the ones you set. Running sessions "
               "drop them at their next message. This cannot be undone.", "Forget", "red").exec():
            self.act(self.ctl.learn_reset)

    def build_stability(self) -> list[QWidget]:
        self.g_stab = Group("Stability", "Last 24 hours", card=False, about="stability")
        grid = QGridLayout()
        grid.setSpacing(8)
        self.tiles = {}
        for i, (key, text) in enumerate((("up", "Uptime"), ("med", "Median latency"), ("p95", "p95 latency"), ("drops", "Drops"))):
            box = QFrame(objectName="card")
            bv = QVBoxLayout(box)
            bv.setContentsMargins(12, 9, 6, 9)
            bv.setSpacing(1)
            self.tiles[key] = label("—", "stat-value")
            bv.addWidget(self.tiles[key])
            bv.addWidget(label(text, "dim"))
            grid.addWidget(box, 0, i)
            grid.setColumnStretch(i, 1)
        self.g_stab.v.addLayout(grid)
        card = QFrame(objectName="card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(14, 11, 14, 9)
        legend = QHBoxLayout()
        legend.setSpacing(5)
        for color, text in (("#2ec27e", "uptime per hour"), ("#3584e4", "latency")):
            d = QFrame(styleSheet=f"background: {color}; border-radius: 4px;")
            d.setFixedSize(8, 8)
            legend.addWidget(d)
            legend.addWidget(label(text, "dim"))
            legend.addSpacing(8)
        legend.addStretch()
        cv.addLayout(legend)
        self.chart = UptimeChart()
        cv.addWidget(self.chart)
        axis = QHBoxLayout()
        for i, text in enumerate(("24 h ago", "12 h", "now")):
            if i:
                axis.addStretch()
            axis.addWidget(label(text, "dim"))
        cv.addLayout(axis)
        self.g_stab.v.addWidget(card)
        self.g_profiles = Group("Profiles", "Uptime of each profile Claude used", about="profiles")
        self.g_profiles.hide()
        return [self.g_stab, self.g_profiles]

    def build_usage(self) -> QWidget:
        self.g_usage = Group("Token use", "Counting…", card=False, about="usage")
        card = QFrame(objectName="card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(14, 11, 14, 9)
        self.day_bars = DayBars()
        cv.addWidget(self.day_bars)
        self.day_axis = QHBoxLayout()
        self.day_axis.setSpacing(0)
        cv.addLayout(self.day_axis)
        self.g_usage.v.addWidget(card)
        self.projects_card = QFrame(objectName="card")
        self.projects = Rows(self.projects_card)
        self.projects_card.hide()
        self.g_usage.v.addWidget(self.projects_card)
        return self.g_usage

    def _load_usage(self) -> None:
        try:
            u = usage.report()
        except Exception as e:  # noqa: BLE001
            u = {"error": str(e)}
        self.later(self._show_usage, u)

    def _show_usage(self, u: dict) -> None:
        if u == self.usage_shown:
            return
        self.usage_shown = u
        self.g_usage.set_desc(usage.summary(u))
        if "error" in u:
            return
        self.day_bars.set(u["days"], u["daily"])
        while (it := self.day_axis.takeAt(0)) is not None:
            it.widget().deleteLater()
        for d in u["days"]:
            lb = label(usage.day_name(d, brief=True), "dim")
            lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.day_axis.addWidget(lb, 1)
        for r in self.usage_rows:
            self.projects.drop(r)
        self.usage_rows = []
        self.projects_card.setVisible(bool(u["projects"]))
        for x in u["projects"][:6]:
            r = Row(x["name"], f"{usage.short(x['cached'])} more read from the cache", "tokens", Badge(usage.short(x["used"])))
            r.setToolTip(x["path"])
            self.usage_rows.append(self.projects.add(r))

    def build_phone(self) -> QWidget:
        self.g_phone = Group("Phone", "Watch and control this lock from the Claude Lock app on your phone. Direct and "
                                      "encrypted: no cloud, no website.", about="phone")
        self.sw_phone = self.g_phone.rows.add(SwitchRow(
            "Phone access", "", "phone", lambda on: self.act(self.ctl.phone_enable, on, intent={"phone": on})))
        self.g_phone.rows.add(Row("Pair a phone", "Shows a QR code to scan with the app", "add", Glyph("next", 12),
                                  on_click=self.pair_dialog))
        self.sw_control = self.g_phone.rows.add(SwitchRow(
            remote.TITLE, remote.HELP, "terminal", lambda on: self.act(self.ctl.phone_control, on, intent={"control": on})))
        self.b_tail = Badge("…")
        self.b_tail.hide()
        self.r_tail = self.g_phone.rows.add(Row(tailnet.TITLE, tailnet.HELP, "vpn", self.b_tail, Glyph("next", 12),
                                                on_click=self.tailscale_dialog))
        self.tail_at = 0.0
        self.r_tasks = self.g_phone.rows.add(Row(tasks.TITLE, tasks.HELP, "folder", Glyph("next", 12), on_click=self.tasks_dialog))
        return self.g_phone

    def build_telegram(self) -> QWidget:
        self.tg_badge = Badge("not set up")
        g = Group("Telegram", "Your own bot: alerts on your phone and /cl commands. Create one with @BotFather; the bot stays "
                              "yours for anything else.", self.tg_badge, about="telegram")
        self.r_bot = g.rows.add(Expander("Bot", "Not set up", "send"))

        def field(title: str, *extra: QWidget, secret: bool = False) -> tuple[QLineEdit, QLabel]:
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(14, 8, 12, 8)
            v.setSpacing(4)
            t, e = label(title, "sub", True), QLineEdit()
            e.setAccessibleName(title)
            if secret:
                e.setEchoMode(QLineEdit.EchoMode.Password)
            h = QHBoxLayout()
            h.addWidget(e, 1)
            for x in extra:
                h.addWidget(x)
            v.addWidget(t)
            v.addLayout(h)
            self.r_bot.rows.add(w)
            return e, t
        self.e_token, self.l_token = field("Bot token (from @BotFather)", button("Check", self.tg_check, "flat"), secret=True)
        self.e_chats, _ = field("Chat IDs (comma separated)", button(
            "Detect", self.tg_detect, "flat", "Send /start to your bot from Telegram, then press this"))
        self.e_tgproxy, _ = field("Proxy for Telegram (optional, e.g. http://127.0.0.1:2080)")
        self.e_forward, _ = field("Command for other messages (optional, PowerShell, gets $env:TG_TEXT, $env:TG_CHAT)")
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(14, 8, 12, 8)
        h.addStretch()
        self.b_tg_forget = button("Remove", lambda: self.act(self.ctl.telegram_forget), "flat-red")
        self.b_tg_test = button("Send test", lambda: self.act(self.ctl.telegram_test))
        for b in (self.b_tg_forget, self.b_tg_test, button("Save", self.tg_save, "go")):
            h.addWidget(b)
        self.r_bot.rows.add(w)
        self.sw_tg = g.rows.add(SwitchRow("Alerts", "Drops, freezes, kills, resumes, failovers, exit country", "bell",
                                          lambda on: self.act(self.ctl.telegram_setup, alerts=on, intent={"tg": on})))
        self.sw_tglisten = g.rows.add(SwitchRow("Answer /cl commands", self.LISTEN_SUB, "terminal",
                                                lambda on: self.act(self.ctl.telegram_setup, listen=on, intent={"tgl": on})))
        return g

    def build_activity(self) -> QWidget:
        self.g_activity = Group("Activity", about="activity")
        return self.g_activity

    # ---------- polling ----------
    def poll_now(self) -> None:
        if self.polling:               # a slow check (proxy down) must not pile up threads
            return
        self.polling = True
        self.last_poll = time.time()
        threading.Thread(target=self._poll, daemon=True).start()

    def _tick(self) -> None:
        """Claude Lock was updated under us: an old window would misread what the new code does, so
        start again on it, once the files have stopped changing."""
        now, before = _code_stamp(), self.code_seen
        self.code_seen = now
        if now and now == before != self.code_stamp and not self.pending:
            self.tick.stop()
            return self.restart()
        if self.isVisible() or self.pending or time.time() - self.last_poll > POLL_HIDDEN:
            self.poll_now()

    def restart(self) -> None:
        self.server.close()                            # or the new window would only wake this one up
        popen_detached([system.python(window=True), "-I", "-m", "claudelock.gui_win",
                        *([] if self.isVisible() else ["--hidden"])])
        self.quit()

    # ---------- the icon beside the clock ----------
    def set_tray(self) -> None:
        want = self.ctl.cfg.tray and not os.environ.get("CLAUDE_LOCK_SHOT") and QSystemTrayIcon.isSystemTrayAvailable()
        if want and not self.tray:
            self.tray_items = QMenu(self)
            self.tray = QSystemTrayIcon(self)
            self.tray.setContextMenu(self.tray_items)
            self.tray.activated.connect(lambda why: self.front() if why == QSystemTrayIcon.ActivationReason.Trigger else None)
            self.tray_view = None
            self.render_tray()
            self.tray.show()
        elif not want and self.tray:
            self.tray.hide()
            self.tray = None

    def render_tray(self) -> None:
        view = traymenu.menu(self.snap, self.ctl.cfg, bool(self.intent.get("lock")))
        if not self.tray or view == self.tray_view or self.tray_items.isVisible():    # an open menu stays as it is
            return
        self.tray_view = view
        level, text, items = view
        self.tray.setIcon(tray_icon(level))
        self.tray.setToolTip(f"Claude Lock\n{text}")
        for sub in self.tray_items.findChildren(QMenu):
            sub.deleteLater()
        self.tray_items.clear()
        self._fill(self.tray_items, items)

    def _fill(self, menu: QMenu, items: list) -> None:
        for e in items:
            words = e.text.replace("&", "&&")
            if not words:
                menu.addSeparator()
            elif e.items:
                self._fill(menu.addMenu(words), e.items)
            else:
                a = menu.addAction(words)
                a.setEnabled(bool(e.key))
                a.setCheckable(e.on is not None)
                a.setChecked(bool(e.on))
                a.triggered.connect(lambda _c=False, k=e.key: self.tray_pick(k))

    def on_tray(self, on: bool) -> None:
        self.set_opt(tray=on)
        self.set_tray()

    def leave(self) -> None:
        self.leaving = True
        self.close()

    def quit(self) -> None:
        if self.tray:
            self.tray.hide()                           # or Windows leaves a dead icon there
        QApplication.quit()

    def closeEvent(self, e) -> None:
        if self.leaving or not self.tray:
            e.accept()
            return self.quit()
        e.ignore()
        self.hide()
        hint = STATE_DIR / "tray-hint"
        if not hint.exists():
            hint.parent.mkdir(parents=True, exist_ok=True)
            hint.touch()
            self.tray.showMessage("Claude Lock is still here", "Its icon is beside the clock: Quit is in its menu. "
                                  "Protection → Icon beside the clock turns this off.")

    def refresh_sessions(self) -> None:
        """Re-read only the sessions (milliseconds, no network) and redraw: freeze, thaw, busy/idle
        show up at once instead of waiting for the next full status check."""
        if self.sessions_busy or not self.snap:
            return
        self.sessions_busy = True

        def work():
            try:
                found = sessions.live(), sessions.frozen_state()
            except Exception:  # noqa: BLE001  (the full check reports what is wrong)
                found = None
            self.later(done, found)

        def done(found):
            self.sessions_busy = False
            if found and self.snap:
                self.render(dataclasses.replace(self.snap, sessions=found[0], frozen=found[1]))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self) -> None:
        try:
            s = self.ctl.snapshot()
        except Exception as e:  # noqa: BLE001  (keep the window alive whatever happens)
            self.later(self.toast, f"Status failed: {e}")
        else:
            self.later(self.show_poll, s)
        finally:
            self.polling = False

    def show_poll(self, s: Snapshot) -> None:
        self.hero.spark.push(s.proxy.ms if s.proxy and s.proxy.ok else None)
        self.render(s)
        self.connect_on_open(s)

    def _clock(self) -> None:
        if self.snap:
            self.wtitle.setText(f"Updated {ago(self.snap.at)}")
        if self.isVisible():
            self.refresh_sessions()

    # ---------- rendering ----------
    def render(self, s: Snapshot) -> None:
        self.snap = s
        self.render_hero(s)
        self.render_protection(s)
        self.render_smart()
        self.render_tokens(s)
        self.render_learn(s)
        self.render_telegram(s)
        if time.time() - self.phone_at > 15:
            self.phone_at = time.time()
            self.render_phone()
        self.render_failover()
        self.render_profile(s)
        self.render_live(s)
        self.render_prompts(s)
        self.render_sessions(s)
        if time.time() - self.stab_at > 60:
            self.stab_at = time.time()
            threading.Thread(target=self._load_stability, daemon=True).start()
        if time.time() - self.usage_at > 60:
            self.usage_at = time.time()
            threading.Thread(target=self._load_usage, daemon=True).start()
        self.render_activity()
        self.render_tray()
        if s.busy and not self.pending:              # started from another window, the TUI or the phone
            self.show_banner(f"{s.busy.get('msg', 'Working')} (from elsewhere)")
        elif not self.pending:
            self.banner.hide()

    def show_banner(self, text: str) -> None:
        self.banner_text.setText(text)
        self.banner.show()

    def render_hero(self, s: Snapshot) -> None:
        level, title, detail = s.health
        chips = []
        if s.proxy:
            chips.append(f"● {s.proxy.ms:.0f} ms" if s.proxy.ok else "● proxy down")
        if s.wifi_lock:
            w = s.wifi
            chips.append(f"{s.link_name} · {w.name}" if w and w.connected else f"{s.link_name} offline")
        d = s.link(s.default_iface)
        if d:
            chips.append(("LAN" if d.kind == "ethernet" else "Wi-Fi") + " for the rest")
        if s.sessions:
            chips.append(f"{len(s.sessions)} session{'s' if len(s.sessions) != 1 else ''}")
        self.hero.set(level, title, detail or (f"Claude goes through {s.profile.name}" if s.profile else ""), chips)
        self.hero.set_connect("Connecting…" if self.intent.get("lock") else s.connect_label if s.throne_installed
                              else helptext.GET_THRONE, "lock" not in self.intent)

    def render_protection(self, s: Snapshot) -> None:
        it = self.intent
        lock_on = it.get("lock", s.lock_state != "off")
        self.sw_lock.set(lock_on)
        self.sw_lock.sw.setEnabled(s.throne_installed)
        self.sw_lock.set_sub("Throne was not found: install it, or set throne_dir in the config file" if not s.throne_installed
                             else "⚠ Partly on. Repair puts the missing parts back" if s.lock_state == "partial"
                             else self.LOCK_SUB)
        link = it.get("link", s.link_kind if s.wifi_lock else None)
        for row, kind, idle in ((self.sw_wifi, "wifi", "Claude over Wi-Fi, the LAN for downloads and video"),
                                (self.sw_lan, "ethernet", "Claude on the cable, everything else over Wi-Fi")):
            name = "Wi-Fi" if kind == "wifi" else "LAN"
            mine = link == kind
            row.set(mine)
            row.sw.setEnabled((lock_on or mine) and bool(s.first(kind)))
            if mine:
                w = s.wifi
                other = s.link(s.default_iface)
                o = ("LAN" if other.kind == "ethernet" else "Wi-Fi") if other and other.iface != s.wifi_lock else f"{name} too"
                row.set_sub(f"Claude → {name} ({w.name if w and w.connected else 'not connected'})  ·  everything else → {o}")
            else:
                row.set_sub(f"No {name} card" if not s.first(kind) else "Turn the Claude lock on first" if not s.rule else idle)
        self.sw_ks.set(it.get("ks", bool(s.killswitch)))
        self.sw_ks.set_sub(f"On: {system.KS_BY} rejects any packet that tries to reach Anthropic directly" if s.killswitch
                           else "⚠ Missing. Switch it on again to repair" if s.ks_wanted and s.killswitch is False
                           else f"{system.KS_TOOL} rule that blocks leaks even if an app ignores the proxy")

    def render_smart(self) -> None:
        cfg = self.ctl.cfg
        if not self.c_drop.view().isVisible():
            self.c_drop.setCurrentIndex(1 if cfg.on_drop == "kill" else 0)
        if not self.fmax_timer.isActive() and not self.s_fmax.lineEdit().isModified():
            self.s_fmax.blockSignals(True)
            self.s_fmax.setValue(max(1, cfg.freeze_max // 60))
            self.s_fmax.blockSignals(False)
        self.row_fmax.setVisible(cfg.on_drop != "kill")
        self.g_smart.rows.lines()
        self.sw_resume.set(cfg.auto_resume)
        self.sw_smart.set(cfg.smart_route)
        self.best = routes.brief(cfg)["suggest"] or {}
        if self.best and s.profile and s.profile.id != self.best["from"]:
            self.best = {}
        self.r_best.setVisible(bool(self.best))
        if self.best:
            self.r_best.title.setText(f"{self.best['drops']} drops within an hour. Better: {self.best['name']}")
            self.r_best.set_sub(self.best["text"])
        self.sw_auto.set(cfg.auto_connect)
        self.sw_tray.set(cfg.tray)
        self.sw_report.set(cfg.daily_report)
        self.sw_report.set_sub(f"Uptime, drops and latency every day at {cfg.daily_report_hour}:00, here and in Telegram")

    def render_profile(self, s: Snapshot) -> None:
        prof = s.profile
        if prof:
            self.row_profile.title.setText(prof.name)
            self.row_profile.set_sub(f"#{prof.id} · {prof.group} · {prof.server}" + (f":{prof.port}" if prof.port else ""))
            for b, t in zip(self.badges, (prof.proto, prof.core)):
                b.set(t)
        else:
            self.row_profile.title.setText("No profile chosen")
            self.row_profile.set_sub("Pick the Throne profile Claude should use")
        for b in self.badges:
            b.setVisible(bool(prof))
        self.row_sync.set_sub(f"⚠ The {s.link_name} binding is not on this profile. Sync to fix it"
                              if s.wifi_lock and not s.wifi_bound_ok else self.SYNC_SUB)
        self.b_sync.setEnabled(bool(s.rule))

    def render_live(self, s: Snapshot) -> None:
        cfg = self.ctl.cfg
        if s.proxy is None:
            self.r_proxy.set("off", "Checking…")
        elif s.proxy.ok:
            self.r_proxy.set("ok", f"Live · {s.proxy.ms:.0f} ms to {cfg.check_url.split('/')[2]}")
        else:
            self.r_proxy.set("bad", f"Down · {s.proxy.error}")
        if not sum(s.claude_conns.values()):
            self.r_traffic.set("off", "No open connections to the Claude server right now" + system.no_conns_note(s.profile))
        else:
            parts = ", ".join(f"{n} via {k or 'default route'}" for k, n in s.claude_conns.items())
            if s.wifi_lock:
                good = set(s.claude_conns) == {s.wifi_lock}
                self.r_traffic.set("ok" if good else "warn", f"{parts}  ·  " + (
                    f"verified: {s.link_name} only" if good else f"not all on {s.link_name} yet"))
            else:
                self.r_traffic.set("ok", parts)
        if s.direct:
            self.r_traffic.set("bad", f"{s.direct} connection(s) reach Anthropic without the proxy!")
        ex = s.exit or {}
        if ex.get("ip"):
            self.r_exit.set("bad" if ex.get("bad") else "ok", f"{ex.get('country')} · {ex.get('ip')} · Cloudflare "
                            f"{ex.get('colo')} · {ago(ex.get('at', 0))}" + ("  ·  BLOCKED REGION" if ex.get("bad") else ""))
        else:
            self.r_exit.set("off", "Not checked yet (menu → Check exit IP now)")
        self.r_ks.set("ok" if s.killswitch else "warn" if s.ks_wanted and s.killswitch is False else "off",
                      "Active: direct packets to Anthropic rejected" if s.killswitch else
                      "Cannot tell right now" if s.killswitch is None else "Not loaded")
        for row, kind in ((self.r_lan, "ethernet"), (self.r_wifi, "wifi")):
            ln = next((x for x in s.links if x.kind == kind), None)
            if not ln:
                row.set("off", "No device")
            elif not ln.connected:
                row.set("off", f"Disconnected · {ln.iface}")
            else:
                row.set("ok", " · ".join([ln.name, *([f"{ln.signal}%"] if ln.signal is not None else []), ln.ip,
                                          *(["default route"] if ln.iface == s.default_iface else []),
                                          *(["carries Claude"] if s.wifi_lock == ln.iface else [])]))
        if not s.throne_installed:
            self.r_throne.set("off", "Not installed")
        else:
            self.r_throne.set("ok" if s.throne_running else "bad",
                              ("Running" if s.throne_running else "Stopped") + f" · route profile {s.route_profile}")
        self.r_watchdog.set(*s.watchdog_view(cfg.interval))

    def render_activity(self) -> None:
        evs = events(8)
        key = [(e["t"], e["msg"]) for e in evs]
        if key != self.ev_key:
            self.ev_key = key
            for r, _at, _t in self.activity_rows:
                self.g_activity.rows.drop(r)
            self.activity_rows = []
            if not evs:
                r = Row("Nothing yet", "Actions and watchdog alerts show up here")
                self.activity_rows.append((self.g_activity.rows.add(r), 0, None))
            for e in evs:
                t = label("", "dim")
                t.setToolTip(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["t"])))
                r = Row(e["msg"], "", EVENT_ICON.get(e["kind"], "info"), t)
                self.activity_rows.append((self.g_activity.rows.add(r), e["t"], t))
        for _r, at, t in self.activity_rows:
            if t:
                t.setText(ago(at))

    def render_prompts(self, s: Snapshot) -> None:
        self.g_prompts.setVisible(bool(s.prompts))
        key = [p["key"] for p in s.prompts]
        if key == self.prompt_key:
            return
        self.prompt_key = key
        for r in self.prompt_rows:
            self.g_prompts.rows.drop(r)
        self.prompt_rows = []
        for p in s.prompts:
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(14, 12, 14, 12)
            v.addWidget(label(p["label"], "title"))
            q = label(p["question"], "mono", True)
            q.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.addWidget(q)
            if p.get("options"):
                v.addWidget(label("Approve = " + p["options"][0], "dim", True))
            h = QHBoxLayout()
            h.addStretch()
            h.addWidget(button("Deny", lambda k=p["id"]: self.act(self.ctl.answer_prompt, k, False), "red"))
            h.addWidget(button("Approve", lambda k=p["id"]: self.act(self.ctl.answer_prompt, k, True), "go"))
            v.addLayout(h)
            self.prompt_rows.append(self.g_prompts.rows.add(w))

    def render_sessions(self, s: Snapshot) -> None:
        frozen = any(x.frozen for x in s.sessions)
        self.b_freeze.setText("Unfreeze all" if frozen else "Freeze all")
        self.b_freeze.setEnabled(bool(s.sessions))
        n = len(s.sessions)
        self.g_sessions.set_desc(f"{n} running" if n else "None running")
        self.g_sessions.card.setVisible(bool(n))
        doing = {pid: what for pid, what in self.session_ops.values()}
        key = [(x.pid, x.status, x.frozen, x.label, x.context, x.last_prompt, doing.get(x.pid)) for x in s.sessions]
        if key != self.session_key:
            self.session_key = key
            opened = {pid for pid, r in self.session_rows if r.open}
            for _pid, r in self.session_rows:
                self.g_sessions.rows.drop(r)
            self.session_rows = []
            for x in s.sessions:
                r = self._session(x, doing.get(x.pid, ""))
                r.expand(x.pid in opened)
                self.session_rows.append((x.pid, self.g_sessions.rows.add(r)))

        rest = s.interrupted + [{"id": o.id, "label": o.label, "cwd": o.cwd, "why": "died while working",
                                 "killed": o.updated, "working": True} for o in s.orphans]
        self.g_interrupted.setVisible(bool(rest))
        self.b_resume_all.setVisible(len(rest) > 1)
        self.b_dismiss_all.setVisible(len(rest) > 1)
        ikey = [(d["id"], d.get("killed")) for d in rest]
        if ikey != self.int_key:
            self.int_key = ikey
            for r, _d in self.int_rows:
                self.g_interrupted.rows.drop(r)
            self.int_rows = []
            for d in rest:
                tags = ([Badge("mid-task", "amber")] if d.get("working") else []) \
                    + ([Badge("auto", "blue")] if d.get("auto") else [])
                r = Row(d.get("label") or d["id"][:8], "…", "pause", *tags,
                        button("Dismiss", lambda sid=d["id"]: self.act(self.ctl.dismiss_session, sid), "flat"),
                        button("Resume", lambda sid=d["id"]: self.act(self.ctl.resume_session, sid), "go"))
                self.int_rows.append((self.g_interrupted.rows.add(r), d))
        for r, d in self.int_rows:
            r.set_sub(f"{d.get('cwd', '').replace(str(Path.home()), '~', 1)} · {d.get('why', '')} · {ago(d.get('killed', 0))}")

    def _session(self, x, doing: str) -> Expander:
        tag = Badge(doing.lower(), "blue") if doing else Badge("frozen", "blue") if x.frozen else Badge("working", "amber") if x.status == "busy" else \
            Badge("idle", "green") if x.status == "idle" else Badge("?")
        r = Expander(x.label, f"{x.short_cwd} · {x.where}", "terminal" if x.where == "terminal" else "edit", tag)
        det = [("Folder", x.short_cwd), ("Where", f"{x.where} · PID {x.pid}"), ("Session", x.id or "—"),
               ("Started", ago(x.started) if x.started else "—")]
        if x.model:
            det.append(("Model", x.model))
        if x.context:
            det.append(("Context", f"{tok(x.context)} tokens now · {tok(x.tokens_out)} written so far"))
        if x.last_prompt:
            t = " ".join(x.last_prompt.split())
            det.append(("Last prompt", t if len(t) < 240 else t[:239] + "…"))
        for k, v in det:
            dr = Row(k, v)
            dr.title.setObjectName("sub")
            dr.sub.setObjectName("")
            dr.sub.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            r.rows.add(dr)
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(14, 8, 12, 8)
        h.addStretch()
        fz = button(doing or ("Unfreeze" if x.frozen else "Freeze"), lambda pid=x.pid, f=x.frozen: self.session_act(
            self.ctl.thaw_session if f else self.ctl.freeze_session, pid, "Unfreezing…" if f else "Freezing…"))
        fz.setEnabled(not doing)
        h.addWidget(fz)
        h.addWidget(button("Open folder", lambda c=x.cwd: self.open_folder(c)))
        h.addWidget(button("Kill", lambda pid=x.pid: self.session_act(self.ctl.kill_session, pid, "Killing…"), "red"))
        r.rows.add(w)
        return r

    def render_failover(self) -> None:
        cfg = self.ctl.cfg
        key = (tuple(cfg.failover_profiles), cfg.failover_after)
        if key == self.fo_key:
            return
        self.fo_key = key
        for r in self.fo_rows:
            self.r_failover.rows.drop(r)
        self.fo_rows = []
        names = {p.id: p for p in self.ctl.throne.profiles()}
        lst = cfg.failover_profiles
        self.r_failover.head.set_sub(f"{len(lst)} backup(s), switch after {cfg.failover_after} s down" if lst else
                                     "None. Add profiles to try when the pinned one stays down")
        for i, pid in enumerate(lst):
            p = names.get(pid)
            self.fo_rows.append(self.r_failover.rows.add(Row(
                f"{i + 1}. {p.name if p else pid}", f"{p.proto} · {p.server}" if p else "missing in Throne", "",
                icon_button("remove", lambda pid=pid: self.set_opt(
                    failover_profiles=[x for x in self.ctl.cfg.failover_profiles if x != pid]), "Remove"))))

    def _load_stability(self) -> None:
        try:
            h = self.ctl.history(24)
            hours = self.ctl.hourly(h, 24)
            per = self.ctl.per_profile(h) if h else []
            drops = sum(1 for e in events(500) if e["kind"] == "down" and time.time() - e["t"] < 86400)
        except Exception as e:  # noqa: BLE001
            return self.later(self.toast, f"History failed: {e}")
        self.later(self._show_stability, h, hours, per, drops)

    def _tile(self, key: str, text: str, level: str = "") -> None:
        self.tiles[key].setText(text)
        color = {"ok": C["green"], "warn": C["amber"], "bad": C["red"]}.get(level, C["text"])
        self.tiles[key].setStyleSheet(f"color: {color};")

    def _show_stability(self, h, hours, per, drops) -> None:
        self.chart.set(hours)
        for r in self.stab_rows:
            self.g_profiles.rows.drop(r)
        self.stab_rows = []
        self.g_profiles.setVisible(bool(h and per))
        if not h:
            self.g_stab.set_desc("No history yet: the watchdog records one line per minute")
            for k in self.tiles:
                self._tile(k, "—")
            return
        ok, fail = sum(d["ok"] for d in h), sum(d["fail"] for d in h)
        up = ok / max(1, ok + fail)
        ms = sorted(d["ms"] for d in h if d.get("ms"))
        covered = sum(1 for b in hours if b["up"] is not None)
        self.g_stab.set_desc(f"Last 24 hours · {covered} h with data · hover a bar for details")
        self._tile("up", f"{100 * up:.2f}%" if up < 1 else "100%", "ok" if up >= 0.99 else "warn" if up >= 0.9 else "bad")
        if ms:
            self._tile("med", f"{ms[len(ms) // 2]} ms")
            p95 = ms[min(len(ms) - 1, int(len(ms) * .95))]
            self._tile("p95", f"{p95} ms", "ok" if p95 < 1000 else "warn" if p95 < 2500 else "bad")
        self._tile("drops", str(drops), "ok" if not drops else "warn" if drops < 3 else "bad")
        cur = self.snap.profile.id if self.snap and self.snap.profile else None
        for x in per[:6]:
            pu = x["up"]
            self.stab_rows.append(self.g_profiles.rows.add(Row(
                x["name"], f"{x['checks']} checks" + (f" · {round(x['ms'])} ms average" if x["ms"] else ""), "vpn",
                *([Badge("in use", "blue")] if x["id"] == cur else []),
                Badge(f"{100 * pu:.2f}%" if pu < 1 else "100%", "green" if pu >= 0.99 else "amber" if pu >= 0.9 else "red"))))

    # ---------- phone ----------
    def render_phone(self) -> None:
        def work():
            try:
                d = self.ctl.phone_status()
            except Exception as e:  # noqa: BLE001
                return self.later(self.toast, f"Phone status failed: {e}")
            self.later(self._show_phone, d)
        threading.Thread(target=work, daemon=True).start()

    def render_tailscale(self, then=None) -> None:
        """Asks Tailscale itself, so not with every refresh of the window."""
        self.tail_at = time.monotonic()

        def work():
            d = self.ctl.tailscale_status()
            self.later(self._show_tailscale, d)
            if then:
                self.later(then, d)
        threading.Thread(target=work, daemon=True).start()

    def _show_tailscale(self, d: dict) -> None:
        self.r_tail.set_sub(d["busy"] or d["summary"])
        self.b_tail.setVisible(d["state"] == "on")
        self.b_tail.set(*(("ready", "green") if d["ready"] else ("connected", "blue")))

    def _show_phone(self, d: dict) -> None:
        if time.monotonic() - self.tail_at > 60:
            self.render_tailscale()
        self.render_tasks()
        self.sw_phone.set(self.intent.get("phone", d["enabled"]))
        self.sw_control.set(self.intent.get("control", d["control"]["on"]))
        self.sw_control.set_sub(remote.MISSING if d["control"]["on"] and not d["control"]["ready"] else remote.HELP)
        self.sw_phone.set_sub(
            (f"Running · port {d['port']} · {', '.join(d['addresses'])}" if d["running"] else
             "On, but the service is not running") if d["enabled"] else "Off: nothing listens for the phone")
        key = [(x["id"], int(x["last_seen"] // 60)) for x in d["devices"]]
        if key == self.dev_key:
            return
        self.dev_key = key
        for r in self.dev_rows:
            self.g_phone.rows.drop(r)
        self.dev_rows = []
        for x in d["devices"]:
            seen = f"last seen {ago(x['last_seen'])}" + (f" from {x['last_ip']}" if x.get("last_ip") else "") \
                if x["last_seen"] else "not connected yet"
            self.dev_rows.append(self.g_phone.rows.add(Row(
                x["name"], f"Paired {ago(x['created'])} · {seen}", "phone",
                icon_button("trash", lambda i=x["id"]: self.act(self.ctl.phone_unpair, i), "Remove this phone"))))

    # ---------- Telegram ----------
    def render_telegram(self, s: Snapshot) -> None:
        t = s.telegram or {}
        key = (t.get("token"), tuple(t.get("chats", [])), t.get("forward"), t.get("proxy"))
        if key != self.tg_key:           # refill the fields only when the saved values changed
            self.tg_key = key
            self.e_token.clear()
            self.e_chats.setText(", ".join(t.get("chats", [])))
            self.e_forward.setText(t.get("forward", ""))
            self.e_tgproxy.setText(t.get("proxy", ""))
        self.l_token.setText("Bot token (from @BotFather)" + (f"  ·  saved: {t['token']}" if t.get("token") else ""))
        setup = bool(t.get("has_token") and t.get("chats"))
        bits = (["@" + t["bot"]] if t.get("bot") else []) + ([f"{len(t['chats'])} chat(s)"] if t.get("chats") else [])
        self.r_bot.head.set_sub(" · ".join(bits) if bits else "Not set up: paste the token from @BotFather")
        self.b_tg_forget.setVisible(bool(t.get("has_token")))
        self.b_tg_test.setEnabled(setup)
        self.sw_tg.set(self.intent.get("tg", bool(t.get("alerts"))))
        self.sw_tg.sw.setEnabled(setup)
        self.sw_tglisten.set(self.intent.get("tgl", bool(t.get("listen"))))
        self.sw_tglisten.sw.setEnabled(setup)
        self.sw_tglisten.set_sub("✗ " + t["error"] if t.get("error") else self.LISTEN_SUB)
        self.tg_badge.set(*(("error", "red") if t.get("error") else ("not set up", "") if not setup else
                            ("listening", "green") if t.get("listening") else ("alerts on", "blue") if t.get("alerts") else
                            ("off", "")))

    def _chat_list(self) -> list[str]:
        return [c.strip() for c in self.e_chats.text().replace(" ", ",").split(",") if c.strip()]

    def tg_save(self) -> None:
        self.act(self.ctl.telegram_setup, self.e_token.text().strip() or None, self._chat_list(), None, None,
                 self.e_forward.text(), self.e_tgproxy.text())

    def tg_check(self) -> None:
        token = self.e_token.text().strip()
        if not token:
            return self.toast("Paste the token first (or Save to keep the current one)")

        def work():
            try:
                msg = f"✓ Token works: @{self.ctl.telegram_check(token)}. Now send /start to it and press Detect"
            except OpError as e:
                msg = f"✗ {e}"
            self.later(self.toast, msg, 7)
        threading.Thread(target=work, daemon=True).start()

    def tg_detect(self) -> None:
        token = self.e_token.text().strip() or None

        def work():
            try:
                found = self.ctl.telegram_detect(token)
            except OpError as e:
                return self.later(self.toast, f"✗ {e}", 7)
            self.later(done, found)

        def done(found):
            if not found:
                return self.toast("Nobody wrote to the bot yet: send it /start from Telegram, then press Detect again", 8)
            have = self._chat_list()
            self.e_chats.setText(", ".join(have + [f["id"] for f in found if f["id"] not in have]))
            self.toast("Found " + ", ".join(f"{f['name'] or f['id']}" for f in found) + ". Press Save", 7)
        threading.Thread(target=work, daemon=True).start()

    # ---------- actions ----------
    def toast(self, msg: str, timeout: int = 4) -> None:
        self.toast_queue.append((msg, timeout))
        if not self.toast_box.isVisible():
            self._next_toast()

    def _next_toast(self) -> None:
        if not self.toast_queue:
            self.toast_box.hide()
            return
        msg, timeout = self.toast_queue.popleft()
        self.toast_text.setText(msg)
        self.toast_box.show()
        self.toast_box.raise_()
        self._place_toast()
        self.toast_timer.start(int(timeout * 1000))

    def _place_toast(self) -> None:
        root = self.centralWidget()
        w = min(root.width() - 40, self.toast_text.fontMetrics().horizontalAdvance(self.toast_text.text()) + 44)
        h = max(36, self.toast_text.heightForWidth(w - 36) + 16)
        self.toast_box.setGeometry((root.width() - w) // 2, root.height() - h - 18, w, h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.toast_box.isVisible():
            self._place_toast()

    def act(self, fn, *args, intent: dict | None = None, **kw) -> None:
        """Start the action in its own background process; the window stays usable. A newer
        Throne action replaces a running one, and the banner's Cancel stops it."""
        try:
            oid = self.ctl.start_op(fn.__name__, args, kw)
        except OpError as e:
            self.toast(f"✗ {e}")
            if self.snap:
                self.render(self.snap)          # put the switch back
            return
        self.pending[oid] = intent or {}
        self.intent.update(intent or {})
        if self.snap:
            self.render(self.snap)
        self.ops.start()

    def session_act(self, fn, pid: int, what: str) -> None:
        """A per-session action: say what is happening on that row at once, then run it."""
        before = set(self.pending)
        self.act(fn, pid)
        for oid in set(self.pending) - before:
            self.session_ops[oid] = (pid, what)
        self.session_key = None
        if self.snap:
            self.render(self.snap)

    def _watch_ops(self) -> None:
        b = _op_busy()
        if b:
            self.show_banner(b.get("msg", "Working…"))
        elif all((self.ctl.op_result(o) or {}).get("state") == "done" for o in self.pending):
            self.banner.hide()
        changed = False
        for oid in list(self.pending):
            r = self.ctl.op_result(oid)
            if r and r.get("state") == "done":
                for k in self.pending.pop(oid):
                    if not any(k in i for i in self.pending.values()):
                        self.intent.pop(k, None)
                if not r.get("cancelled"):
                    self.toast(("✓ " if r["ok"] else "✗ ") + r["msg"], 5 if r["ok"] else 9)
                    self.tray_result(r["ok"], r["msg"], self.isVisible())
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
            self.banner.hide()
            self.ops.stop()

    def cancel(self) -> None:
        if self.ctl.cancel_op():
            self.show_banner("Cancelling… (Throne is put back up)")
            self.intent.clear()
            if self.snap:
                self.render(self.snap)

    def connect_now(self) -> None:
        """The big button: everything between here and a locked, working route."""
        s = self.snap
        if not s or "lock" in self.intent:
            return
        if not s.throne_installed:
            QDesktopServices.openUrl(QUrl(helptext.LINKS["throne"]))
        elif s.profile:
            self.act(self.ctl.lock_on, intent={"lock": True})
        else:
            ProfileDialog(self, -1, lambda p: self.act(self.ctl.lock_on, intent={"lock": True}, pid=p.id)).exec()

    def connect_on_open(self, s: Snapshot) -> None:
        """Once, with the first status: Throne was closed or never started, and the user left the lock on."""
        if self.opened:
            return
        self.opened = True
        if self.ctl.cfg.auto_connect and s.auto_connect_due and not os.environ.get("CLAUDE_LOCK_SHOT"):
            self.act(self.ctl.lock_on, intent={"lock": True}, ask=False)

    def on_lock(self, want: bool) -> None:
        if self.snap:
            self.act(self.ctl.lock_on if want else self.ctl.lock_off, intent={"lock": want})

    def on_link(self, want: bool, kind: str) -> None:
        if not self.snap:
            return
        if want:
            self.act(self.ctl.link_on, kind, intent={"link": kind})
        else:
            self.act(self.ctl.link_off, intent={"link": None})

    def on_ks(self, want: bool) -> None:
        if self.snap:
            self.act(self.ctl.killswitch_on if want else self.ctl.killswitch_off, intent={"ks": want})

    def set_opt(self, **kw) -> None:
        self.s_fmax.lineEdit().setModified(False)
        if all(getattr(self.ctl.cfg, k) == v for k, v in kw.items()):
            return
        for k, v in kw.items():                     # show it at once; the background action saves it
            setattr(self.ctl.cfg, k, v)
        self.fo_key = None
        self.act(self.ctl.set_option, **kw)

    def current(self) -> int:
        return self.snap.profile.id if self.snap and self.snap.profile else -1

    def add_failover(self) -> None:
        def picked(p):
            lst = self.ctl.cfg.failover_profiles
            if p.id == self.current() or p.id in lst:
                return self.toast(f"{p.name} is already in the list" if p.id in lst else "That is the pinned profile")
            self.set_opt(failover_profiles=lst + [p.id])
        ProfileDialog(self, self.current(), picked).exec()

    def toggle_freeze(self) -> None:
        if self.snap and any(x.frozen for x in self.snap.sessions):
            self.act(self.ctl.thaw_sessions)
        else:
            self.act(self.ctl.freeze_sessions)

    def pick_profile(self) -> None:
        def picked(p):
            if p.id == self.current():
                return self.toast(f"{p.name} is already in use")
            body = "The lock is off, so this only takes effect when you turn it on."
            if self.snap and self.snap.rule:
                body = ("Throne restarts for a few seconds; the watchdog holds fire meanwhile."
                        + (f" The {self.snap.link_name} lock moves with it." if self.snap.wifi_lock else ""))
            if Ask(self, f"Switch Claude to {p.name}?", body, "Switch").exec():
                self.act(self.ctl.set_profile, p.id)
        ProfileDialog(self, self.current(), picked).exec()

    def render_tasks(self, then=None) -> None:
        def work():
            try:
                d = self.ctl.tasks_status()
            except (OSError, OpError):
                return
            self.later(self.r_tasks.set_sub, tasks.summary(d))
            if then:
                self.later(then, d)
        threading.Thread(target=work, daemon=True).start()

    def tasks_dialog(self) -> None:
        TasksDialog(self).exec()

    def tailscale_dialog(self) -> None:
        TailscaleDialog(self).exec()

    def pair_dialog(self) -> None:
        PairDialog(self).exec()

    def confirm_off(self) -> None:
        if Ask(self, "Turn the lock off?", "Claude is no longer kept on its profile, and nothing blocks a direct connection.",
               "Turn off", "red").exec():
            self.act(self.ctl.lock_off, intent={"lock": False})

    def confirm_kill(self) -> None:
        n = len(self.snap.sessions) if self.snap else 0
        if not n:
            return self.toast("No Claude sessions running")
        if Ask(self, f"Kill {n} Claude session{'s' if n != 1 else ''}?", "They stop immediately. They stay in the Interrupted "
               "list so you can resume them.", "Kill all", "red").exec():
            self.act(self.ctl.kill_sessions)

    def confirm_dismiss(self) -> None:
        if Ask(self, "Dismiss all interrupted sessions?", "They leave this list and are not resumed by themselves. Their "
               "conversations stay in Claude Code.", "Dismiss all", "red").exec():
            self.act(self.ctl.dismiss_all)

    def open_folder(self, path: str) -> None:
        if not os.path.isdir(path):
            return self.toast(f"The folder is gone: {path}")
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def open_config(self) -> None:
        subprocess.Popen([str(SYS32 / "notepad.exe"), str(CONFIG_FILE)])

    def open_journal(self) -> None:
        from .winsvc import log_file
        log = log_file(self.ctl.cfg.service)
        if not log.exists():
            return self.toast("No watchdog log yet: it starts with the lock")
        subprocess.Popen([str(SYS32 / r"WindowsPowerShell\v1.0\powershell.exe"), "-NoProfile", "-NoExit", "-Command",
                          "$Host.UI.RawUI.WindowTitle='Claude Lock: watchdog log'; [Console]::OutputEncoding="
                          "[Text.Encoding]::UTF8; Get-Content -LiteralPath $env:CL_LOG -Encoding UTF8 -Tail 100 -Wait"],
                         env=dict(system.child_env(), CL_LOG=str(log)), creationflags=subprocess.CREATE_NEW_CONSOLE)

    def about(self) -> None:
        d = QDialog(self)
        d.setWindowTitle("About Claude Lock")
        d.setFixedWidth(380)
        v = QVBoxLayout(d)
        v.setContentsMargins(26, 22, 26, 20)
        v.setSpacing(8)
        pic = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        pic.setPixmap(app_icon().pixmap(72, 72))
        v.addWidget(pic)
        for text, name in (("Claude Lock", "heading"), (f"Version {__version__}  ·  Alireza Pargol  ·  MIT License", "dim"),
                           ("Pin Claude to one proxy profile, keep it on Wi-Fi while the LAN carries everything else, and stop "
                            "every session the moment the route drops. For Linux and Windows.", ""),
                           ("Windows version by Alireza Fazlollahi", "dim")):
            w = label(text, name, True)
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v.addWidget(w)
        v.addWidget(button("Close", d.accept), 0, Qt.AlignmentFlag.AlignCenter)
        d.exec()

    def front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()


# ---------- start ----------
def app_icon() -> QIcon:
    return QIcon(str(Path(__file__).with_name("claude-lock.ico")))


def paint_theme(app: QApplication) -> None:
    dark = app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    C.update(DARK if dark else LIGHT)
    pal = app.palette()
    for role, key in ((QPalette.ColorRole.Window, "bg"), (QPalette.ColorRole.Base, "field"), (QPalette.ColorRole.Text, "text"),
                      (QPalette.ColorRole.WindowText, "text"), (QPalette.ColorRole.PlaceholderText, "dim"),
                      (QPalette.ColorRole.Button, "field"), (QPalette.ColorRole.ButtonText, "text")):
        pal.setColor(role, QColor(C[key]))
    app.setPalette(pal)
    app.setStyleSheet(qss())


def restyle(app: QApplication, win: Window) -> None:
    """Windows switched between light and dark: colors set per widget are drawn again."""
    paint_theme(app)
    for k in ("session_key", "int_key", "prompt_key", "dev_key", "ev_key", "fo_key"):
        setattr(win, k, None)
    win.stab_at = win.phone_at = 0
    if win.snap:
        win.render(win.snap)


def main() -> None:
    os.environ["CLAUDE_LOCK_GUI"] = "1"
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(AUMID)       # its own taskbar button and pin
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Claude Lock")
    app.setStyle("Fusion")
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)               # the window decides: it may leave its icon behind
    shot = os.environ.get("CLAUDE_LOCK_SHOT")          # dev aid: save the window as PNG, then quit
    name = "claude-lock-gui-" + "".join(c if c.isalnum() else "-" for c in str(STATE_DIR))
    if not shot:                                       # one window: a second start shows the first
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
        s = QLocalSocket()
        s.connectToServer(name)
        if s.waitForConnected(500):
            s.write(b"show")
            s.waitForBytesWritten(500)
            return
    paint_theme(app)
    win = Window()
    win.server = server = QLocalServer(app)
    app.styleHints().colorSchemeChanged.connect(lambda _s: restyle(app, win))
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not shot:
        server.listen(name)
        server.newConnection.connect(lambda: (server.nextPendingConnection().deleteLater(), win.front()))
    if "--hidden" not in sys.argv or not win.tray:     # started again on new code, with only its icon showing
        win.show()
    if shot:
        def save():
            if os.environ.get("CLAUDE_LOCK_SHOT_EXPAND"):
                win.r_bot.expand(True)
                app.processEvents()
            bar = win.scroller.verticalScrollBar()
            bar.setValue(int(bar.maximum() * float(os.environ.get("CLAUDE_LOCK_SHOT_SCROLL", 0))))
            QTimer.singleShot(400, lambda: (win.grab().save(shot), app.quit()))
        QTimer.singleShot(int(float(os.environ.get("CLAUDE_LOCK_SHOT_DELAY", "6")) * 1000), save)
    app.exec()


if __name__ == "__main__":
    main()
