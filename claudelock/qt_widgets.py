"""The building blocks of the Windows desktop app (gui_win.py): colors, rows, switches, charts."""
from __future__ import annotations

import ctypes
import time
from collections import deque

from PySide6.QtCore import Property, QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
                               QSpinBox, QToolButton, QToolTip, QVBoxLayout, QWidget)

HERO = {"ok": ("#1a7f4b", "#2ec27e"), "bad": ("#a51d2d", "#e66100"), "warn": ("#b5651d", "#e5a50a"),
        "busy": ("#1a5fb4", "#3584e4"), "off": ("#3d3846", "#5e5c64")}
from . import helptext, usage

DOTS = {"ok": "#2ec27e", "bad": "#e01b24", "warn": "#e5a50a", "busy": "#3584e4"}

# Segoe Fluent Icons (Windows 11) and Segoe MDL2 Assets (Windows 10) share these code points
I = {"lock": "\ue72e", "unlock": "\ue785", "wifi": "\ue701", "lan": "\ue839", "shield": "\uea18", "pause": "\ue769",
     "repeat": "\ue8ee", "vpn": "\ue705", "add": "\ue710", "remove": "\ue738", "phone": "\ue8ea", "next": "\ue76c",
     "trash": "\ue74d", "send": "\ue724", "bell": "\uea8f", "terminal": "\ue756", "sync": "\ue895", "proxy": "\ue968",
     "traffic": "\ue8cb", "throne": "\ue713", "pin": "\ue707", "refresh": "\ue72c", "menu": "\ue700", "error": "\uea39",
     "stop": "\ue71a", "check": "\ue73e", "play": "\ue768", "question": "\ue9ce", "info": "\ue946", "warning": "\ue7ba",
     "edit": "\ue70f", "down": "\ue70d", "up": "\ue70e", "tokens": "\ue945", "gauge": "\uec4a", "learn": "\ue7be",
     "folder": "\ue8b7"}
EVENT_ICON = {"done": "check", "failed": "error", "down": "error", "kill": "stop", "up": "check", "freeze": "pause", "resume": "play", "failover": "vpn",
              "exit": "pin", "link": "lan", "telegram": "send", "phone": "phone", "prompt": "question", "lock": "lock",
              "unlock": "unlock", "wifi": "wifi", "profile": "vpn", "sync": "sync", "throne": "refresh",
              "tokens": "tokens", "learn": "learn", "report": "gauge"}

LIGHT = dict(bg="#f6f5f4", card="#ffffff", line="#e4e2e0", text="#26262b", dim="#6a686e", hover="#f0eeec", field="#f3f2f1",
             accent="#1c71d8", track="#c0bdba", green="#1d7f4c", amber="#8a6000", red="#c01c28", blue="#1c71d8",
             toast="#2c2c32")
DARK = dict(bg="#222226", card="#2e2e33", line="#3b3b41", text="#f5f5f6", dim="#a9a8ae", hover="#38383e", field="#3a3a40",
            accent="#3584e4", track="#5a5960", green="#57d99a", amber="#f0bf4c", red="#ff7b7b", blue="#78aeed",
            toast="#46464d")
C = dict(LIGHT)


