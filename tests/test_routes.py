"""The smart route: real sockets on this computer, a pretend Throne and a pretend past. Linux and Windows.
Run: python tests/test_routes.py"""
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="claude-lock-routes-"))
os.environ.update(XDG_STATE_HOME=str(TMP / "state"), XDG_CONFIG_HOME=str(TMP / "config"), XDG_CACHE_HOME=str(TMP / "cache"), CLAUDE_CONFIG_DIR=str(TMP / "claude"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for s in (sys.stdout, sys.stderr):
    s.reconfigure(encoding="utf-8")
from claudelock import api, config, core, routes, system  # noqa: E402

failed = []


def ok(cond, what, extra=""):
    print(("  ✓ " if cond else "  ✗ ") + what + ("" if cond else f"   <<< {str(extra)[:700]}"), flush=True)
    if not cond:
        failed.append(what)


# ---------- servers ----------
def server(answer=True):
    s = socket.create_server(("127.0.0.1", 0))

    def go():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            if answer is False:                        # lets everybody in and hangs up at the first word, as a filter does
                c.recv(1)
                c.close()
    threading.Thread(target=go, daemon=True).start()
    return s.getsockname()[1]


free = socket.socket()
free.bind(("127.0.0.1", 0))                            # taken, and nobody listens
UP, CUT, DEAD = server(), server(False), free.getsockname()[1]
bound = []
system.bind_socket = lambda s, iface: bound.append(iface)
system.default_iface = lambda: "eth0"

# ---------- a pretend Throne ----------
DB = TMP / "throne.db"
box = lambda port, **k: json.dumps({"server": "127.0.0.1", "server_port": port, **k})  # noqa: E731
xray = lambda port, **k: json.dumps({"settings": {"address": "127.0.0.1", "port": port}, "streamSettings": {"network": "tcp", **k}})  # noqa: E731
rows = [(1, "vless", "one", box(UP), 100, "DE"), (2, "xrayvless", "two", xray(UP), 200, "DE"), (3, "vmess", "dead", box(DEAD), 50, "DE"),
        (4, "hysteria", "udp", box(DEAD), 300, "DE"), (5, "vless", "abroad", box(UP), 90, "US"), (6, "vless", "blocked", box(UP), 10, "IR"),
        (7, "xrayvless", "cut", xray(CUT, security="tls", tlsSettings={"serverName": "a.example"}), 40, "DE"), (8, "vless", "never tested", box(UP), 0, ""),
        (9, "xrayvless", "h3", xray(DEAD, security="tls", tlsSettings={"alpn": ["h3"]}), 0, "")]
with sqlite3.connect(DB) as x:
    x.executescript("""create table groups (id integer, name text, route_id integer);
        create table profiles (id integer primary key, type text, name text, gid integer, outbound_json text, latency integer, test_country text);
        create table settings (key text primary key, value text);
        create table route_profiles (id integer primary key, name text);
        create table route_rules (route_profile_id integer, rule_order integer, name text, outbound_id integer);""")
    x.executemany("insert into profiles (id, type, name, gid, outbound_json, latency, test_country) values (?, ?, ?, 0, ?, ?, ?)", rows)
cfg = config.load()
cfg.throne_db, cfg.blocked_countries, cfg.profile_id, cfg.failover_profiles = str(DB), ["IR"], 1, []
ctl = core.Controller(cfg)
now = time.time()
minute = lambda ago, p, ok=14, fail=0, **k: {"t": now - ago * 60, "ok": ok, "fail": fail, "p": p, "ms": 200, **k}  # noqa: E731


def past(*l):
    core.STATE_DIR.mkdir(parents=True, exist_ok=True)
    core.HISTORY.write_text("".join(json.dumps(m) + "\n" for m in sorted(l, key=lambda m: m["t"])))


order = lambda **k: [x["id"] for x in routes.rank(ctl, **k)]  # noqa: E731
one = lambda i, r=None: next(x for x in routes.rank(ctl, r) if x["id"] == i)  # noqa: E731

print("does the server answer")
ends = {e["id"]: e for e in ctl.throne.endpoints()}
ok([i for i, e in ends.items() if e["udp"]] == [4, 9] and ends[7]["tls"] and ends[7]["sni"] == "a.example", "what Throne knows about them is read", ends)
r = routes.probe(list(ends.values()), "eth0")
ok(r[1]["ok"] and r[2]["ok"] and r[1]["ms"] is not None, "a server that answers", r)
ok(r[3]["ok"] is False and r[7]["ok"] is False, "one that does not, and one that cuts the connection at its first word", (r[3], r[7]))
ok(r[4]["ok"] is None and "UDP" in r[4]["why"] and r[9]["ok"] is None, "UDP is never called dead", (r[4], r[9]))
ok(set(bound) == {"eth0"}, "always past the tunnel, over the network card")


def refuse(s, iface):
    raise PermissionError("no")


keep, system.bind_socket = system.bind_socket, refuse
ok(routes.probe([ends[1]], "eth0")[1]["ok"] is None, "where that is impossible nothing is claimed")
system.bind_socket = keep

print("the order")
past()
m = {str(k): v for k, v in r.items()}
ok(order(measured=m)[-2:] == [7, 3] or order(measured=m)[-2:] == [3, 7], "servers that do not answer come last", order(measured=m))
ok(6 not in order(measured=m) and 8 not in order(measured=m), "none that comes out in a blocked country, and none that nothing is known about", order(measured=m))
ok(order(measured=m).index(5) > order(measured=m).index(4), "another country only after those of this one", order(measured=m))
past(*(minute(i, 4) for i in range(300)), *(minute(400 + i, 2, 7, 7) for i in range(300)))
l = order(measured=m)
ok(l[0] == 4 and l.index(2) > l.index(1), "one that proved itself first, one that kept failing after an unknown one", l)
ok("100.0% up in 5 h" in routes.says(one(4, m)) and "not measured (UDP)" in routes.says(one(4, m)), "and it says why", routes.says(one(4, m)))
past(*(minute(i, 2, 0, 14, off=True) for i in range(300)))
ok(one(2, m)["minutes"] == 0, "a computer without network is not the profile's fault")
past(*(minute(i, 2, cc="IR") for i in range(50)))
ok(2 not in order(measured=m), "where Claude really came out counts more than Throne's own test")
cfg.failover_profiles = [3, 5]
ok(sorted(order(measured=m)) == [1, 3, 5], "your own backup profiles are the whole choice", order(measured=m))
cfg.failover_profiles = []
past()
ok(routes.best(ctl, {"r": m}, {1, 2})["id"] == 4 and routes.best(ctl, {"r": m}, {1, 2, 4, 5}) is None, "never to one whose server is dead")

print("a suggestion")
past(*(minute(i, 1) for i in range(60)), *(minute(100 + i, 2) for i in range(600)))
ok(routes.measure(ctl)["suggest"] is None, "none while all is well")
past(*(minute(i, 1, *((4, 10) if i in (5, 6, 30, 50) else (14, 0))) for i in range(60)), *(minute(100 + i, 2) for i in range(600)))
d = routes.measure(ctl)
ok(d["suggest"] and d["suggest"]["id"] == 2 and d["suggest"]["drops"] == 3, "three drops in an hour: the one that held is named", d["suggest"])
cfg.smart_route = True
ok(routes.status(ctl)["suggest"]["id"] == 2 and "up in 10 h" in routes.status(ctl)["suggest"]["text"], "with the reason")
cfg.profile_id = 2
ok(routes.status(ctl)["suggest"] is None, "no longer, once it is used")
cfg.profile_id = 1
cfg.smart_route = False
ok(routes.brief(cfg) == {"on": False, "at": 0, "suggest": None}, "switched off it says nothing")

print("after a drop")
went, said = [], []
ctl.set_profile = lambda pid, **k: (went.append(pid), setattr(cfg, "profile_id", pid))[0]
core.alert = lambda cfg, kind, title, body, urgent=True: said.append((title, body))
tried = ctl._to_the_healthiest(set(), "1 (one)", print)
ok(went == [2] and tried == {1, 2} and said[0][0] == "Switched profile", "straight to the healthiest", (went, tried, said))
for _ in range(2):
    tried = ctl._to_the_healthiest(tried, "x", print)
ok(went == [2, 4, 5], "then on to the next ones", went)
tried = ctl._to_the_healthiest(tried, "x", print)
ok(went == [2, 4, 5, 2] and tried == {5, 2}, "and when all were tried, from the start", (went, tried))
with sqlite3.connect(DB) as x:
    x.execute("update profiles set outbound_json=? where id in (1, 2, 5, 7, 8)", (box(DEAD),))
n = len(went)
ok(ctl._to_the_healthiest({2}, "x", print) == {2} and len(went) == n, "no server answers at all: that is the internet, Throne is left alone")

print("the watchdog with it")
cfg.smart_route, cfg.kill_switch, cfg.auto_connect, cfg.interval, cfg.failover_after, cfg.fails_to_kill = True, False, False, 1, 10, 2
calls, clock = [], {"t": time.time()}


class Clock:
    monotonic = staticmethod(time.monotonic)
    time = staticmethod(lambda: clock["t"])

    @staticmethod
    def sleep(s):
        clock["t"] += s
        if clock["t"] > end:
            raise KeyboardInterrupt


real, core.time = core.time, Clock
end = clock["t"] + 75
system.proxy_check = lambda *a, **k: system.ProxyCheck(False, error="timed out")
ctl.throne.running = lambda: True
core.sessions.live = lambda: []
core.sessions.freeze = lambda: []
start, routes.Measurer.start = routes.Measurer.start, lambda self: calls.append("measures")
ctl._to_the_healthiest = lambda tried, was, say: (calls.append(round(clock["t"] - end + 75)), tried | {1})[1]
try:
    ctl.watch()
except KeyboardInterrupt:
    pass
core.time = real
ok(calls[0] == "measures" and len(calls) >= 4 and 10 <= calls[1] <= 14 and all(9 <= b - a <= 13 for a, b in zip(calls[1:], calls[2:])),
   "first after the time you set, then sooner", calls)

print("the API")
ok(api._options({"smart_route": True}) == {"smart_route": True}, "the phone can switch it")
try:
    api._options({"smart_route": 1})
    ok(False, "only with yes or no")
except ValueError:
    ok(True, "only with yes or no")

shutil.rmtree(TMP, ignore_errors=True)
print("\n" + (f"{len(failed)} FAILED: {failed}" if failed else "all good"))
sys.exit(bool(failed))
