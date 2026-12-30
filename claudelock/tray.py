"""The icon beside the clock on Linux: a StatusNotifierItem with its menu, spoken over D-Bus directly.
(The usual library for it needs GTK 3, which cannot live in a GTK 4 program.) KDE, Xfce, Cinnamon and
Ubuntu show such icons by themselves, plain GNOME with the AppIndicator extension; without anything
that shows them `shown` stays False and the window behaves as if this file did not exist."""
from __future__ import annotations

import cairo
from gi.repository import Gio, GLib

COLORS = {"ok": (0.18, 0.76, 0.49), "bad": (0.88, 0.11, 0.14), "warn": (0.90, 0.65, 0.04), "busy": (0.21, 0.52, 0.89),
          "off": (0.60, 0.60, 0.62)}
WATCHER = "org.kde.StatusNotifierWatcher"
ITEM, MENU = "/StatusNotifierItem", "/MenuBar"
XML = """<node><interface name="org.kde.StatusNotifierItem">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="WindowId" type="i" access="read"/><property name="IconName" type="s" access="read"/>
<property name="IconPixmap" type="a(iiay)" access="read"/><property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
<property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
<signal name="NewIcon"/><signal name="NewTitle"/><signal name="NewToolTip"/></interface>
<interface name="com.canonical.dbusmenu">
<property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
<property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
<method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
<arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/>
<arg type="a(ia{sv})" direction="out"/></method>
<method name="GetProperty"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
<method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/>
<arg type="u" direction="in"/></method>
<method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
<method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
<method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/></method>
<signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})"/><arg type="a(ias)"/></signal>
<signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal></interface></node>"""


def pixmap(level: str, size: int) -> tuple[int, int, bytes]:
    """The shield in the color of the state, as the protocol wants it: ARGB, most significant byte first."""
    img = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(img)
    cr.scale(size / 22, size / 22)
    cr.move_to(11, 1.5)
    cr.line_to(19, 4.5)
    cr.curve_to(19.4, 12, 17, 17.5, 11, 20.5)
    cr.curve_to(5, 17.5, 2.6, 12, 3, 4.5)
    cr.close_path()
    cr.set_source_rgb(*COLORS[level])
    cr.fill()
    cr.set_source_rgb(1, 1, 1)
    cr.set_line_width(2)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    if level == "ok":                               # not by color alone: a tick, a cross, a dash
        cr.move_to(7.4, 11)
        cr.line_to(10, 13.6)
        cr.line_to(14.8, 8)
    elif level == "bad":
        for a, b in ((8, 14), (14, 8)):
            cr.move_to(a, 8)
            cr.line_to(b, 14)
    else:
        cr.move_to(7.8, 11)
        cr.line_to(14.2, 11)
    cr.stroke()
    img.flush()
    raw = bytearray(img.get_data())                 # cairo: native-endian words; the bus: big-endian
    raw[0::4], raw[1::4], raw[2::4], raw[3::4] = raw[3::4], raw[2::4], raw[1::4], raw[0::4]
    return size, size, bytes(raw)