def qss() -> str:
    return f"""
* {{ font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 10pt; color: {C['text']}; }}
QMainWindow, QDialog, #page, QScrollArea {{ background: {C['bg']}; border: none; }}
QToolTip {{ background: {C['toast']}; color: white; border: none; padding: 5px 8px; }}
#card {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 12px; }}
#row {{ border-radius: 11px; }}
#row[active="true"]:hover, #row[active="true"]:focus {{ background: {C['hover']}; }}
#sub, #dim, #desc {{ color: {C['dim']}; font-size: 9pt; }}
#heading {{ font-weight: 700; font-size: 11pt; }}
#title {{ font-weight: 700; }}
#line {{ background: {C['line']}; }}
QPushButton {{ background: {C['field']}; border: 1px solid transparent; border-radius: 7px; padding: 5px 13px; font-weight: 600; }}
QPushButton:hover {{ background: {C['line']}; }}
QPushButton:disabled {{ color: {C['dim']}; }}
QPushButton[kind="flat"], QPushButton[kind="flat-red"] {{ background: transparent; }}
QPushButton[kind="flat"]:hover, QPushButton[kind="flat-red"]:hover {{ background: {C['line']}; }}
QPushButton[kind="flat-red"] {{ color: {C['red']}; }}
QPushButton[kind="go"] {{ background: {C['accent']}; color: white; }}
QPushButton[kind="go"]:hover {{ background: #4a90e6; }}
QPushButton[kind="go"]:disabled {{ background: {C['track']}; }}
QPushButton[kind="red"] {{ background: #c01c28; color: white; }}
QPushButton[kind="red"]:hover {{ background: #d92f3b; }}
QPushButton:focus, QToolButton:focus {{ border: 1px solid {C['text']}; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 5px; }}
QToolButton:hover {{ background: {C['line']}; }}
QToolButton:disabled {{ color: {C['dim']}; }}
QToolButton::menu-indicator {{ image: none; }}
#help {{ color: {C['dim']}; border: 1px solid {C['dim']}; border-radius: 13px; padding: 0; font-weight: 800; }}
#help:hover, #help:focus {{ background: rgba(127,127,127,70); }}
QLineEdit, QSpinBox, QComboBox {{ background: {C['field']}; border: 1px solid {C['line']}; border-radius: 7px;
  padding: 5px 8px; selection-background-color: {C['accent']}; selection-color: white; }}
QComboBox {{ padding-right: 24px; }}
QComboBox::drop-down {{ border: none; width: 0; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid {C['accent']}; }}
QComboBox QAbstractItemView {{ background: {C['card']}; border: 1px solid {C['line']};
  selection-background-color: {C['accent']}; selection-color: white; }}
QMenu {{ background: {C['card']}; border: 1px solid {C['line']}; padding: 5px; }}
QMenu::item {{ padding: 6px 26px 6px 14px; border-radius: 5px; }}
QMenu::item:selected {{ background: {C['hover']}; }}
#banner {{ background: {C['accent']}; }}
#banner QLabel {{ color: white; font-weight: 600; }}
#banner QPushButton {{ background: rgba(255,255,255,50); color: white; }}
#toast {{ background: {C['toast']}; border-radius: 17px; }}
#toast QLabel {{ color: white; }}
#mono {{ font-family: 'Cascadia Mono', Consolas; font-size: 9pt; }}
#stat-value {{ font-size: 14pt; font-weight: 800; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {C['track']}; border-radius: 3px; min-height: 36px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
"""


# ---------- text, icons, buttons ----------
def icon_font(px: int) -> QFont:
    f = QFont("Segoe Fluent Icons" if "Segoe Fluent Icons" in QFontDatabase.families() else "Segoe MDL2 Assets")
    f.setPixelSize(px)
    return f


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    """Plain text always: profile names and prompts may contain < and &."""
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    if name:
        w.setObjectName(name)
    if wrap:
        w.setWordWrap(True)
        w.setMinimumWidth(1)
    return w


class Glyph(QLabel):
    def __init__(self, name: str, px: int = 16):
        super().__init__(I[name])
        self.setStyleSheet(f"font-family: '{icon_font(px).family()}'; font-size: {px}px;")
        self.setFixedWidth(px + 6)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def set(self, name: str) -> None:
        self.setText(I[name])


