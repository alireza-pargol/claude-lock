"""The phone's way in: a small HTTPS API on this computer. No cloud, no website.

Pairing shows a QR code with this computer's addresses, a per-device token and the fingerprint of
our own self-signed certificate; the phone pins that fingerprint, so nobody on the Wi-Fi can read or
fake the traffic. Tokens are stored only as hashes and can be revoked one by one."""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import os
import secrets
import select
import socket
import ssl
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import __version__, changes, config, files, projects, prompts, remote, review, routes, system, tasks, usage
from .config import CONFIG_DIR, RULES
from .system import OpError

API_DIR = CONFIG_DIR / "api"
CERT = API_DIR / "cert.pem"
KEY = API_DIR / "key.pem"
DEVICES = API_DIR / "devices.json"
SERVICE = "claude-lock-api.service"
BODY = 262_144                                         # bytes of a request: a commit names up to 300 files


# ---------- certificate ----------
def ensure_cert() -> None:
    if CERT.exists() and KEY.exists():
        return
    API_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(API_DIR, 0o700)
    if system.WINDOWS:                         # no openssl command there
        return system.make_cert(CERT, KEY)
    r = system.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-days", "3650", "-nodes", "-subj", "/CN=claude-lock", "-keyout", str(KEY), "-out", str(CERT)], 30)
    if r.returncode != 0:
        raise OpError(f"Could not create the API certificate: {r.stderr.strip()}")
    os.chmod(KEY, 0o600)


def fingerprint() -> str:
    ensure_cert()
    der = ssl.PEM_cert_to_DER_cert(files.read_text(CERT))
    return hashlib.sha256(der).hexdigest()


# ---------- devices ----------
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def devices() -> list[dict]:
    try:
        return json.loads(files.read_text(DEVICES))
    except (OSError, ValueError):
        return []


def _save_devices(d: list[dict]) -> None:
    API_DIR.mkdir(parents=True, exist_ok=True)
    tmp = DEVICES.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    files.replace(tmp, DEVICES)


def addresses() -> list[str]:
    """Where the phone can reach us: LAN / Wi-Fi addresses, then Tailscale/ZeroTier if present."""
    res = []
    for l in system.links():
        if l.connected and l.ip:
            res.append(l.ip)
    for ip in system.vpn_ips():
        if ip not in res:
            res.append(ip)
    return res


def pair(cfg: config.Config, name: str) -> dict:
    """Create a device and return what goes into the QR code (the token is shown only here)."""
    token = secrets.token_urlsafe(32)
    dev = {"id": secrets.token_hex(4), "name": name.strip() or "Phone", "hash": _hash(token),
           "created": time.time(), "last_seen": 0, "last_ip": ""}
    _save_devices(devices() + [dev])
    hosts = addresses()
    uri = (f"claudelock://pair?v=1&n={quote(socket.gethostname())}&h={quote(','.join(hosts))}"
           f"&p={cfg.api_port}&t={token}&f={fingerprint()}&d={dev['id']}")
    return {"device": dev, "uri": uri, "hosts": hosts, "port": cfg.api_port}


def unpair(dev_id: str) -> bool:
    d = devices()
    left = [x for x in d if x["id"] != dev_id]
    _save_devices(left)
    return len(left) != len(d)


def qr_text(data: str) -> str:
    """The QR code drawn with half blocks, for terminals."""
    import segno
    m = [list(r) for r in segno.make(data, error="m").matrix]
    q = 2
    w = len(m[0]) + 2 * q
    rows = [[0] * w for _ in range(q)] + [[0] * q + [int(bool(x)) for x in r] + [0] * q for r in m] + \
           [[0] * w for _ in range(q + 1)]
    out = []
    for y in range(0, len(rows) - 1, 2):
        line = ""
        for x in range(w):
            top, bot = rows[y][x], rows[y + 1][x]
            # dark modules are drawn as background: light terminal blocks = white paper
            line += {(0, 0): "█", (1, 1): " ", (1, 0): "▄", (0, 1): "▀"}[(top, bot)]
        out.append(line)
    return "\n".join(out)


def qr_png(data: str, scale: int = 8) -> bytes:
    import io

    import segno
    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="png", scale=scale, border=3)
    return buf.getvalue()


