"""The smart route: which Throne profile would carry Claude best, and why.

Two things are known without touching Throne. How each profile did while Claude used it: the watchdog writes that down
every minute. And whether its server answers right now: a short connection to it, outside the tunnel, over the same
network card Throne uses. A server that answers is no proof that the profile works, so the first counts for more, and a
profile over UDP (Hysteria, TUIC, WireGuard) is "not measured" and never called dead."""
from __future__ import annotations

import ipaddress
import json
import socket
import ssl
import threading
import time
from typing import TYPE_CHECKING

from . import files, system
from .config import STATE_DIR, Config

if TYPE_CHECKING:
    from .core import Controller

FILE = STATE_DIR / "routes.json"
TITLE = "Smart route"
HELP = "Measures the profiles all the time, suggests a better one, and after a drop goes to the healthiest"
EVERY, WAIT, MOST = 300, 4.0, 24                       # seconds between measurements; for an answer; profiles measured
DAYS, HALF = 14, 86400.0                               # the past that counts; after this long it counts half
DOUBT = 30                                             # minutes of use before its own past outweighs the first guess
ROUGH = 0.2                                            # a minute with more failed checks than this was a bad one
NEXT = 30                                              # seconds a profile gets to work before the next one is tried
_FAKE = ipaddress.ip_network("198.18.0.0/15")          # what a tunnel answers instead of a real address


# ---------- does the server answer ----------
def _ask(e: dict, iface: str, proxy: str) -> dict:
    """{"ok": True | False | None, "ms", "why"}; None: that cannot be said."""
    if e["udp"] or not e["server"] or not e["port"]:
        return {"ok": None, "ms": None, "why": "not measured (UDP)" if e["udp"] else "not measured"}
    ips = sorted(ip for ip in system.resolve(e["server"], proxy, 6 * 3600) if ":" not in ip)
    if not ips or ipaddress.ip_address(ips[0]) in _FAKE:
        return {"ok": None, "ms": None, "why": "its address is not known"}
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.settimeout(WAIT)
        try:
            system.bind_socket(s, iface)
        except OSError:                                # through the tunnel it would say nothing about the server
            return {"ok": None, "ms": None, "why": "not measured"}
        t0 = time.monotonic()
        s.connect((ips[0], int(e["port"])))
        ms = round((time.monotonic() - t0) * 1000)
        if e["tls"]:                                   # a filter often lets the connection through and cuts this
            c = ssl.create_default_context()
            c.check_hostname, c.verify_mode = False, ssl.CERT_NONE       # nothing is sent; only whether it answers
            s = c.wrap_socket(s, server_hostname=e["sni"] or None)
        return {"ok": True, "ms": ms, "why": ""}
    except ssl.SSLError:
        return {"ok": False, "ms": None, "why": "its server refuses the connection", "there": True}
    except (TimeoutError, OSError, ValueError, OverflowError):
        return {"ok": False, "ms": None, "why": "its server does not answer"}
    finally:
        s.close()


def probe(ends: list[dict], iface: str, proxy: str = "") -> dict[int, dict]:
    """All at the same time, in a few seconds whatever happens."""
    res: dict[int, dict] = {}
    def one(e):                                        # noqa: E306
        try:
            a = _ask(e, iface, proxy)
            res[e["id"]] = a if a["ok"] is not False else _ask(e, iface, proxy)      # one lost packet is no dead server
        except Exception:                              # noqa: BLE001  (one odd profile says nothing about the others)
            pass
    ts = [threading.Thread(target=one, args=(e,), daemon=True) for e in ends]
    end = time.monotonic() + 2 * WAIT + 2
    for t in ts:
        t.start()
    for t in ts:
        t.join(max(0.0, end - time.monotonic()))
    return {e["id"]: res.get(e["id"]) or {"ok": None, "ms": None, "why": "not measured"} for e in ends}


def _read() -> dict:
    try:
        d = json.loads(files.read_text(FILE))
        return d if isinstance(d, dict) and isinstance(d.get("r"), dict) else {"at": 0, "r": {}}
    except (OSError, ValueError):
        return {"at": 0, "r": {}}


def measure(ctl: Controller) -> dict:
    """Ask the servers of the profiles that matter, and write down what they said."""
    link = ctl.link_lock()
    iface = link["iface"] if link else system.default_iface()
    d = {"at": time.time(), "r": {}, "suggest": None}
    if iface:
        want = [x["id"] for x in rank(ctl, {})][:MOST]
        ends = {e["id"]: e for e in ctl.throne.endpoints()}
        d["r"] = {str(k): v for k, v in probe([ends[i] for i in want if i in ends], iface, ctl.cfg.proxy).items()}
    d["suggest"] = _suggest(ctl, d)
    tmp = FILE.with_suffix(f".{threading.get_ident()}.tmp")
    files.write_text(tmp, json.dumps(d))
    files.replace(tmp, FILE)
    return d


def offline(d: dict) -> bool:
    """None of several servers answers: then it is the internet, and another profile would not help."""
    said = [v for v in d["r"].values() if v["ok"] is not None]
    return len(said) >= 2 and not any(v["ok"] or v.get("there") for v in said)


# ---------- which is best ----------
def _bad(m: dict) -> bool:
    return m.get("fail", 0) / max(1, m.get("ok", 0) + m.get("fail", 0)) > ROUGH


def _minutes(hist: list[dict]) -> dict[int, list[dict]]:
    by: dict[int, list[dict]] = {}
    for m in hist:
        if type(m.get("p")) is int and not m.get("off") and m.get("ok", 0) + m.get("fail", 0):
            by.setdefault(m["p"], []).append(m)
    return by