def button(text: str, fn, kind: str = "", tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setProperty("kind", kind)
    b.setAutoDefault(False)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    b.clicked.connect(lambda _c=False: fn())
    if tip:
        b.setToolTip(tip)
    return b


def icon_button(name: str, fn, tip: str) -> QToolButton:
    b = QToolButton()
    b.setText(I[name])
    b.setStyleSheet(f"font-family: '{icon_font(16).family()}'; font-size: 15px;")
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    if fn:
        b.clicked.connect(lambda _c=False: fn())
    return b


class Badge(QLabel):
    TINT = {"green": "46,194,126", "blue": "53,132,228", "amber": "229,165,10", "red": "224,27,36", "": "53,132,228"}

    def __init__(self, text: str, color: str = ""):
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set(text, color)

    def set(self, text: str, color: str = "") -> None:
        self.setText(text)
        self.setStyleSheet(f"background: rgba({self.TINT[color]},45); color: {C[color or 'blue']}; border-radius: 6px;"
                           "padding: 2px 7px; font-size: 8.5pt; font-weight: 700;")


class Dot(QWidget):
    def __init__(self):
        super().__init__()
        self.level = "off"
        self.setFixedSize(18, 18)

    def set(self, level: str) -> None:
        self.level = level
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        c = QColor(DOTS.get(self.level, C["track"]))
        if self.level in ("ok", "bad", "busy"):
            glow = QColor(c)
            glow.setAlpha(60)
            p.setBrush(glow)
            p.drawEllipse(QPointF(9, 9), 8, 8)
        p.setBrush(c)
        p.drawEllipse(QPointF(9, 9), 5, 5)


class Switch(QAbstractButton):
    """An on/off switch. `clicked` fires for the user only, so showing a state never starts an action."""

    def __init__(self, name: str):
        super().__init__()
        self.setCheckable(True)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedSize(46, 26)
        self._pos = 0.0
        self.anim = QPropertyAnimation(self, b"knob", self)
        self.anim.setDuration(130)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._slide)

    def _slide(self, on: bool) -> None:
        self.anim.stop()
        self.anim.setEndValue(1.0 if on else 0.0)
        self.anim.start()

    def _get(self) -> float:
        return self._pos

    def _set(self, v: float) -> None:
        self._pos = v
        self.update()

    knob = Property(float, _get, _set)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.0 if self.isEnabled() else 0.45)
        p.setPen(QPen(QColor(C["text"]), 1.5) if self.hasFocus() else Qt.PenStyle.NoPen)
        p.setBrush(QColor(C["accent"] if self.isChecked() else C["track"]))
        p.drawRoundedRect(QRectF(1, 1, 44, 24), 12, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("white"))
        p.drawEllipse(QPointF(13 + 20 * self._pos, 13), 9.5, 9.5)


class Spin(QSpinBox):
    def wheelEvent(self, e):           # scrolling the page must not change a setting under the mouse
        e.ignore()


class Stepper(QWidget):
    """The number box with its − and + as real buttons."""

    def __init__(self, spin: Spin):
        super().__init__()
        spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        spin.setFixedWidth(54)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(2)
        h.addWidget(icon_button("remove", spin.stepDown, "Less"))
        h.addWidget(spin)
        h.addWidget(icon_button("add", spin.stepUp, "More"))


class Combo(QComboBox):
    def wheelEvent(self, e):
        e.ignore()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setPen(QColor(C["dim"]))
        p.setFont(icon_font(11))
        p.drawText(self.rect().adjusted(0, 0, -9, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, I["down"])


# ---------- rows and groups ----------
class Row(QFrame):
    clicked = Signal()

    def __init__(self, title: str, sub: str = "", icon: str = "", *suffix: QWidget, on_click=None):
        super().__init__()
        self.setObjectName("row")
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 9, 12, 9)
        h.setSpacing(10)
        if icon:
            h.addWidget(Glyph(icon))
        t = QVBoxLayout()
        t.setSpacing(1)
        self.title, self.sub = label(title, "", True), label(sub, "sub", True)
        self.sub.setVisible(bool(sub))
        t.addWidget(self.title)
        t.addWidget(self.sub)
        h.addLayout(t, 1)
        for w in suffix:
            h.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setMinimumHeight(50)
        self.live = bool(on_click)
        if on_click:
            self.setProperty("active", "true")
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            self.setAccessibleName(title)
            self.clicked.connect(lambda: on_click())

    def set_sub(self, text: str) -> None:
        self.sub.setText(text)
        self.sub.setVisible(bool(text))

    def mousePressEvent(self, e):
        if self.live:
            e.accept()                 # so the release comes here too
        else:
            super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if self.live and e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, e):
        if self.live and e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(e)