class Tray:
    def __init__(self, on_click, on_item, on_shown=lambda _on: None, on_open=lambda: None):
        """on_click(): the icon itself. on_item(key): a menu entry. on_shown(bool): something shows us, or not any more.
        on_open(): somebody looks at the menu."""
        self.on_click, self.on_item, self.on_shown = on_click, on_item, on_shown
        self.on_open = on_open
        self.nodes, self.kids, self.numbers = {}, {}, {}    # number -> entry, its children; row -> number
        self.level, self.text, self.items, self.revision, self.shown = "off", "Claude Lock", [], 1, False
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        node = Gio.DBusNodeInfo.new_for_xml(XML)
        self.ids = [self.bus.register_object(path, info, self._call, self._get, None)
                    for path, info in zip((ITEM, MENU), node.interfaces)]
        self.watch = Gio.bus_watch_name(Gio.BusType.SESSION, WATCHER, Gio.BusNameWatcherFlags.NONE, self._here, self._gone)

    def close(self) -> None:
        Gio.bus_unwatch_name(self.watch)
        for i in self.ids:
            self.bus.unregister_object(i)

    def set(self, level: str, text: str, items: list) -> None:
        """items: traymenu.Entry. GNOME keeps a row for as long as its number is in the menu and never turns one kind
        of row into another, so a number stands for one row (its place in the tree, its kind and its name), always. Nor does
        it move rows reliably: rows of one name are counted, and get new words instead of a new place."""
        if (level, text) != (self.level, self.text):
            self.level, self.text = level, text
            for sig in ("NewIcon", "NewToolTip", "NewTitle"):
                self.bus.emit_signal(None, ITEM, "org.kde.StatusNotifierItem", sig, None)
        if items == self.items:
            return
        old, order = {i: self._props(i) for i in self.nodes}, self.kids
        self.items, self.nodes, self.kids = items, {}, {}
        self._number(0, "", items)
        changed = [(i, p) for i in self.nodes if i in old and (p := self._props(i)) != old[i]]
        if changed:                                    # new words in a row that stays: LayoutUpdated alone does not say so
            self.bus.emit_signal(None, MENU, "com.canonical.dbusmenu", "ItemsPropertiesUpdated",
                                 GLib.Variant("(a(ia{sv})a(ias))", (changed, [])))
        if self.kids != order:
            self.revision += 1
            self.bus.emit_signal(None, MENU, "com.canonical.dbusmenu", "LayoutUpdated", GLib.Variant("(ui)", (self.revision, 0)))

    def _number(self, parent: int, path: str, items: list) -> None:
        seen: dict[str, int] = {}
        for e in items:
            kind = "line" if not e.text else "menu" if e.items else "text" if not e.key else "item" if e.on is None else "mark"
            kind += " " + (e.name or e.key.partition(":")[0] or (e.text if e.items else ""))
            seen[kind] = seen.get(kind, 0) + 1
            name = f"{path}/{kind}#{seen[kind]}"
            i = self.numbers.setdefault(name, len(self.numbers) + 1)
            self.nodes[i] = e
            self.kids.setdefault(parent, []).append(i)
            self._number(i, name, e.items)

    # ---------- being shown ----------
    def _here(self, *_a) -> None:
        self.bus.call(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
                      GLib.Variant("(s)", (self.bus.get_unique_name(),)), None, Gio.DBusCallFlags.NONE, 5000, None, self._registered)

    def _registered(self, bus, res) -> None:
        try:
            bus.call_finish(res)
            self.shown = True
        except GLib.Error:
            self.shown = False
        self.on_shown(self.shown)

    def _gone(self, *_a) -> None:
        was, self.shown = self.shown, False
        if was:
            self.on_shown(False)

    # ---------- answering ----------
    def _get(self, _c, _s, _path, iface, name):
        if iface == "com.canonical.dbusmenu":
            return {"Version": GLib.Variant("u", 3), "TextDirection": GLib.Variant("s", "ltr"),
                    "Status": GLib.Variant("s", "normal"), "IconThemePath": GLib.Variant("as", [])}[name]
        pix = [pixmap(self.level, 22), pixmap(self.level, 44)] if name == "IconPixmap" else []
        return {"Category": GLib.Variant("s", "SystemServices"), "Id": GLib.Variant("s", "claude-lock"),
                "Title": GLib.Variant("s", self.text), "Status": GLib.Variant("s", "Active"), "WindowId": GLib.Variant("i", 0),
                "IconName": GLib.Variant("s", ""), "IconPixmap": GLib.Variant("a(iiay)", pix),
                "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], "Claude Lock", self.text)),
                "ItemIsMenu": GLib.Variant("b", False), "Menu": GLib.Variant("o", MENU)}[name]

    def _props(self, i: int) -> dict:
        if i == 0:
            return {"children-display": GLib.Variant("s", "submenu")}
        e = self.nodes[i]
        if not e.text:
            return {"type": GLib.Variant("s", "separator")}
        res = {"label": GLib.Variant("s", e.text.replace("_", "__")), "enabled": GLib.Variant("b", bool(e.key or e.items))}
        if e.items:
            res["children-display"] = GLib.Variant("s", "submenu")
        elif e.on is not None:
            res["toggle-type"] = GLib.Variant("s", "radio" if e.radio else "checkmark")
            res["toggle-state"] = GLib.Variant("i", int(e.on))
        return res

    def _layout(self, i: int, depth: int) -> tuple:
        kids = [GLib.Variant("(ia{sv}av)", self._layout(k, depth - 1)) for k in self.kids.get(i, [])] if depth else []
        return i, self._props(i), kids

    def _press(self, i: int, what: str) -> None:
        e = self.nodes.get(i)
        if what == "clicked" and e and e.key:
            GLib.idle_add(lambda k=e.key: self.on_item(k) and False)
        elif what == "opened" and i == 0:
            GLib.idle_add(lambda: self.on_open() and False)

    def _call(self, _c, _s, _path, _iface, name, args, inv) -> None:
        a, out = args.unpack(), None
        here = lambda i: i == 0 or i in self.nodes     # noqa: E731
        if name in ("Activate", "SecondaryActivate"):
            GLib.idle_add(lambda: self.on_click() and False)
        elif name == "GetLayout":
            out = GLib.Variant("(u(ia{sv}av))", (self.revision, self._layout(a[0], a[1]) if here(a[0]) else (a[0], {}, [])))
        elif name == "GetGroupProperties":
            out = GLib.Variant("(a(ia{sv}))", ([(i, self._props(i)) for i in (a[0] or [0, *self.nodes]) if here(i)],))
        elif name == "GetProperty":
            v = self._props(a[0]).get(a[1]) if here(a[0]) else None
            out = GLib.Variant("(v)", (v or GLib.Variant("s", ""),))
        elif name == "Event":
            self._press(a[0], a[1])
        elif name == "EventGroup":
            for e in a[0]:
                self._press(e[0], e[1])
            out = GLib.Variant("(ai)", ([],))
        elif name == "AboutToShow":
            if a[0] == 0:
                self._press(0, "opened")
            out = GLib.Variant("(b)", (False,))
        elif name == "AboutToShowGroup":
            out = GLib.Variant("(aiai)", ([], []))
        inv.return_value(out)
