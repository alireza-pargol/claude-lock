#!/usr/bin/python3
"""Draw the Claude Lock icon: one SVG source, rendered to every PNG the apps need.

Run with the system Python (it needs gi + Rsvg + cairo): /usr/bin/python3 scripts/icon.py
Writes data/<app id>.svg (desktop), mobile/assets/icon.png (iOS + legacy Android, full bleed),
mobile/assets/icon-bg.png and icon-fg.png (Android adaptive icon layers). Then, in mobile/:
dart run flutter_launcher_icons"""
from pathlib import Path

import cairo
import gi

gi.require_version("Rsvg", "2.0")
from gi.repository import Rsvg  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

DEFS = """
  <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#2e1912"/><stop offset="0.55" stop-color="#170e0b"/>
    <stop offset="1" stop-color="#0b0807"/>
  </linearGradient>
  <radialGradient id="glow" cx="512" cy="530" r="430" gradientUnits="userSpaceOnUse">
    <stop offset="0" stop-color="#f07a43" stop-opacity="0.55"/>
    <stop offset="0.45" stop-color="#d9622f" stop-opacity="0.18"/>
    <stop offset="1" stop-color="#d9622f" stop-opacity="0"/>
  </radialGradient>
  <linearGradient id="ring" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#ffb489"/><stop offset="1" stop-color="#e0602d"/>
  </linearGradient>
  <linearGradient id="shackle" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#ffe2cf"/><stop offset="1" stop-color="#f29262"/>
  </linearGradient>
  <linearGradient id="body" x1="0" y1="0" x2="0.35" y2="1">
    <stop offset="0" stop-color="#ffa46d"/><stop offset="0.5" stop-color="#ee7440"/>
    <stop offset="1" stop-color="#c2441b"/>
  </linearGradient>
  <linearGradient id="sheen" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#ffffff" stop-opacity="0.45"/>
    <stop offset="1" stop-color="#ffffff" stop-opacity="0"/>
  </linearGradient>
  <radialGradient id="dot" cx="0.5" cy="0.5" r="0.5">
    <stop offset="0" stop-color="#ffffff"/><stop offset="0.35" stop-color="#ffd2b5"/>
    <stop offset="1" stop-color="#ff8a4c" stop-opacity="0"/>
  </radialGradient>
  <filter id="shadow" x="-30%" y="-30%" width="160%" height="160%">
    <feGaussianBlur in="SourceAlpha" stdDeviation="22"/>
    <feOffset dy="18"/>
    <feComponentTransfer><feFuncA type="linear" slope="0.55"/></feComponentTransfer>
    <feMerge><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge>
  </filter>
  <filter id="soft" x="-50%" y="-50%" width="200%" height="200%">
    <feGaussianBlur stdDeviation="10"/>
  </filter>
"""

BACKGROUND = """
  <rect width="1024" height="1024" fill="url(#bg)"/>
  <rect width="1024" height="1024" fill="url(#glow)"/>
"""

# the route: an orbit around the lock with one bright node pinned on it
ROUTE = """
  <g fill="none" stroke-linecap="round">
    <circle cx="512" cy="528" r="352" stroke="url(#ring)" stroke-width="16" opacity="0.9"
            stroke-dasharray="1650 561" transform="rotate(-38 512 528)"/>
    <circle cx="512" cy="528" r="352" stroke="#ffb489" stroke-width="5" opacity="0.28"
            stroke-dasharray="6 26"/>
  </g>
  <circle cx="789" cy="311" r="70" fill="url(#dot)" filter="url(#soft)"/>
  <circle cx="789" cy="311" r="26" fill="#fff4ec"/>
  <circle cx="789" cy="311" r="26" fill="none" stroke="#ff9a62" stroke-width="8"/>
"""

LOCK = """
  <g filter="url(#shadow)">
    <path d="M392 488 V386 a120 120 0 0 1 240 0 V488" fill="none" stroke="url(#shackle)"
          stroke-width="66" stroke-linecap="round"/>
    <rect x="300" y="452" width="424" height="336" rx="84" fill="url(#body)"/>
  </g>
  <rect x="300" y="452" width="424" height="168" rx="84" fill="url(#sheen)" opacity="0.55"/>
  <rect x="302" y="454" width="420" height="332" rx="82" fill="none" stroke="#ffd7bf"
        stroke-opacity="0.45" stroke-width="4"/>
  <circle cx="512" cy="590" r="46" fill="#1b0f0b"/>
  <path d="M488 610 h48 l14 104 a12 12 0 0 1 -12 14 h-52 a12 12 0 0 1 -12 -14 z" fill="#1b0f0b"/>
"""


def svg(body: str, transform: str = "") -> str:
    g = f'<g transform="{transform}">{body}</g>' if transform else body
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">'
            f'<defs>{DEFS}</defs>{g}</svg>')


def render(text: str, out: Path, size: int = 1024) -> None:
    h = Rsvg.Handle.new_from_data(text.encode())
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    r = Rsvg.Rectangle()
    r.x, r.y, r.width, r.height = 0, 0, size, size
    h.render_document(cairo.Context(surf), r)
    out.parent.mkdir(parents=True, exist_ok=True)
    surf.write_to_png(str(out))
    print("wrote", out.relative_to(ROOT))


full = svg(BACKGROUND + ROUTE + LOCK)
# desktop: the same art on a rounded square
desktop = full.replace(f"<defs>{DEFS}</defs>",
                       f'<defs>{DEFS}<clipPath id="sq"><rect x="40" y="40" width="944" height="944" rx="216"/>'
                       f'</clipPath></defs><g clip-path="url(#sq)">', 1).replace("</svg>", "</g></svg>")
(ROOT / "data/io.github.alirezapargol.ClaudeLock.svg").write_text(desktop + "\n")
print("wrote data/io.github.alirezapargol.ClaudeLock.svg")

a = ROOT / "mobile/assets"
render(full, a / "icon.png")
render(svg(BACKGROUND), a / "icon-bg.png")
# Android puts the foreground 16% in on every side and masks it to a circle/squircle: scale the
# art up a little so it fills the visible part.
render(svg(ROUTE + LOCK, "translate(512 512) scale(1.02) translate(-512 -528)"), a / "icon-fg.png")