def rank(ctl: Controller, measured: dict | None = None, hist: list[dict] | None = None) -> list[dict]:
    """Every profile that could carry Claude, the best first. One that comes out in a blocked country is never in it."""
    now, cfg = time.time(), ctl.cfg
    r = _read()["r"] if measured is None else measured
    past = _minutes(ctl.history(DAYS * 24) if hist is None else hist)
    cur, own = ctl.pinned_id(), list(cfg.failover_profiles)
    blocked = {c.upper() for c in cfg.blocked_countries}
    ps = {p.id: p for p in ctl.throne.profiles()}
    land = {i: next((m["cc"] for m in reversed(l) if m.get("cc")), "") for i, l in past.items()}
    where = lambda p: (land.get(p.id) or p.country).upper()    # noqa: E731
    home = where(ps[cur]) if cur in ps else ""
    res = []
    for p in ps.values():
        l = past.get(p.id, [])
        if p.id != cur and (where(p) in blocked or (p.id not in own if own else not l and p.latency <= 0)):
            continue                                   # your own list of backups is the whole choice, when there is one
        weight = good = ms = n = 0.0
        for m in l:
            w = 0.5 ** (max(0.0, now - m["t"]) / HALF)
            weight += w
            good += 0 if _bad(m) else w
            if m.get("ms"):
                ms, n = ms + w * m["ms"], n + w
        guess = 0.85 if p.latency > 0 else 0.8 if p.latency == 0 else 0.6       # never as good as one that proved it
        said = r.get(str(p.id)) or {"ok": None, "ms": None, "why": "not measured"}
        checks = sum(m["ok"] + m["fail"] for m in l)
        res.append({"id": p.id, "name": p.name, "current": p.id == cur, "backup": p.id in own,
                    "score": round((good + DOUBT * guess) / (weight + DOUBT), 4),
                    "up": sum(m["ok"] for m in l) / checks if checks else None, "minutes": len(l),
                    "ms": round(ms / n) if n else p.latency if p.latency > 0 else None,
                    "last": l[-1]["t"] if l else None, "answers": said["ok"], "answer_ms": said["ms"], "why": said["why"],
                    "country": where(p), "abroad": bool(home and where(p) and where(p) != home)})
    # abroad: a switch should not move Claude to another country without need
    return sorted(res, key=lambda x: (x["answers"] is False, -round(x["score"] - (0.1 if x["abroad"] else 0), 2), x["ms"] or 9999))


def best(ctl: Controller, d: dict | None = None, without: set[int] = frozenset()) -> dict | None:
    """The one to go to now: never one whose server does not answer."""
    return next((x for x in rank(ctl, d and d["r"]) if x["id"] not in without and x["answers"] is not False), None)


def _suggest(ctl: Controller, d: dict) -> dict | None:
    """Another profile, when the one in use was bad twice within the last hour and that one did clearly better."""
    hist, now = ctl.history(DAYS * 24), time.time()
    cur = ctl.pinned_id()
    hour = [m for m in hist if m.get("p") == cur and now - m["t"] < 3600 and not m.get("off")]
    bad = [m for m in hour if _bad(m)]
    drops = sum(1 for i, m in enumerate(bad) if not i or m["t"] - bad[i - 1]["t"] > 90)
    if drops < 2:
        return None
    here = 1 - len(bad) / len(hour)
    x = next((x for x in rank(ctl, d["r"], hist) if not x["current"] and x["answers"] is not False), None)
    if not x or x["score"] < here + 0.05:
        return None
    return {"from": cur, "id": x["id"], "name": x["name"], "drops": drops, "text": _praise(x)}


def _praise(x: dict) -> str:
    if x["minutes"]:
        h = x["minutes"] / 60
        return f"{100 * x['up']:.1f}% up in {h:.0f} h of use" if h >= 1 else f"{100 * x['up']:.1f}% up in {x['minutes']} min of use"
    return "Claude has not used it yet; it did well in Throne's own test"


# ---------- what the UIs show ----------
def brief(cfg: Config) -> dict:
    """Cheap, for every status: {"on", "at", "suggest": {"id", "name", "drops", "text"} | None}."""
    d = _read() if cfg.smart_route else {"at": 0}
    return {"on": cfg.smart_route, "at": d["at"], "suggest": d.get("suggest") if time.time() - d["at"] < 3 * EVERY else None}


def status(ctl: Controller) -> dict:
    """brief, for the profile in use now, and "profiles": the ranking."""
    d = brief(ctl.cfg)
    if d["suggest"] and d["suggest"]["from"] != ctl.pinned_id():
        d["suggest"] = None
    m = _read()
    fresh = time.time() - m["at"] < 3 * EVERY          # what a server said an hour ago says nothing about now
    return {**d, "at": m["at"], "profiles": rank(ctl, m["r"] if fresh else {})}


def says(x: dict) -> str:
    """One line about a profile of the ranking."""
    used = _praise(x) if x["minutes"] else "not used yet"
    return " · ".join(t for t in (used, f"{x['ms']} ms" if x["ms"] else "", x["country"],
                                  x["why"] or (f"its server answers in {x['answer_ms']} ms" if x["answers"] else "")) if t)


class Measurer(threading.Thread):
    """Keeps the numbers fresh, in the watchdog."""

    def __init__(self, ctl: Controller):
        super().__init__(name="routes", daemon=True)
        self.ctl = ctl

    def run(self) -> None:
        while True:
            try:
                measure(self.ctl)
            except Exception as e:                     # noqa: BLE001  (the watchdog must not notice)
                print(f"[claude-lock] smart route: {e}", flush=True)
            time.sleep(EVERY)
