"""What the menu of the icon beside the clock says and does, the same on Linux and Windows. Drawn by tray.py
(D-Bus) and gui_win.py (Qt)."""
from __future__ import annotations

import textwrap
from dataclasses import dataclass, field

from . import system
from .core import Snapshot
from .config import Config


@dataclass
class Entry:
    """key: what pressing it does; "" only text. No text either: a line. on: a tick, or a dot (radio); None: neither.
    name: which row this is while its words change (see tray.Tray.set)."""
    key: str = ""
    text: str = ""
    on: bool | None = None
    radio: bool = False
    items: list["Entry"] = field(default_factory=list)
    name: str = ""


LINE = Entry()


def _short(text: str, n: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _prompt(p: dict, kind: str) -> Entry:
    """A session that waits. Approve and Deny only under the complete text of what they answer."""
    lines = [w for ln in p["question"].splitlines() for w in (textwrap.wrap(ln, 70) or [])]
    if kind == "plan" or p.get("long") or len(lines) > 8:
        answer = [Entry("open", "Read it in Claude Lock…")]
    else:
        answer = [Entry(f"approve:{p['id']}", "Approve"), Entry(f"deny:{p['id']}", "Deny")]
        lines = lines or ["?"]
    return Entry("", f"❓ {_short(p['label'], 40)} is waiting", name=f"wait {p['id']}", items=[*(Entry("", w) for w in lines[:8]), LINE, *answer])


def menu(s: Snapshot | None, cfg: Config, connecting: bool = False) -> tuple[str, str, list[Entry]]:
    """The icon's level, its words, and its menu."""
    end = [Entry("open", "Open Claude Lock"), Entry("quit", "Quit")]
    if s is None:
        return "busy", "Checking…", [Entry("", "Checking…"), LINE, *end]
    level, title, detail = s.health
    text = _short(f"{title}: {detail}" if detail else f"{title} · {s.profile.name}" if s.profile else title, 100)
    top = [Entry("", text)]
    exit_ = s.exit if s.exit and s.exit.get("ip") and s.lock_state != "off" else None
    facts = [f"{s.proxy.ms:.0f} ms" if s.proxy and s.proxy.ok and s.proxy.ms else "",
             f"exit {exit_.get('country') or '?'} · {exit_['ip']}" if exit_ else ""]
    if any(facts):
        top.append(Entry("", " · ".join(filter(None, facts))))

    now = [Entry("", "Connecting…", name="connecting")] if connecting else [Entry("connect", s.connect_label)] if s.connect_label else []
    kinds = {a["id"]: a["kind"] for a in s.asks}
    now += [_prompt(p, kinds.get(p["id"], "")) for p in s.prompts[:5]]
    now += [Entry("open", f"❓ {_short(a['label'], 40)} has a question", name="question") for a in s.asks if a["kind"] == "question"][:5]

    claude = []
    if s.sessions:
        def doing(x) -> str:
            return "frozen" if x.frozen else {"busy": "working", "waiting": "waits for you"}.get(x.status, x.status or "?")
        claude.append(Entry("", f"Claude sessions ({len(s.sessions)})", name="sessions",
                            items=[Entry("open", f"{_short(x.label, 45)} · {doing(x)}") for x in s.sessions[:12]]))
        claude.append(Entry("freeze", "Unfreeze Claude" if any(x.frozen for x in s.sessions) else "Freeze Claude"))
    back = len(s.interrupted) + len(s.orphans)
    if back:
        claude.append(Entry("resume", f"Resume {back} interrupted session{'s' if back != 1 else ''}"))

    route = []
    if s.throne_installed and not connecting:
        cur = s.profile.id if s.profile else None
        rows = [Entry(f"profile:{p.id}", _short(p.name, 45), p.id == cur, True) for p in s.choices]
        route.append(Entry("", "Profile", items=[*rows, *([LINE] if rows else []), Entry("profiles", "All profiles…")]))
        cards = [(k, w) for k, w in (("wifi", "Wi-Fi only"), ("ethernet", "LAN only")) if s.first(k) or s.link_kind == k and s.wifi_lock]
        if cards and s.profile:
            on = s.link_kind if s.wifi_lock else ""
            route.append(Entry("", "Claude goes over", items=[Entry("link:", "Any network", not on, True),
                                                              *(Entry(f"link:{k}", w, on == k, True) for k, w in cards)]))
    phone = Entry("", "Phone", items=[Entry("phone", "Phone access", cfg.api_enabled),
                                      Entry("control", "Control sessions from the phone", bool(s.remote.get("on"))), LINE,
                                      Entry("pair", "Pair a phone…")])
    more = [Entry("exit", "Check exit IP now")] if s.lock_state != "off" else []
    if s.throne_running:
        more.append(Entry("throne", "Restart Throne"))
    more.append(Entry("auto", "Connect automatically", cfg.auto_connect))
    if s.lock_state != "off":
        more += [LINE, Entry("off", "Turn the lock off…")]

    res = []
    for name, part in (("top", top), ("now", now), ("claude", claude), ("route", [*route, phone, Entry("", "More", items=more)]), ("end", end)):
        if part:
            res += [*([Entry(name=f"line {name}")] if res else []), *part]
    return level, text, res


class Actions:
    """Both windows: what an entry does. Needs ctl, snap, act, set_opt, front, leave and the dialogs."""

    def tray_pick(self, key: str) -> None:
        what, _, arg = key.partition(":")
        s, ctl = self.snap, self.ctl
        if what == "connect":
            if s and not s.profile:                    # it asks which profile: that needs the window
                self.front()
            self.connect_now()
        elif what in ("approve", "deny"):
            self.act(ctl.answer_prompt, arg, what == "approve")
        elif what == "freeze":
            self.toggle_freeze()
        elif what == "resume":
            self.act(ctl.resume_all)
        elif what == "profile":
            if s and not (s.profile and s.profile.id == int(arg)):
                self.act(ctl.set_profile, int(arg))
        elif what == "profiles":
            self.front()
            self.pick_profile()
        elif what == "link":
            if s and arg != (s.link_kind if s.wifi_lock else ""):
                self.act(*((ctl.link_on, arg) if arg else (ctl.link_off,)), intent={"link": arg or None})
        elif what == "phone":
            self.act(ctl.phone_enable, not ctl.cfg.api_enabled)
        elif what == "control":
            want = not (s and s.remote.get("on"))
            self.act(ctl.phone_control, want, intent={"control": want})
        elif what == "pair":
            self.front()
            self.pair_dialog()
        elif what == "exit":
            self.act(ctl.check_exit_msg)
        elif what == "throne":
            self.act(ctl.restart_throne)
        elif what == "auto":
            self.set_opt(auto_connect=not ctl.cfg.auto_connect)
        elif what == "off":
            self.front()
            self.confirm_off()
        elif what == "open":
            self.front()
        elif what == "quit":
            self.leave()

    def tray_result(self, ok: bool, msg: str, visible: bool) -> None:
        """The window says how an action ended; when it is closed, a notification does."""
        if not visible:
            system.notify("Claude Lock" if ok else "Claude Lock: that did not work", msg, urgent=False)
