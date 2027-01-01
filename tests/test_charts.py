"""The charts of the GTK app without python3-gi-cairo: every stroke arrives in GTK, in its colour. Linux, no window.
Run: python tests/test_charts.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import gi
    gi.require_version("Adw", "1")
    from claudelock import paint
    from gi.repository import Gtk
except (ImportError, ValueError) as e:
    sys.exit(print(f"no GTK 4 here, nothing to test: {e}"))
if not paint.PATHS:
    sys.exit(print("this GTK is older than 4.14: the charts use cairo"))
failed = []


def ok(cond, what, extra=""):
    print(("  ✓ " if cond else "  ✗ ") + what + ("" if cond else f"   <<< {extra}"))
    if not cond:
        failed.append(what)


def drawn(fn):
    s = Gtk.Snapshot()
    fn(paint.Pen(s))
    return s.to_node()


def bar(p):
    p.set_source_rgba(0.25, 0.5, 0.75, 1)
    p.rectangle(10, 5, 20, 40)
    p.fill()


n = drawn(bar)
c, b = n.get_child().get_color(), n.get_bounds()
ok((c.red, c.green, c.blue, c.alpha) == (0.25, 0.5, 0.75, 1), "the colour arrives (RGBA() ignores what it is given)", c.to_string())
ok((b.origin.x, b.origin.y, b.size.width, b.size.height) == (10, 5, 20, 40), "at its place, in its size", b.size.width)


def dot(p):
    p.set_source_rgba(1, 1, 1, 1)
    p.arc(50, 50, 10, 0, 6.3)
    p.fill()


b = drawn(dot).get_bounds()
ok(abs(b.size.width - 20) < 0.5 and abs(b.origin.x - 40) < 0.5, "a circle is round", b.size.width)


def line(p):
    p.set_source_rgba(1, 1, 1, 1)
    p.set_line_width(3)
    p.move_to(0, 0)
    p.line_to(100, 50)
    p.stroke()


ok(drawn(line).get_stroke().get_line_width() == 3, "a line has its width")
ok(not paint.MISSING, "and nobody is told to install anything")
print("\n" + (f"{len(failed)} FAILED: {failed}" if failed else "all good"))
sys.exit(bool(failed))
