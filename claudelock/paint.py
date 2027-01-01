"""A place to draw on for the GTK app. Drawing with cairo needs the package python3-gi-cairo; without it GTK gives every
draw function an error and the charts stay empty. Then the same strokes go through GTK's own paths (GTK 4.14 or newer)."""
from __future__ import annotations

import math

import gi

for _lib in ("Gtk", "Gdk", "Gsk"):
    gi.require_version(_lib, "4.0")
from gi.repository import Gdk, Gsk, Gtk  # noqa: E402


def _cairo() -> bool:
    try:
        gi.require_foreign("cairo")
        return True
    except (ImportError, AttributeError):
        return False


CAIRO = _cairo()
PATHS = hasattr(Gsk, "PathBuilder") and hasattr(Gtk.Snapshot, "append_fill")
MISSING = "" if CAIRO or PATHS else "The charts need one more package: sudo apt install python3-gi-cairo"


class Pen:
    """The few cairo calls the charts use, on a GTK snapshot."""

    def __init__(self, snapshot):
        self.snapshot, self.color, self.width = snapshot, Gdk.RGBA(), 2.0
        self._new()

    def _new(self) -> None:
        self.path, self.open = Gsk.PathBuilder(), False

    def set_source_rgba(self, r, g, b, a) -> None:
        self.color = Gdk.RGBA()                        # its constructor drops the values without a word
        self.color.red, self.color.green, self.color.blue, self.color.alpha = r, g, b, a

    def set_line_width(self, w) -> None:
        self.width = w

    def new_sub_path(self) -> None:
        self.open = False

    def move_to(self, x, y) -> None:
        self.path.move_to(x, y)
        self.open = True

    def line_to(self, x, y) -> None:
        self.path.line_to(x, y) if self.open else self.move_to(x, y)

    def close_path(self) -> None:
        self.path.close()
        self.open = False

    def rectangle(self, x, y, w, h) -> None:
        self.move_to(x, y)
        for p in ((x + w, y), (x + w, y + h), (x, y + h)):
            self.line_to(*p)
        self.close_path()

    def arc(self, x, y, r, a, b) -> None:
        n = max(2, math.ceil((b - a) / 0.25))          # short straight pieces: these circles are a few pixels wide
        for i in range(n + 1):
            t = a + (b - a) * i / n
            self.line_to(x + r * math.cos(t), y + r * math.sin(t))

    def fill(self) -> None:
        self.snapshot.append_fill(self.path.to_path(), Gsk.FillRule.WINDING, self.color)
        self._new()

    def stroke(self) -> None:
        self.snapshot.append_stroke(self.path.to_path(), Gsk.Stroke.new(self.width), self.color)
        self._new()


class Canvas(Gtk.DrawingArea):
    """A subclass draws in _draw(self, area, cr, width, height)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        if CAIRO:
            self.set_draw_func(self._draw)

    def do_snapshot(self, snapshot) -> None:
        if CAIRO:
            Gtk.DrawingArea.do_snapshot(self, snapshot)
        elif PATHS and self.get_width() > 0 and self.get_height() > 0:
            self._draw(self, Pen(snapshot), self.get_width(), self.get_height())