class SwitchRow(Row):
    def __init__(self, title: str, sub: str, icon: str, fn):
        self.sw = Switch(title)
        super().__init__(title, sub, icon, self.sw)
        self.sw.clicked.connect(lambda _c=False: fn(self.sw.isChecked()))

    def set(self, on: bool) -> None:
        self.sw.setChecked(on)


class StatusRow(Row):
    """A row with a colored live dot at the end."""

    def __init__(self, title: str, icon: str):
        self.dot = Dot()
        super().__init__(title, "", icon, self.dot)

    def set(self, level: str, sub: str) -> None:
        self.dot.set(level)
        self.set_sub(sub)


class Rows(QVBoxLayout):
    """Rows with a thin line between the visible ones."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(0)
        self.items: list[tuple[QWidget, QWidget]] = []

    def add(self, w: QWidget) -> QWidget:
        ln = QFrame()
        ln.setObjectName("line")
        ln.setFixedHeight(1)
        self.addWidget(ln)
        self.addWidget(w)
        self.items.append((w, ln))
        self.lines()
        return w

    def drop(self, w: QWidget) -> None:
        for it in [x for x in self.items if x[0] is w]:
            self.items.remove(it)
            for x in it:
                self.removeWidget(x)
                x.hide()
                x.deleteLater()
        self.lines()

    def clear(self) -> None:
        for w, _ in list(self.items):
            self.drop(w)

    def lines(self) -> None:
        first = True
        for w, ln in self.items:
            gone = w.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide) and w.isHidden()
            ln.setVisible(not first and not gone)
            first = first and gone


class Expander(QWidget):
    def __init__(self, title: str, sub: str, icon: str, *suffix: QWidget):
        super().__init__()
        self.arrow = Glyph("down", 12)
        self.head = Row(title, sub, icon, *suffix, self.arrow, on_click=lambda: self.expand(not self.open))
        self.open = False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.head)
        self.body = QWidget()
        self.rows = Rows(self.body)
        self.rows.setContentsMargins(26, 0, 0, 4)
        self.body.hide()
        v.addWidget(self.body)

    def expand(self, on: bool) -> None:
        self.open = on
        self.body.setVisible(on)
        self.arrow.set("up" if on else "down")


class HelpDialog(QDialog):
    """What a section is, what it shows, what its switches do."""

    def __init__(self, parent: QWidget, key: str):
        super().__init__(parent)
        t = helptext.TOPICS[key]
        self.setWindowTitle(t["title"])
        self.setFixedWidth(460)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(14)
        v.addWidget(label(t["title"], "heading", True))
        v.addWidget(label(t["what"], "", True))
        if t["items"]:
            page = QWidget(objectName="page")
            pv = QVBoxLayout(page)
            pv.setContentsMargins(0, 0, 0, 0)
            card = QFrame(objectName="card")
            rows = Rows(card)
            for name, text in t["items"]:
                rows.add(Row(name, text))
            pv.addWidget(card)
            pv.addStretch()
            area = QScrollArea(widgetResizable=True, horizontalScrollBarPolicy=Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(page)
            page.ensurePolished()
            need = page.layout().heightForWidth(408)                 # all of it when the screen has room, else it scrolls
            area.setMinimumHeight(max(120, min(need + 6, self.screen().availableGeometry().height() - 340)))
            v.addWidget(area, 1)
        b = QHBoxLayout()
        b.addWidget(button("Read more in the guide", lambda: QDesktopServices.openUrl(QUrl(helptext.doc_url(key)))))
        b.addStretch()
        close = button("Close", self.accept, "go")
        close.setDefault(True)
        b.addWidget(close)
        v.addLayout(b)


def help_button(key: str, white: bool = False) -> QToolButton:
    b = icon_button("question", None, f"What is this? {helptext.TOPICS[key]['title']}")
    b.setText("?")
    b.setObjectName("help")
    b.setFixedSize(26, 26)
    b.setStyleSheet("#help { color: white; border-color: white; }" if white else "")       # the rest is in qss()
    b.clicked.connect(lambda _c=False: HelpDialog(b.window(), key).exec())
    return b


class Group(QWidget):
    def __init__(self, title: str, desc: str = "", *suffix: QWidget, card: bool = True, about: str = ""):
        super().__init__()
        self.v = v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(7)
        top = QHBoxLayout()
        top.setSpacing(4)
        t = QVBoxLayout()
        t.setSpacing(1)
        t.addWidget(label(title, "heading"))
        self.desc = label(desc, "desc", True)
        self.desc.setVisible(bool(desc))
        t.addWidget(self.desc)
        top.addLayout(t, 1)
        for w in (*suffix, *([help_button(about)] if about else [])):
            top.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
        v.addLayout(top)
        if card:
            self.card = QFrame()
            self.card.setObjectName("card")
            self.rows = Rows(self.card)
            v.addWidget(self.card)

    def set_desc(self, text: str) -> None:
        self.desc.setText(text)
        self.desc.setVisible(bool(text))


# ---------- drawings ----------
class Sparkline(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(34)
        self.values: deque[float | None] = deque(maxlen=60)

    def push(self, v: float | None) -> None:
        self.values.append(v)
        self.update()

    def paintEvent(self, _e):
        vals = list(self.values)
        good = [v for v in vals if v is not None]
        if len(vals) < 2 or not good:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width() - 6, self.height()
        hi = max(max(good) * 1.15, 300)
        step = w / (self.values.maxlen - 1)
        x0 = w - step * (len(vals) - 1)
        pts = [(x0 + i * step, None if v is None else h - 3 - (h - 6) * min(v, hi) / hi) for i, v in enumerate(vals)]
        for x, y in pts:               # failed checks: red ticks
            if y is None:
                p.fillRect(QRectF(x - 1.5, 0, 3, h), QColor(255, 217, 217, 230))
        seg: list = []                 # line + soft fill, broken at failures
        for pt in pts + [(0, None)]:
            if pt[1] is not None:
                seg.append(pt)
                continue
            if len(seg) >= 2:
                line = QPainterPath(QPointF(*seg[0]))
                for q in seg[1:]:
                    line.lineTo(*q)
                area = QPainterPath(line)
                area.lineTo(seg[-1][0], h)
                area.lineTo(seg[0][0], h)
                area.closeSubpath()
                p.fillPath(area, QColor(255, 255, 255, 41))
                p.strokePath(line, QPen(QColor(255, 255, 255, 230), 2))
            seg = []
        if pts[-1][1] is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("white"))
            p.drawEllipse(QPointF(*pts[-1]), 3.2, 3.2)


class UptimeChart(QWidget):
    """24 hourly bars (height and color = uptime) with the median latency drawn over them."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(92)
        self.hours: list[dict] = []

    def set(self, hours: list[dict]) -> None:
        self.hours = hours
        self.update()

    def _geom(self):
        n = len(self.hours) or 24
        return n, 4, (self.width() - 4 * (n - 1)) / n

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        _n, gap, bw = self._geom()
        top, base = 6, self.height() - 2
        faint = QColor(C["text"])
        faint.setAlpha(22)
        for y in (top, (top + base) / 2):
            p.fillRect(QRectF(0, y, self.width(), 1), faint)
        for i, b in enumerate(self.hours):
            x, up = i * (bw + gap), b["up"]
            if up is None:
                bh, c = 4, faint
            else:
                bh = max(6, (base - top) * (0.12 + 0.88 * max(0.0, (up - 0.8) / 0.2)))
                c = QColor(DOTS["ok" if up >= 0.99 else "warn" if up >= 0.9 else "bad"])
                c.setAlpha(220)
            path, r = QPainterPath(), min(4, bw / 2, bh / 2)
            path.addRoundedRect(QRectF(x, base - bh, bw, bh), r, r)
            p.fillPath(path, c)
        pts = [(i * (bw + gap) + bw / 2, b["ms"]) for i, b in enumerate(self.hours) if b.get("ms")]
        if pts:
            hi = max(max(v for _x, v in pts) * 1.2, 300)
            xy = [QPointF(x, base - (base - top) * min(v, hi) / hi) for x, v in pts]
            blue = QColor("#3584e4")
            p.setPen(QPen(blue, 2))
            p.drawPolyline(xy)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(blue)
            for q in xy:
                p.drawEllipse(q, 2.6, 2.6)

    def event(self, e):
        if e.type() == QEvent.Type.ToolTip and self.hours:
            n, gap, bw = self._geom()
            b = self.hours[min(n - 1, max(0, int(e.pos().x() // (bw + gap))))]
            t = time.strftime("%H:00", time.localtime(b["t"])) + "–" + time.strftime("%H:00", time.localtime(b["t"] + 3600))
            QToolTip.showText(e.globalPos(), f"{t}  ·  no data" if b["up"] is None else
                              f"{t}  ·  {100 * b['up']:.2f}% up" + (f"  ·  {round(b['ms'])} ms" if b.get("ms") else ""), self)
            return True
        return super().event(e)


class DayBars(QWidget):
    """Tokens per day, one bar each. Everything a bar says is in its tooltip too."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(92)
        self.days: list[str] = []
        self.values: list[int] = []

    def set(self, days: list[str], values: list[int]) -> None:
        self.days, self.values = days, values
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        top, base = 6, self.height() - 2
        faint = QColor(C["text"])
        faint.setAlpha(22)
        for y in (top, (top + base) / 2):
            p.fillRect(QRectF(0, y, self.width(), 1), faint)
        if not self.values:
            return
        slot, hi = self.width() / len(self.values), max(max(self.values), 1)
        bw = min(28, slot - 8)
        p.setClipRect(QRectF(0, 0, self.width(), base))        # round on top, flat on the base line
        for i, v in enumerate(self.values):
            bh = max(3, (base - top) * v / hi)
            path = QPainterPath()
            path.addRoundedRect(QRectF(slot * i + (slot - bw) / 2, base - bh, bw, bh + 4), 4, 4)
            p.fillPath(path, QColor("#3584e4") if v else faint)

    def event(self, e):
        if e.type() == QEvent.Type.ToolTip and self.values:
            i = min(len(self.values) - 1, max(0, int(e.pos().x() * len(self.values) // max(1, self.width()))))
            QToolTip.showText(e.globalPos(), f"{usage.day_name(self.days[i])}  ·  {usage.short(self.values[i])} tokens", self)
            return True
        return super().event(e)


def tray_icon(level: str) -> QIcon:
    """The shield in the color of the state; a tick, a cross or a dash says the same without color."""
    icon = QIcon()
    for size in (16, 20, 24, 32, 48):
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size / 22, size / 22)
        shield = QPainterPath(QPointF(11, 0.8))
        shield.lineTo(20, 4)
        shield.cubicTo(20.4, 12, 17.6, 18, 11, 21.2)
        shield.cubicTo(4.4, 18, 1.6, 12, 2, 4)
        shield.closeSubpath()
        p.fillPath(shield, QColor(DOTS.get(level, "#77767b")))
        p.setPen(QPen(QColor("white"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for line in ([(7, 11), (10, 14), (15, 8)],) if level == "ok" else ([(8, 8), (14, 14)], [(14, 8), (8, 14)]) \
                if level == "bad" else ([(7.5, 11), (14.5, 11)],):
            p.drawPolyline([QPointF(*q) for q in line])
        p.end()
        icon.addPixmap(pix)
    return icon


def _animations() -> bool:
    """The user's own "Animation effects" switch in Windows."""
    v = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(v), 0)
    return bool(v.value)


class Ring(QWidget):
    """The status symbol: it breathes while all is well and flashes while it is not."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(96, 96)
        self.level, self.t0 = "off", time.monotonic()
        self.timer = QTimer(self, interval=40)
        self.timer.timeout.connect(self.update)

    def set(self, level: str) -> None:
        self.level = level
        self._run()

    def _run(self) -> None:
        if self.level in ("ok", "bad", "busy") and self.isVisible() and _animations():
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
        self.update()

    def showEvent(self, _e):
        self._run()

    def hideEvent(self, _e):
        self.timer.stop()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c, t, moving = QPointF(48, 48), time.monotonic() - self.t0, self.timer.isActive()
        p.setPen(Qt.PenStyle.NoPen)
        a = 46
        if moving and self.level == "ok":
            k = min(1.0, (t % 2.6) / 1.82)
            p.setBrush(QColor(255, 255, 255, int(110 * (1 - k))))
            p.drawEllipse(c, 34 + 13 * k, 34 + 13 * k)
            a = 60
        elif moving and self.level == "bad":
            a = int(38 + 59 * (1 - abs(1 - 2 * ((t % 1.1) / 1.1))))
        p.setBrush(QColor(255, 255, 255, a))
        p.drawEllipse(c, 34, 34)
        p.setPen(QColor("white"))
        p.setFont(icon_font(32))
        p.translate(c)
        if moving and self.level == "busy":
            p.rotate(t * 200 % 360)
        name = {"ok": "lock", "bad": "error", "warn": "warning", "busy": "sync", "off": "unlock"}[self.level]
        p.drawText(QRectF(-24, -24, 48, 48), Qt.AlignmentFlag.AlignCenter, I[name])


class Hero(QFrame):
    def __init__(self, on_connect):
        super().__init__()
        self.level = "off"
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 20, 14)
        v.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.ring = Ring()
        top.addWidget(self.ring)
        t = QVBoxLayout()
        t.setSpacing(2)
        self.title, self.sub = label("Checking…", "", True), label("", "", True)
        self.title.setStyleSheet("color: white; font-size: 18pt; font-weight: 800;")
        self.sub.setStyleSheet("color: rgba(255,255,255,235);")
        t.addStretch()
        t.addWidget(self.title)
        t.addWidget(self.sub)
        t.addStretch()
        top.addLayout(t, 1)
        top.addWidget(help_button("status", white=True), 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(top)
        self.go = button("Connect", on_connect)
        self.go.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.go.setStyleSheet("QPushButton { background: white; color: #1a5fb4; border: 2px solid transparent; border-radius: 18px;"
                              "padding: 9px 24px; font-size: 11pt; font-weight: 800; }"
                              "QPushButton:hover { background: #eef4fc; } QPushButton:focus { border-color: #1a5fb4; }"
                              "QPushButton:disabled { background: rgba(255,255,255,170); }")
        self.go.hide()
        v.addWidget(self.go)
        self.chips = QHBoxLayout()
        self.chips.setSpacing(6)
        self.chips.setContentsMargins(6, 0, 0, 0)
        self.chips.addStretch()
        v.addLayout(self.chips)
        self.spark = Sparkline()
        v.addWidget(self.spark)
        self.texts: list[str] = []

    def set_connect(self, text: str, ready: bool) -> None:
        if text:
            self.go.setText(text)
        self.go.setVisible(bool(text))
        self.go.setEnabled(ready)

    def set(self, level: str, title: str, sub: str, chips: list[str]) -> None:
        self.level = level
        self.ring.set(level)
        self.title.setText(title)
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))
        if chips != self.texts:
            self.texts = chips
            while self.chips.count() > 1:
                w = self.chips.takeAt(0).widget()
                w.hide()
                w.deleteLater()
            for i, t in enumerate(chips):
                c = label(t if len(t) <= 22 else t[:21] + "…")
                c.setToolTip(t if len(t) > 22 else "")
                c.setStyleSheet("background: rgba(255,255,255,46); color: white; border-radius: 10px; padding: 3px 9px;"
                                "font-size: 8.5pt; font-weight: 600;")
                self.chips.insertWidget(i, c)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        g = QLinearGradient(0, 0, self.width(), self.height())
        a, b = HERO[self.level]
        g.setColorAt(0, QColor(a))
        g.setColorAt(1, QColor(b))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(self.rect(), 20, 20)