# ---------- server ----------
class _Fails:
    def __init__(self):
        self.lock = threading.Lock()
        self.hits: dict[str, list[float]] = {}

    def blocked(self, ip: str) -> bool:
        with self.lock:
            now = time.time()
            self.hits[ip] = [t for t in self.hits.get(ip, []) if now - t < 600]
            return len(self.hits[ip]) >= 10

    def add(self, ip: str) -> None:
        with self.lock:
            self.hits.setdefault(ip, []).append(time.time())


def make_handler(ctl, fails: _Fails):
    from .core import events, snapshot_json, wait_event

    seen_lock = threading.Lock()
    cfg_seen = {"at": _config_stamp()}

    def refresh_config() -> None:
        """This service runs for days: take up what the desktop app or an editor changed meanwhile,
        or the next option set from the phone would write the old values back."""
        at = _config_stamp()
        if at and at != cfg_seen["at"]:
            new = config.load()
            for f in dataclasses.fields(new):          # in place: Throne holds the same object
                setattr(ctl.cfg, f.name, getattr(new, f.name))
            cfg_seen["at"] = at

    def forget_rule(rid) -> str:
        """By id: the list may have changed since the phone drew it, so a number could hit another rule."""
        ids = [r.get("id") for r in ctl.learn_status().get("rules", [])]
        if rid not in ids:
            raise OpError("That rule is already gone")
        return ctl.learn_forget(ids.index(rid) + 1)

    def telegram_save(a: dict) -> str:
        """Never the forward command or the proxy: those run on, or steer, the computer itself."""
        kw = {k: flag(a, k) for k in ("alerts", "listen") if k in a}
        if "token" in a:
            kw["token"] = str(a["token"])
        if "chats" in a:
            if not isinstance(a["chats"], list):
                raise ValueError("chats must be a list")
            kw["chats"] = [str(c) for c in a["chats"]]
        if not kw:
            raise KeyError("token, chats, alerts or listen")
        return ctl.telegram_setup(**kw)

    def telegram_detect(a: dict) -> dict:
        found = ctl.telegram_detect(str(a.get("token") or ""))
        return {"message": f"{len(found)} chat(s) found" if found else
                "No chat yet: send /start to your bot in Telegram, then try again", "chats": found}

    def session(fn):
        """An action on a session: refused while the feature is off, whatever the phone believes."""
        def go(a: dict):
            remote.need(ctl.cfg)
            return fn(a)
        return go

    def text(a: dict, key: str, must: bool = True) -> str:
        if not isinstance(a.get(key, None if must else ""), str):
            raise KeyError(f"{key} (text)")
        return a.get(key, "")

    def place(a: dict) -> dict:
        """Where changes are looked at: a task, a session or a project, by its name on the phone."""
        return {k: a[k] for k in ("task", "session", "folder") if isinstance(a.get(k), str)}

    def one_or_all(a: dict, key: str, one, every):
        """An action on one session needs its id; "all" must be asked for in so many words.
        (An empty body once meant "all": one Kill from the phone closed every session.)"""
        if a.get(key) not in (None, ""):
            return one(a[key])
        if a.get("all") is True:
            return every()
        raise KeyError(f"{key} (or \"all\": true)")

    def flag(a: dict, key: str) -> bool:
        if not isinstance(a.get(key), bool):
            raise KeyError(f"{key} (true or false)")
        return a[key]

    actions = {
        "freeze": lambda a: one_or_all(a, "pid", lambda p: ctl.freeze_session(int(p)), ctl.freeze_sessions),
        "thaw": lambda a: one_or_all(a, "pid", lambda p: ctl.thaw_session(int(p)), ctl.thaw_sessions),
        "kill": lambda a: one_or_all(a, "pid", lambda p: ctl.kill_session(int(p)), ctl.kill_sessions),
        "resume": lambda a: one_or_all(a, "id", lambda i: ctl.resume_session(str(i)), ctl.resume_all),
        "dismiss": lambda a: one_or_all(a, "id", lambda i: ctl.dismiss_session(str(i)), ctl.dismiss_all),
        "approve": lambda a: ctl.answer_prompt(str(a["id"]), flag(a, "yes")),
        "session-send": session(lambda a: remote.send(text(a, "id"), text(a, "text"), text(a, "nonce", False),
                                                       attached=a.get("files"))),
        "session-unsend": session(lambda a: remote.unsend(text(a, "id"), text(a, "message"))),
        "session-answer": session(lambda a: remote.answer(
            text(a, "ask"), flag(a, "yes"), a.get("answers") if isinstance(a.get("answers"), dict) else None,
            a.get("always"), text(a, "say", False), a.get("stop") is True)),
        "session-stop": session(lambda a: remote.stop(text(a, "id"))),
        "session-move": session(lambda a: remote.takeover(text(a, "id"), ctl.cfg)),
        "session-open": session(lambda a: remote.reopen(text(a, "id"), ctl.cfg)),
        "session-new": session(lambda a: remote.start(text(a, "folder"), text(a, "text", False), ctl.cfg, a.get("files"))),
        "task-new": session(lambda a: tasks.add(text(a, "folder"), text(a, "text"), ctl.cfg, a.get("own") is True,
                                                a.get("plan") is True, a.get("first") is True, text(a, "nonce", False))),
        "task-cancel": session(lambda a: tasks.cancel(text(a, "id"))),
        "task-first": session(lambda a: tasks.first(text(a, "id"))),
        "task-again": session(lambda a: tasks.again(text(a, "id"), ctl.cfg)),
        "task-clear": session(lambda a: tasks.clear(text(a, "id"))),
        "task-accept": session(lambda a: review.accept(text(a, "id"), text(a, "head", False), text(a, "into", False), ctl.cfg)),
        "task-reject": session(lambda a: review.reject(text(a, "id"))),
        "task-reopen": session(lambda a: review.reopen(text(a, "id"))),
        "task-back": session(lambda a: review.send_back(text(a, "id"), text(a, "text"), ctl.cfg, text(a, "nonce", False))),
        "tasks-pause": session(lambda a: tasks.pause(flag(a, "on"))),
        "tasks-stop": session(lambda a: tasks.stop_all()),
        "change-commit": session(lambda a: changes.commit(place(a), text(a, "message"), a.get("files"), ctl.cfg)),
        "change-back": session(lambda a: changes.back(place(a), text(a, "path"), text(a, "mark"), ctl.cfg)),
        "change-undo": session(lambda a: changes.undo(text(a, "id"))),
        "prompt-save": session(lambda a: prompts.save(text(a, "name"), text(a, "text"), text(a, "id", False))),
        "prompt-remove": session(lambda a: prompts.remove(text(a, "id"))),
        "prompt-first": session(lambda a: prompts.first(text(a, "id"))),
        "exit": lambda a: ctl.check_exit_msg(),
        "profile": lambda a: ctl.set_profile(int(a["id"])),
        "backups-auto": lambda a: ctl.backups_auto(),
        "routes-measure": lambda a: ctl.route_measure(),
        "report": lambda a: ctl.send_report(),
        "sync": lambda a: ctl.sync(),
        "restart-throne": lambda a: ctl.restart_throne(),
        "lock": lambda a: ctl.lock_on() if flag(a, "on") else ctl.lock_off(),
        "link": lambda a: ctl.link_on(a["kind"]) if a.get("kind") in ("wifi", "ethernet")
        else ctl.link_off() if "kind" in a and a["kind"] is None else (_ for _ in ()).throw(KeyError("kind")),
        "killswitch": lambda a: ctl.killswitch_on() if flag(a, "on") else ctl.killswitch_off(),
        "option": lambda a: ctl.set_option(**_options(a)),
        "tokens": lambda a: ctl.tokens_mode(str(a["mode"])) if "mode" in a
        else ctl.tokens_on() if flag(a, "on") else ctl.tokens_off(),
        "learn": lambda a: ctl.learn_mode(str(a["mode"])) if "mode" in a
        else (forget_rule(a["forget"]) if isinstance(a["forget"], str) else ctl.learn_forget(int(a["forget"])))
        if "forget" in a
        else ctl.learn_reset() if a.get("reset") is True
        else ctl.learn_on() if flag(a, "on") else ctl.learn_off(),
        "telegram": telegram_save,
        "telegram-detect": telegram_detect,
        "telegram-test": lambda a: ctl.telegram_test(),
        "telegram-forget": lambda a: ctl.telegram_forget(),
        "unpair": lambda a: ctl.phone_unpair(str(a["id"])),
    }

    class H(BaseHTTPRequestHandler):
        server_version = f"ClaudeLock/{__version__}"
        protocol_version = "HTTP/1.1"          # keep-alive: the phone polls every few seconds
        timeout = 90                           # a phone that vanished in the middle of something does not hold a thread

        def log_message(self, fmt, *args):     # quiet: the journal gets only real problems
            pass

        def _send(self, code: int, body) -> None:
            data = json.dumps(body, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if code >= 400:                       # an unread body must not leak into the next request
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> bytes:
            """The request body, with Content-Length or chunked (Dart's HttpClient sends chunked)."""
            if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
                out = b""
                while len(out) < BODY:
                    size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                    if size == 0:
                        self.rfile.readline()
                        break
                    out += self.rfile.read(size)
                    self.rfile.readline()
                return out
            n = int(self.headers.get("Content-Length", 0) or 0)
            return self.rfile.read(min(n, BODY)) if n else b""

        def _auth(self) -> dict | None:
            ip = self.client_address[0]
            if fails.blocked(ip):
                self._send(429, {"error": "Too many wrong tokens, try again in 10 minutes"})
                return None
            h = self.headers.get("Authorization", "")
            tok = h[7:] if h.startswith("Bearer ") else ""
            th = _hash(tok) if tok else ""
            for d in devices():
                if th and hmac.compare_digest(d["hash"], th):
                    if time.time() - d.get("last_seen", 0) > 60:
                        with seen_lock:
                            all_ = devices()
                            for x in all_:
                                if x["id"] == d["id"]:
                                    x["last_seen"], x["last_ip"] = time.time(), ip
                            _save_devices(all_)
                    return d
            fails.add(ip)
            time.sleep(1)
            self._send(401, {"error": "Not paired (or the pairing was removed). Pair the phone again."})
            return None

        def _hung_up(self) -> bool:
            """While we make it wait, a phone sends nothing: whatever arrives is the end of the connection."""
            return bool(select.select([self.connection], [], [], 0)[0])

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/v1/ping":
                return self._send(200, {"app": "claude-lock", "version": __version__, "host": socket.gethostname()})
            dev = self._auth()
            if not dev:
                return
            try:
                refresh_config()
                if u.path == "/v1/status":
                    # addresses: the phone keeps its list current when the computer's IP changes
                    return self._send(200, {
                        **snapshot_json(ctl.snapshot()), "addresses": addresses(), "device": dev["id"],
                        "version": __version__, "platform": "windows" if system.WINDOWS else "linux",
                        "tasks": tasks.brief(ctl.cfg) if ctl.cfg.remote_sessions else None,
                        "changes": bool(ctl.cfg.remote_sessions),     # this version shows them, and keeps prompts
                        "review": bool(ctl.cfg.remote_sessions),      # finished tasks can be judged
                        "route": routes.brief(ctl.cfg),               # the smart route, and what it suggests
                        "dismiss": True,                              # takes sessions off the interrupted list
                        "files": bool(ctl.cfg.remote_sessions),       # and takes files with a message
                        "settings": {k: getattr(ctl.cfg, k) for k in OPTION_KEYS}})
                if u.path == "/v1/devices":
                    return self._send(200, ctl.phone_status()["devices"])
                if u.path == "/v1/tailscale":
                    # setting it up stays at the computer, so without the links: the one to sign in would let
                    # whoever opens it put this computer into a network of theirs
                    d = ctl.tailscale_status()
                    return self._send(200, {**{k: d[k] for k in ("installed", "state", "ip", "name", "exit", "offered", "ready", "busy")},
                                            "steps": [{k: s[k] for k in ("key", "title", "done", "text")} for s in d["steps"]]})
                if u.path == "/v1/events":
                    return self._send(200, events(int(q.get("n", ["40"])[0])))
                if u.path == "/v1/wait":           # the phone app in the background: one open question, no polling
                    since = float(q.get("since", ["0"])[0])
                    if not since:                  # from now on
                        return self._send(200, {"now": time.time(), "alerts": []})
                    return self._send(200, wait_event(since, max(1, min(float(q.get("s", ["60"])[0]), 150))))
                if u.path == "/v1/history":
                    hours = int(q.get("hours", ["24"])[0])
                    h = ctl.history(hours)
                    ok = sum(d["ok"] for d in h)
                    fail = sum(d["fail"] for d in h)
                    ms = sorted(d["ms"] for d in h if d.get("ms"))
                    return self._send(200, {
                        "hourly": ctl.hourly(h, hours), "profiles": ctl.per_profile(h),
                        "uptime": ok / (ok + fail) if ok + fail else None,
                        "median_ms": ms[len(ms) // 2] if ms else None,
                        "p95_ms": ms[min(len(ms) - 1, int(len(ms) * .95))] if ms else None,
                        "drops": sum(1 for e in events(500) if e["kind"] == "down" and time.time() - e["t"] < hours * 3600)})
                if u.path == "/v1/usage":
                    r = usage.report(int(q.get("days", ["7"])[0]))
                    return self._send(200, {**r, "projects": [{k: v for k, v in x.items() if k != "path"} for x in r["projects"][:20]]})
                if u.path == "/v1/routes":
                    return self._send(200, ctl.routes_status())
                if u.path == "/v1/profiles":
                    cur = ctl.pinned_id()
                    return self._send(200, [{"id": p.id, "name": p.name, "group": p.group, "proto": p.proto,
                                             "core": p.core, "server": p.server, "tested": p.tested, "current": p.id == cur}
                                            for p in ctl.throne.profiles()])
                if u.path == "/v1/session" or u.path.startswith("/v1/session/"):
                    remote.need(ctl.cfg)
                    one = lambda k, d="": q.get(k, [d])[0]     # noqa: E731
                    if u.path == "/v1/session":
                        return self._send(200, remote.open_(one("id"), ctl.cfg, int(one("before")) if one("before") else None))
                    if u.path == "/v1/session/wait":
                        return self._send(200, remote.follow(one("id"), ctl.cfg, max(0, int(one("at", "0"))), one("sign"),
                                                             max(0, min(float(one("s", "25")), 60)), self._hung_up))
                    if u.path == "/v1/session/item":
                        return self._send(200, remote.item(one("id"), max(0, int(one("at", "0"))), int(one("n", "0"))))
                    if u.path == "/v1/session/start":
                        return self._send(200, {"folders": remote.folders(), "past": remote.past()})
                if u.path in ("/v1/projects", "/v1/project", "/v1/tasks", "/v1/review"):
                    remote.need(ctl.cfg)
                    if u.path == "/v1/review":
                        return self._send(200, review.view(q.get("id", [""])[0], ctl.cfg))
                    if u.path == "/v1/projects":
                        return self._send(200, {"projects": projects.found(ctl.cfg, "fresh" in q)})
                    if u.path == "/v1/project":
                        return self._send(200, projects.detail(q.get("path", [""])[0], ctl.cfg))
                    return self._send(200, tasks.view(ctl.cfg))
                if u.path in ("/v1/changes", "/v1/change", "/v1/prompts"):
                    remote.need(ctl.cfg)
                    if u.path == "/v1/prompts":
                        return self._send(200, {"prompts": prompts.all_()})
                    a = {k: v[0] for k, v in q.items()}
                    if u.path == "/v1/change":
                        return self._send(200, changes.one(place(a), text(a, "path"), text(a, "commit", False), ctl.cfg))
                    return self._send(200, changes.commit_view(place(a), a["commit"], ctl.cfg) if "commit" in a else changes.view(place(a), ctl.cfg))
                if u.path == "/v1/rules":
                    return self._send(200, RULES)
                if u.path == "/v1/settings":
                    return self._send(200, {k: getattr(ctl.cfg, k) for k in OPTION_KEYS})
                return self._send(404, {"error": "unknown path"})
            except OpError as e:
                return self._send(409, {"error": str(e)})
            except (ValueError, KeyError) as e:
                return self._send(400, {"error": f"bad request: {e}"})
            except (ConnectionError, ssl.SSLError):    # the phone was put away: nobody to answer
                self.close_connection = True
            except Exception as e:
                traceback.print_exc()
                return self._send(500, {"error": str(e)})

        def _file(self, dev: dict, q: dict) -> None:
            """A file for a message: the body as it is, written to the disk as it comes in."""
            from .core import event
            try:
                refresh_config()
                remote.need(ctl.cfg)
                res = remote.receive(text(q, "key"), text(q, "name"), int(self.headers.get("Content-Length") or 0), self.rfile.read)
                event("phone", f"{dev['name']}: {res['message']}")
                return self._send(200, {"ok": True, **res})
            except OpError as e:
                return self._send(409, {"ok": False, "message": str(e)})
            except (KeyError, ValueError) as e:
                return self._send(400, {"ok": False, "message": f"bad request: {e}"})
            except (ConnectionError, TimeoutError, ssl.SSLError):     # the phone left: it sends the file again
                self.close_connection = True
            except OSError as e:                       # the disk is full, for one
                return self._send(500, {"ok": False, "message": f"The file could not be saved: {e.strerror or e}"})

        def do_POST(self):
            u = urlparse(self.path)
            dev = self._auth()
            if not dev:
                return
            if u.path == "/v1/session/file":
                return self._file(dev, {k: v[0] for k, v in parse_qs(u.query).items()})
            try:
                body = json.loads(self._body() or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._send(400, {"error": "bad JSON"})
            name = u.path.removeprefix("/v1/actions/")
            fn = actions.get(name) if u.path.startswith("/v1/actions/") else None
            if not fn:
                return self._send(404, {"error": "unknown action"})
            try:
                refresh_config()
                res = fn(body)
                res = res if isinstance(res, dict) else {"message": res}
                from .core import event
                event("phone", f"{dev['name']}: {name} → {res['message']}")
                return self._send(200, {"ok": True, **res})
            except OpError as e:
                return self._send(409, {"ok": False, "message": str(e)})
            except (KeyError, ValueError, TypeError) as e:
                return self._send(400, {"ok": False, "message": f"bad request: {e}"})
            except Exception as e:
                traceback.print_exc()
                return self._send(500, {"ok": False, "message": str(e)})

    return H


OPTION_KEYS = ("on_drop", "freeze_max", "auto_resume", "failover_profiles", "failover_after", "kill_switch",
               "auto_connect", "smart_route", "daily_report", "daily_report_hour", "tasks_at_once")
_OPTION_OK = {
    "on_drop": lambda v: v in ("freeze", "kill"),
    "freeze_max": lambda v: type(v) is int and 60 <= v <= 7200,
    "auto_resume": lambda v: type(v) is bool,
    "failover_profiles": lambda v: isinstance(v, list) and all(type(x) is int for x in v),
    "failover_after": lambda v: type(v) is int and 10 <= v <= 3600,
    "auto_connect": lambda v: type(v) is bool,
    "smart_route": lambda v: type(v) is bool,
    "daily_report": lambda v: type(v) is bool,
    "daily_report_hour": lambda v: type(v) is int and 0 <= v <= 23,
    "tasks_at_once": lambda v: type(v) is int and 1 <= v <= 6,
}


def _options(a: dict) -> dict:
    """Only settings the phone may change, only values the watchdog can use. The kill-switch has its own
    action: writing its setting alone would not load the firewall rule."""
    if not a or not all(k in _OPTION_OK and _OPTION_OK[k](v) for k, v in a.items()):
        raise ValueError("unknown setting or value")
    return a


def _config_stamp() -> int:
    try:
        return config.CONFIG_FILE.stat().st_mtime_ns
    except OSError:
        return 0


def _exit_msg(d: dict) -> str:
    if not d.get("ok"):
        raise OpError(f"Exit check failed: {d.get('error')}")
    return f"Claude comes out in {d['country']} ({d['ip']})" + (" — a blocked region!" if d.get("bad") else "")


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exception(), OSError):       # a phone that lost its network is no error of ours
            super().handle_error(request, client_address)

    def secure(self, cert: Path, key: Path) -> None:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(cert, key)
        # the handshake happens in the connection's own thread: one phone that stops in the middle of it (out of
        # reach, asleep) would otherwise keep every other phone waiting
        self.socket = tls.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)


def serve(ctl) -> None:
    """Run the API (claude-lock-api.service). sudo never prompts from here: actions that need the
    password say so instead of opening a dialog on an unattended screen."""
    os.environ["CLAUDE_LOCK_NOPROMPT"] = "1"
    ensure_cert()
    srv = Server(("0.0.0.0", ctl.cfg.api_port), make_handler(ctl, _Fails()))
    srv.secure(CERT, KEY)
    print(f"[claude-lock api] listening on :{ctl.cfg.api_port} ({', '.join(addresses())}), "
          f"{len(devices())} paired device(s), fingerprint {fingerprint()[:16]}…", flush=True)
    remote.Announcer(ctl.cfg).start()
    tasks.Runner(ctl.cfg).start()
    srv.serve_forever()


def service_file(exe: str) -> str:
    return ("[Unit]\nDescription=Claude Lock API for the phone app\nAfter=network-online.target\n\n"
            f"[Service]\nType=simple\nExecStart={exe} serve\nRestart=always\nRestartSec=5\n\n"
            "[Install]\nWantedBy=default.target\n")


def service_running() -> bool:
    return system.svc_active(SERVICE)

