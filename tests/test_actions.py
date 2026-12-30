"""Exercise every action against a copy of the Throne database, with fake /etc/hosts and Claude
settings, and with every process-level effect (Throne stop/start, systemctl, sudo, kill) mocked.
Nothing on the real system is touched. Run: python tests/test_actions.py [path/to/throne.db]"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="claude-lock-test-"))
os.environ["XDG_STATE_HOME"] = str(TMP / "state")
os.environ["XDG_CONFIG_HOME"] = str(TMP / "config")
os.environ["XDG_CACHE_HOME"] = str(TMP / "cache")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from types import SimpleNamespace  # noqa: E402
from claudelock import config, core, sessions, system, throne, traymenu  # noqa: E402

src = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / ".config/Throne/config/throne.db")
db = TMP / "throne.db"
with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as a, sqlite3.connect(db) as b:
    a.backup(b)
hosts = TMP / "hosts"
hosts.write_text("127.0.0.1 localhost\n")
settings = TMP / "settings.json"
settings.write_text(json.dumps({"model": "x", "env": {"FOO": "1"}}))

calls = []
ORIG_SUDO = system.sudo
system.HOSTS = hosts
system.kill_claude = lambda: (_ for _ in ()).throw(AssertionError("kill_claude must not run in tests"))
# never touch a real process: no Claude PIDs exist as far as the code can tell, signals are recorded
system.claude_pids = lambda: list(fake_pids)
fake_pids: list = []
sessions.os = type("FakeOS", (), {"kill": staticmethod(lambda pid, sig: calls.append(("signal", pid, sig))),
                                  "__getattr__": lambda self, k: getattr(os, k)})()
sessions.os = __import__("types").SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")})
sessions.os.kill = lambda pid, sig: calls.append(("signal", pid, sig))
sessions._cg_freeze = lambda pid, on: False   # no real cgroups: the SIGSTOP fallback is what gets recorded
sessions._cg_frozen = lambda pid: False
sessions.time = __import__("types").SimpleNamespace(time=__import__("time").time, sleep=lambda s: None)
system.killswitch_apply = lambda ranges, interactive=True: calls.append(("nft", "apply")) or True
system.killswitch_remove = lambda: calls.append(("nft", "remove"))
system.killswitch_active = lambda ranges: None
system.killswitch_ready = lambda ranges: False
system.killswitch_current = lambda ranges: True
system.default_iface = (lambda real: lambda: real() or "eth9")(system.default_iface)      # also on a machine without a network
nm = {"metric": ("-1", "-1")}
system.nm_connection = lambda iface: f"conn-{iface}"
system.nm_metrics = lambda conn: nm["metric"]
system.nm_set_metric = lambda conn, iface, v4, v6: (calls.append(("metric", conn, v4)), nm.update(metric=(v4, v6)))
launched = []
sessions.subprocess = __import__("types").SimpleNamespace(Popen=lambda cmd, **k: launched.append(cmd))
system.notify = lambda *a, **k: None
system.sudo = lambda cmd, input=None, timeout=120: (calls.append(("sudo", cmd)),
                                                    system.run(cmd, 10, input))[1]
svc_state = {"active": False}


def fake_svc(*args):
    calls.append(("svc", args))
    if "enable" in args or "restart" in args:
        svc_state["active"] = True
    if "disable" in args:
        svc_state["active"] = False
    import subprocess
    return subprocess.CompletedProcess(args, 0, "", "")


system.svc = fake_svc
system.svc_active = lambda name: svc_state["active"]
system.svc_enabled = lambda name: svc_state["active"]
system.proxy_check = lambda *a, **k: system.ProxyCheck(True, 100.0, 404)
running = {"v": True}
throne.Throne.running = staticmethod(lambda: running["v"])
throne.Throne.stop = lambda self: (calls.append(("throne", "stop")), running.update(v=False))
throne.Throne.start = lambda self: (calls.append(("throne", "start")), running.update(v=True))
core.Controller._install_service = lambda self: calls.append(("install-service",))
core.BOT_SERVICE_FILE = TMP / "claude-lock-bot.service"

cfg = config.Config(throne_db=str(db), claude_settings=str(settings), route_profile_id=2)
c = core.Controller(cfg)


def rule():
    with sqlite3.connect(db) as x:
        return x.execute("select outbound_id, rule_order from route_rules where name=?", (cfg.rule_name,)).fetchone()


def orders():
    with sqlite3.connect(db) as x:
        return [r[0] for r in x.execute("select rule_order from route_rules where route_profile_id=? order by rule_order",
                                        (cfg.route_profile_id,))]


def bound():
    return {p.id: p.bound for p in c.throne.profiles() if p.bound}


def ok(cond, what):
    print(("  ✓ " if cond else "  ✗ ") + what)
    if not cond:
        sys.exit(1)


log = lambda m: None  # noqa: E731
xray = next(p for p in c.throne.profiles() if p.core == "Xray")
box = next(p for p in c.throne.profiles() if p.core == "sing-box" and p.server)

print("a hosts backup this user cannot write (left by the first version, as root)")
old_backup = core.STATE_DIR / "hosts.before-lock"
old_backup.write_text("old")
old_backup.chmod(0o400)
system.hosts_block(["claude.ai"], core.STATE_DIR)
ok(system.hosts_blocked() and old_backup.read_text() == "127.0.0.1 localhost\n", "is replaced, and the lock goes on")
system.hosts_unblock()

print("start from the copy as it is now")
c.lock_off(log)
ok(rule() is None, "off: rule removed")
ok(orders() == list(range(min(orders()), min(orders()) + len(orders()))), "off: rule orders stay contiguous")
ok(not bound(), "off: no interface bindings left")
ok("claude-lock" not in hosts.read_text(), "off: hosts block removed")
ok("HTTPS_PROXY" not in settings.read_text() and '"FOO": "1"' in settings.read_text(), "off: env removed, other keys kept")
ok(not svc_state["active"], "off: watchdog disabled")

print("lock on")
c.cfg.profile_id = xray.id
c.lock_on(log)
ok(rule() and rule()[0] == xray.id, f"on: rule routes to {xray.id}")
ok(system.hosts_blocked(), "on: hosts block present")
ok(json.loads(settings.read_text())["env"]["HTTPS_PROXY"] == cfg.proxy, "on: env set")
ok(svc_state["active"], "on: watchdog enabled")
ok(len(orders()) == len(set(orders())), "on: rule orders unique")
c.lock_on(log)
ok(hosts.read_text().count(system.HOSTS_BEGIN) == 1, "on twice: still one hosts block")

print("wifi on (xray profile)")
c.wifi_on(log)
ifc = c.wifi_lock()
ok(ifc and bound() == {xray.id: ifc}, f"wifi: xray profile {xray.id} bound to {ifc}")
with sqlite3.connect(db) as x:
    j = json.loads(x.execute("select outbound_json from profiles where id=?", (xray.id,)).fetchone()[0])
ok(j["streamSettings"]["sockopt"]["interface"] == ifc, "wifi: xray sockopt.interface set")

print("switch to a sing-box profile: binding moves")
c.set_profile(box.id, log)
ok(rule()[0] == box.id, f"profile: rule now {box.id}")
ok(bound() == {box.id: ifc}, "profile: binding moved, old one cleared")
with sqlite3.connect(db) as x:
    j = json.loads(x.execute("select outbound_json from profiles where id=?", (xray.id,)).fetchone()[0])
ok("sockopt" not in j.get("streamSettings", {}), "profile: empty sockopt removed from xray profile")

print("profile changed in Throne's window, then sync")
with sqlite3.connect(db) as x:
    x.execute("update route_rules set outbound_id=? where name=?", (xray.id, cfg.rule_name))
msg = c.sync(log)
ok(c.cfg.profile_id == xray.id and bound() == {xray.id: ifc}, f"sync: config + binding follow Throne ({msg})")
ok(c.sync(log).endswith("(nothing to change)"), "sync twice: nothing to change")

print("snapshot")
s = c.snapshot()
ok(s.lock_state == "on" and s.wifi_bound_ok and s.profile.id == xray.id, f"snapshot: {s.health[1]}")

print("watchdog holds fire during an action")
ok(not core.MAINTENANCE.exists(), "maintenance flag cleared after actions")
ok(not core.OP_STATE.exists(), "op state cleared after actions")

print("LAN only: Claude on the cable, the rest moves to Wi-Fi")
eth = system.ethernet_iface()
if eth:
    real_default = system.default_iface
    system.default_iface = lambda: eth
    system.links = (lambda orig: lambda: [system.Link(l.iface, l.kind, True, l.ip or "10.0.0.2", l.name)
                                         for l in orig()])(system.links)
    c.lan_on(log)
    ll = c.link_lock()
    ok(ll == {"iface": eth, "kind": "ethernet"}, f"lan: link lock is {ll}")
    ok(bound() == {xray.id: eth}, "lan: profile bound to the LAN card")
    ok(("metric", f"conn-{eth}", "900") in calls, "lan: LAN metric raised so the rest uses Wi-Fi")
    s = c.snapshot()
    ok(s.link_kind == "ethernet" and s.link_name == "LAN", "lan: snapshot says LAN")
    c.wifi_on(log)
    ok(c.link_lock()["kind"] == "wifi" and nm["metric"] == ("-1", "-1"), "wifi after lan: old metric restored first")
    system.default_iface = real_default
else:
    print("  (no LAN card here: skipped)")

print("wifi off, lock off")
c.wifi_off(log)
ok(not bound() and c.wifi_lock() is None, "wifi off: bindings cleared")
c.lock_off(log)
ok(rule() is None and not system.hosts_blocked() and not svc_state["active"], "off: all undone")
ok(hosts.read_text() == "127.0.0.1 localhost\n", "off: hosts file exactly restored")
ok(all(r[0] != "kill" for r in calls), "never killed anything")
ok(not core.REROUTE.exists(), "off: no route metric left changed")

print("background actions: result file, cancel puts Throne back, settings saved")
c.lock_on(log)
oid = "t1"
core.OPS_DIR.mkdir(parents=True, exist_ok=True)
c.run_op(oid, {"name": "set_option", "kwargs": {"failover_profiles": [xray.id, box.id], "failover_after": 45}})
r = c.op_result(oid)
ok(r["ok"] and r["state"] == "done", f"set_option ran in the background path: {r['msg']}")
ok(config.load().failover_profiles == [xray.id, box.id], "backup profiles really saved to config.toml")
c.run_op("t2", {"name": "no_such_thing"})
ok(not c.op_result("t2")["ok"], "unknown actions are refused")

orig_stop = throne.Throne.stop


def stop_then_cancel(self):
    orig_stop(self)
    raise core.Cancelled("Cancelled")            # the Cancel button lands while Throne is down


throne.Throne.stop = stop_then_cancel
c.run_op("t3", {"name": "link_on", "args": ["wifi"]})
throne.Throne.stop = orig_stop
r = c.op_result("t3")
ok(r.get("cancelled") and not r["ok"], "cancel is reported as cancelled")
ok(running["v"], "Throne was started again after the cancel")
ok(not core.MAINTENANCE.exists() and not core.OP_STATE.exists(), "no maintenance flag or busy state left behind")
calls_before = sum(1 for x in calls if x == ("throne", "stop"))
c.link_on("wifi", log)
c.link_on("wifi", log)
ok(sum(1 for x in calls if x == ("throne", "stop")) - calls_before == 1, "a second identical link lock does not restart Throne")
c.link_off(log)
calls_before = sum(1 for x in calls if x == ("throne", "stop"))
c.link_off(log)
ok(sum(1 for x in calls if x == ("throne", "stop")) == calls_before, "releasing an unset link lock does not restart Throne")
s = c.snapshot()
core.OP_STATE.write_text(json.dumps({"op": "x", "msg": "busy", "pid": os.getpid(), "started": __import__("time").time()}))
ok(c.snapshot().health[0] != "busy", "a running action no longer hides the real status")
core.OP_STATE.unlink()
c.lock_off(log)

print("connect: the first start, and Throne that is not running")
real_clock, real_check, real_port = core.time, system.proxy_check, system.port_listening
ticks = {"t": __import__("time").time()}
core.time = __import__("types").SimpleNamespace(time=lambda: ticks["t"], sleep=lambda s: ticks.update(t=ticks["t"] + s))
good = {"ids": None}                               # the profiles that answer (None: all)


def by_profile(*a, **k):
    ticks["t"] += 0.1
    up = running["v"] and (good["ids"] is None or (rule() or [None])[0] in good["ids"])
    return system.ProxyCheck(up, 100.0 if up else None, error="" if up else "proxy refused")


def remembered():
    with sqlite3.connect(db) as x:
        return dict(x.execute("select key, value from settings where key in ('remember_enable', 'remember_id')"))


def remember(on, pid):
    with sqlite3.connect(db) as x:
        x.executemany("insert or replace into settings (key, value) values (?, ?)", [("remember_enable", on), ("remember_id", str(pid))])


def restarts():
    return sum(1 for x in calls if x == ("throne", "start"))


def message(fn):
    try:
        return fn()
    except core.OpError as e:
        return f"refused: {e}"


system.proxy_check, system.port_listening = by_profile, lambda port: running["v"]
c.cfg.failover_profiles, c.cfg.profile_id = [], 0
remember("false", box.id)
s = c.snapshot()
ok(s.profile.id == box.id and s.connect_label == "Connect" and not s.auto_connect_due,
   "never locked: Throne's own profile is offered, one button connects, nothing starts by itself")
running["v"] = False
c.lock_on(log)
ok(rule()[0] == box.id and c.cfg.profile_id == box.id and running["v"], "one press: profile adopted, Throne started, rule added")
ok(remembered()["remember_enable"] == "true", "and Throne connects by itself at its next start")
s = c.snapshot()
ok(s.connect_label == "" and not s.auto_connect_due and s.health[0] == "ok", "connected: no button, nothing to start")
n = restarts()
c.lock_on(log)
ok(restarts() == n, "connecting twice does not restart Throne")

running["v"] = False                               # the bug: the rule is there, only Throne is closed
s = c.snapshot()
ok(s.health[1] == "Not connected" and s.connect_label == "Connect" and s.auto_connect_due, "Throne closed: says so, and connects when the app opens")
c.lock_on(log, ask=False)
os.environ.pop("CLAUDE_LOCK_NOPROMPT")
ok(running["v"] and restarts() == n + 1 and c.snapshot().health[0] == "ok", "connect starts it: no detour over Wi-Fi only")
running["v"] = False
c.throne.autoconnect(box.id)
remember("true", -1919)
c.start_throne(log)
ok(remembered()["remember_id"] == str(box.id) and running["v"], "a Throne that remembers no profile gets the pinned one")

good["ids"] = {xray.id}
c.cfg.failover_profiles = [999999, xray.id]
s = c.snapshot()
ok(s.connect_label == "Connect" and not s.auto_connect_due, "a running Throne that does not answer is not restarted by itself")
ok("Locked to" in c.lock_on(log) and rule()[0] == xray.id == c.cfg.profile_id, "the pinned profile is dead: the backup that answers takes over")
good["ids"] = set()
c.cfg.failover_profiles = [box.id]
m = message(lambda: c.lock_on(log))
ok(m.startswith("refused") and "did not answer either" in m and rule()[0] == xray.id == c.cfg.profile_id,
   "nothing answers: says so, and the pinned profile stays")
real_iface, system.default_iface = system.default_iface, lambda: None
n = restarts()
ok("no network connection" in message(lambda: c.lock_on(log)) and restarts() == n, "offline: says so, and leaves Throne alone")
system.default_iface = real_iface
good["ids"] = None

core.OP_STATE.write_text(json.dumps({"op": "x", "msg": "m", "pid": os.getpid(), "started": ticks["t"], "keep": True}))
ok(c.cancel_op() is False, "an action of the watchdog itself is never cancelled: that would stop the watchdog")
core.OP_STATE.unlink()

print("backup profiles from Throne's own tests")
with sqlite3.connect(db) as x:
    x.execute("update profiles set latency=0, test_country=''")
ok("no good test results" in message(c.backups_auto), "nothing tested: says what to do")
ids = [p.id for p in {p.server: p for p in c.throne.profiles() if p.server and p.id != xray.id and p.server != xray.server}.values()][:4]
if len(ids) == 4:
    with sqlite3.connect(db) as x:
        x.executemany("update profiles set latency=?, test_country=? where id=?",
                      [(90, "RU", ids[0]), (300, "FI", ids[1]), (500, "DE", ids[2]), (-1, "DE", ids[3])])
    core.EXIT_STATE.write_text(json.dumps({"country": "DE"}))
    c.cfg.blocked_countries = ["RU"]
    ok(c.suggest_backups() == [ids[2], ids[1]], "same country first, then the fastest; no blocked country, no failed test")
    ok(c.throne.profile(ids[2]).tested == "500 ms · DE", "the profile list shows the test")

print("daily report")
sent_reports = []
real_alert, core.alert = core.alert, lambda cfg, kind, title, body, urgent=True: sent_reports.append((kind, body))
core.HISTORY.write_text(json.dumps({"t": ticks["t"] - 60, "ok": 14, "fail": 1, "ms": 210}) + "\n")
c.cfg.daily_report_hour = 21
day = __import__("datetime").datetime(2026, 12, 29, 20, 59).timestamp()
for t in (day, day + 120, day + 180, day + 3600 * 3 + 120, day + 86400 + 120):
    c._daily_report(t)
ok(len(sent_reports) == 2 and sent_reports[0][0] == "report" and "93.33% up" in sent_reports[0][1], f"once a day, after its hour: {sent_reports[0][1]}")
core.alert = real_alert
core.HISTORY.unlink()

print("watchdog: Throne closed while the lock is on")
c.cfg.auto_connect, c.cfg.kill_switch = True, False
running["v"] = False
rounds = {"n": 0}


def until_back(*a, **k):
    rounds["n"] += 1
    if rounds["n"] > 12:
        raise KeyboardInterrupt
    return by_profile()


system.proxy_check = until_back
real_exit, system.exit_check = system.exit_check, lambda *a: system.Exit(True, "1.2.3.4", "DE", "FRA")
n = restarts()
try:
    c.watch()
except KeyboardInterrupt:
    pass
ok(running["v"] and restarts() == n + 1, "starts it once, and the route comes back")
running["v"], rounds["n"], c.cfg.auto_connect = False, 0, False
try:
    c.watch()
except KeyboardInterrupt:
    pass
ok(not running["v"], "not when connecting by itself is off")
running["v"], c.is_watchdog, c.cfg.kill_switch = True, False, True
core.time, system.proxy_check, system.port_listening, system.exit_check = real_clock, real_check, real_port, real_exit
c.cfg.failover_profiles = []
c.lock_off(log)

print("transcripts: is a session in the middle of a task?")
proj = TMP / "claude" / "projects" / "-work"
proj.mkdir(parents=True)
sessions.PROJECTS_DIR = TMP / "claude" / "projects"
sessions.SESSIONS_DIR = TMP / "claude" / "sessions"
sessions.SESSIONS_DIR.mkdir(parents=True)


def transcript(name, *entries):
    p = proj / f"{name}.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
    return p


U = lambda text: {"type": "user", "message": {"role": "user", "content": text}}  # noqa: E731
A = lambda stop, mid="m1": {"type": "assistant", "message": {"id": mid, "model": "claude-x", "stop_reason": stop,  # noqa: E731
                                                            "usage": {"input_tokens": 10, "output_tokens": 5}, "content": []}}
TR = {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}}
ok(sessions.transcript_info(transcript("a", U("fix it"), A("end_turn")))["mid_task"] is False, "finished answer: not mid-task")
ok(sessions.transcript_info(transcript("b", U("fix it"), A("tool_use")))["mid_task"] is True, "pending tool call: mid-task")
ok(sessions.transcript_info(transcript("c", U("fix it"), A("tool_use"), TR))["mid_task"] is True, "tool result, no answer: mid-task")
ok(sessions.transcript_info(transcript("d", U("fix it")))["mid_task"] is True, "prompt with no answer: mid-task")
ok(sessions.transcript_info(transcript("e", U("x"), A("tool_use"), U("[Request interrupted by user]")))["mid_task"] is False,
   "stopped by the user: not ours to resume")
inf = sessions.transcript_info(transcript("f", {"type": "ai-title", "aiTitle": "Refactor"}, U("fix it"), A("end_turn", "m1"),
                                          A("end_turn", "m1"), A("end_turn", "m2")))
ok(inf["title"] == "Refactor" and inf["last_prompt"] == "fix it" and inf["tokens_out"] == 10, "title, last prompt, tokens (deduped)")

print("tokens per project and day")
from claudelock import usage  # noqa: E402

noon = __import__("datetime").datetime(2026, 12, 29, 12).timestamp()
up = TMP / "usage"
(up / "-shop" / "s1" / "subagents").mkdir(parents=True)
(up / "-docs").mkdir()


def said(mid, days_ago, cwd="/work/shop", **u):
    t = __import__("datetime").datetime.fromtimestamp(noon - days_ago * 86400, __import__("datetime").timezone.utc)
    return json.dumps({"type": "assistant", "timestamp": t.isoformat().replace("+00:00", "Z"), "cwd": cwd, "message": {"id": mid, "usage": u}}) + "\n"


shop = up / "-shop" / "s1.jsonl"
shop.write_text(said("a", 1, input_tokens=100, output_tokens=1) + said("a", 1, input_tokens=100, output_tokens=50, cache_read_input_tokens=9000)
                + "{broken \"usage\" \"assistant\"\n" + said("b", 40, input_tokens=7_000_000))
(up / "-shop" / "s1" / "subagents" / "x.jsonl").write_text(said("c", 0, "/work/shop/api", cache_creation_input_tokens=30))
(up / "-docs" / "s2.jsonl").write_text(said("d", 0, "C:\\work\\docs", output_tokens=20))
for f in up.rglob("*.jsonl"):
    os.utime(f, (noon, noon))
u = usage.report(7, up, noon)
ok([(p["name"], p["used"], p["cached"]) for p in u["projects"]] == [("shop", 180, 9000), ("docs", 20, 0)],
   "one answer in several lines counts once; sub-agents belong to their project; cache reads apart")
ok(u["days"][-1] == "2026-12-29" and u["daily"] == [0, 0, 0, 0, 0, 150, 50] and u["used"] == 200, "per day, older days left out")
with shop.open("a") as f:
    f.write(said("e", 0, output_tokens=5) + said("f", 0, output_tokens=900)[:-1])
os.utime(shop, (noon, noon))
ok(usage.report(7, up, noon)["used"] == 205, "only what was added is read, and not a line still being written")
with shop.open("a") as f:
    f.write("\n")
os.utime(shop, (noon, noon))
ok(usage.report(7, up, noon)["used"] == 1105, "that line counts once it is whole")
shop.unlink()
ok(usage.report(7, up, noon)["used"] == 50, "a deleted transcript is gone from the count")
ok("shop" in usage.text(u) and "Tue 29 Dec: 50" in usage.text(u) and usage.short(1_250_000) == "1.2M", "as text, for Telegram")
ok("not used" in usage.summary(usage.report(3, TMP / "nothing", noon)), "no transcripts at all: says so")

print("the icon beside the clock")
snap = core.Snapshot(throne_installed=True, throne_running=True, port_open=True, profile=throne.Profile(7, "Oslo", "vless", "", "h", 1),
                     proxy=system.ProxyCheck(True, 90.0, 404))
def flat(items):
    return [x for e in items for x in (e, *flat(e.items))]
CFG = config.Config()
tray = lambda s, c=False: traymenu.menu(s, CFG, c)  # noqa: E731
keys = lambda *a: [e.key for e in tray(*a)[2] if e.key]  # noqa: E731
sub = lambda s, t: next((e.items for e in tray(s)[2] if t in e.text), [])  # noqa: E731
ok(keys(None) == ["open", "quit"], "before the first status")
ok(keys(snap) == ["connect", "open", "quit"] and tray(snap)[0] == snap.health[0], "not locked: Connect")
ok(keys(snap, True) == ["open", "quit"], "not while it connects")
snap.rule = snap.hosts = snap.env = snap.watchdog_active = True
snap.sessions = [sessions.Session(1, "s", "/w", "", "x", "cli", "busy")]
ok(keys(snap) == ["freeze", "open", "quit"] and tray(snap)[0] == "ok", "locked and live: Freeze instead")
B = throne.Profile(9, "Backup", "vless", "", "h2", 1)
snap.choices = [snap.profile, B]
snap.links = [system.Link(**{**{f.name: None for f in __import__("dataclasses").fields(system.Link)}, "iface": "w", "kind": "wifi", "connected": True})]
ok([(e.key, e.on) for e in sub(snap, "Profile")] == [("profile:7", True), ("profile:9", False), ("", None), ("profiles", None)], "a profile to pick, the current one marked")
ok([(e.key, e.on) for e in sub(snap, "goes over")] == [("link:", True), ("link:wifi", False)], "only network cards that exist")
P = {"id": "a1", "key": "a1", "label": "api", "question": "Run a command\nrm -rf build", "ask": True, "long": False}
snap.prompts = [P]
ok([e.key for e in sub(snap, "api is waiting")][-2:] == ["approve:a1", "deny:a1"] and any("rm -rf build" == e.text for e in sub(snap, "api is waiting")),
   "an approval, with what it is for")
snap.prompts = [{**P, "long": True}]
ok([e.key for e in sub(snap, "api is waiting") if e.key] == ["open"], "never a yes to something not shown completely")
snap.prompts = [{**P, "question": "\n".join("x" * 20)}]
ok("approve:a1" not in [e.key for e in flat(tray(snap)[2])], "many short lines neither")
snap.prompts = []
snap.interrupted = [{"id": "z"}]
ok("resume" in keys(snap), "interrupted sessions can be resumed")
snap.interrupted = []


class Win(traymenu.Actions):
    snap, ctl, did = snap, SimpleNamespace(cfg=CFG), []
    def __getattr__(self, n):  # noqa: E301
        return lambda *a, **k: self.did.append((n, *a))


names = [n for n in ("answer_prompt", "set_profile", "link_on", "link_off", "phone_enable", "phone_control", "check_exit_msg", "restart_throne", "resume_all")]
Win.ctl.__dict__.update({n: n for n in names})
w = Win()
for k in ("approve:a1", "deny:a1", "profile:7", "profile:9", "link:", "link:wifi", "phone", "control", "exit", "throne", "off"):
    w.tray_pick(k)
ok(w.did == [("act", "answer_prompt", "a1", True), ("act", "answer_prompt", "a1", False), ("act", "set_profile", 9), ("act", "link_on", "wifi"),
             ("act", "phone_enable", True), ("act", "phone_control", True), ("act", "check_exit_msg"), ("act", "restart_throne"), ("front",), ("confirm_off",)],
   "each entry does what it says, and nothing when it is so already")

print("orphans: a session that died while busy")
(sessions.SESSIONS_DIR / "999999.json").write_text(json.dumps(
    {"pid": 999999, "sessionId": "b", "cwd": "/work", "status": "busy", "updatedAt": __import__("time").time() * 1000}))
ok([o.id for o in sessions.orphans()] == ["b"], "orphan found from its stale session file")

print("watchdog: drop → freeze → too long → kill → back → auto-resume")
work = TMP / "work"
work.mkdir()
fake_pids[:] = [4242]
(sessions.SESSIONS_DIR / "4242.json").write_text(json.dumps(
    {"pid": 4242, "sessionId": "c", "cwd": str(work), "status": "busy", "entrypoint": "cli", "name": "w"}))
sessions.PROJECTS_DIR = TMP / "claude" / "projects"
(sessions.PROJECTS_DIR / str(work).replace("/", "-")).mkdir(parents=True, exist_ok=True)
shutil.copy(proj / "c.jsonl", sessions.PROJECTS_DIR / str(work).replace("/", "-") / "c.jsonl")
sessions._proc_state = lambda pid: "T" if any(x[0] == "signal" and x[1] == pid and x[2] == 19 for x in calls[-3:]) else "S"
sessions.claude_bin = lambda: "/usr/bin/claude"
sessions._scope = lambda cmd: cmd
system.run = (lambda orig: lambda cmd, *a, **k: (launched.append(cmd), subprocess_ok(cmd))[1]
              if cmd and cmd[0] in ("tmux", "systemd-run") else orig(cmd, *a, **k))(system.run)


def subprocess_ok(cmd):
    import subprocess
    return subprocess.CompletedProcess(cmd, 0, "", "")


import signal  # noqa: E402
clock = {"t": 1_000_000.0}
core.time = __import__("types").SimpleNamespace(time=lambda: clock["t"], sleep=lambda s: clock.update(t=clock["t"] + s))
script = [False, False, False, False] + [False] * 3 + [True, True, True, True]
state = {"i": 0}


def scripted(*a, **k):
    i = state["i"]
    state["i"] += 1
    if i >= len(script):
        raise KeyboardInterrupt
    if i >= 7:
        fake_pids[:] = []                      # killed: no process left
    return system.ProxyCheck(script[i], 100.0 if script[i] else None, error="" if script[i] else "timed out")


system.proxy_check = scripted
system.exit_check = lambda *a: system.Exit(True, "1.2.3.4", "DE", "FRA")
c.cfg.fails_to_kill, c.cfg.freeze_max, c.cfg.ok_to_recover, c.cfg.interval = 2, 10, 3, 4
c.cfg.resume_in, c.cfg.kill_switch = "tmux", False
c.throne.rule_profile_id = lambda: xray.id
try:
    c.watch()
except KeyboardInterrupt:
    pass
sigs = [x for x in calls if x[0] == "signal"]
ok(("signal", 4242, signal.SIGSTOP) in sigs, "froze the busy session when the route dropped")
ok(("signal", 4242, signal.SIGTERM) in sigs, "killed it once it stayed frozen past freeze_max")
ok(any("--resume c " in " ".join(cmd) for cmd in launched), "resumed it in tmux with --resume when the route came back")
ok(any(c.cfg.resume_prompt in " ".join(cmd) for cmd in launched), "and told Claude to continue")
ok(not sessions.interrupted(), "interrupted list emptied after resuming")
hb = json.loads(core.WATCHDOG_STATE.read_text())
ok(hb["down"] is False and hb["mode"] == "freeze", "heartbeat: back up")
evk = [e["kind"] for e in core.events(30)]
ok({"down", "freeze", "kill", "up", "resume"} <= set(evk), f"events recorded: {sorted(set(evk))}")
ok(json.loads(core.EXIT_STATE.read_text())["country"] == "DE", "exit check stored")

print("watchdog: short drop → freeze → back → the same process simply continues")
calls[:] = [x for x in calls if x[0] != "signal"]
launched.clear()
fake_pids[:] = [5151]
script[:] = [False, False, False, True, True, True]
state["i"] = 0
c.cfg.freeze_max = 600
real_scripted = system.proxy_check


def short(*a, **k):
    i = state["i"]
    state["i"] += 1
    if i >= len(script):
        raise KeyboardInterrupt
    return system.ProxyCheck(script[i], 90.0 if script[i] else None, error="" if script[i] else "timed out")


system.proxy_check = short
try:
    c.watch()
except KeyboardInterrupt:
    pass
sigs = [x for x in calls if x[0] == "signal"]
ok(("signal", 5151, signal.SIGSTOP) in sigs and ("signal", 5151, signal.SIGCONT) in sigs, "frozen, then thawed")
ok(("signal", 5151, signal.SIGTERM) not in sigs and not any("--resume" in " ".join(c_) for c_ in launched),
   "never killed, nothing reopened")
ok(not sessions.FROZEN.exists(), "frozen list cleared")

print("resume loop guard")
for _ in range(3):
    sessions._note_resume("zz")
sessions.remember([sessions.Session(pid=1, id="zz", cwd=str(work), status="busy")], "route down", auto=True)
c.resume_all(only_auto=True)
ok(not any("--resume zz" in " ".join(cmd) for cmd in launched), "a session resumed 3 times in 30 min is not resumed again")

print("dismissing interrupted sessions")
from claudelock.system import OpError as _Op  # noqa: E402
S = lambda i, **k: sessions.Session(pid=1, id=i, cwd=str(work), name=i, status="busy", **k)  # noqa: E731
sessions._save(sessions.INTERRUPTED, [])
sessions.remember([S("dead-1"), S("dead-2")], "route down", auto=True)
note = sessions.SESSIONS_DIR / "999999.json"
note.parent.mkdir(parents=True, exist_ok=True)
real_info, real_path, real_alive = sessions.transcript_info, sessions.transcript_path, system.pid_alive
sessions.transcript_info = lambda p: {"mid_task": True, "title": "crashed"}
sessions.transcript_path = lambda *a: Path("x")
system.pid_alive = lambda pid, *a: pid != 999999 and real_alive(pid, *a)
died = lambda sid, at: note.write_text(json.dumps({"sessionId": sid, "status": "busy", "cwd": str(work), "updatedAt": at * 1000}))  # noqa: E731
orphan = lambda: [o.id for o in sessions.orphans() if o.id in ("dead-1", "crash-1")]  # noqa: E731
died("dead-1", time.time() - 5)
c.dismiss_session("dead-1")
ok([d["id"] for d in sessions.interrupted()] == ["dead-2"] and not orphan(), "one goes, and does not come back as a crashed one")
for bad in ("dead-1", "", "nope"):
    try:
        c.dismiss_session(bad)
        ok(False, f"refused: {bad!r}")
    except _Op:
        ok(True, f"refused: {bad!r}")
died("crash-1", time.time() - 5)
ok(orphan() == ["crash-1"], "a crashed one is listed")
ok(c.dismiss_all() == "Dismissed 2 interrupted sessions" and not sessions.interrupted() and not orphan(), "all go, crashed ones too")
ok(c.dismiss_all() == "Nothing is interrupted", "nothing left to dismiss")
died("crash-1", time.time() + 5)
ok(orphan() == ["crash-1"], "interrupted again later: listed again")
note.unlink()
sessions.transcript_info, sessions.transcript_path, system.pid_alive = real_info, real_path, real_alive

print("telegram: your own bot")
from claudelock import telegram  # noqa: E402
telegram.DEFAULT_ENV = TMP / "config" / "claude-lock" / "telegram.env"
sent, api_calls = [], []
updates = [
    {"update_id": 5, "message": {"chat": {"id": 111, "first_name": "Me"}, "text": "/cl sessions"}},
    {"update_id": 6, "message": {"chat": {"id": 999, "first_name": "Stranger"}, "text": "/cl kill"}},
    {"update_id": 7, "message": {"chat": {"id": 111}, "text": "hello bot"}},
]


def fake_api(token, method, params=None, timeout=15, proxy=""):
    api_calls.append((method, params))
    if token != "123456:AAgoodtokenvalue":
        raise telegram.TgError(telegram._why(401, "Unauthorized"), 401)
    if method == "getMe":
        return {"username": "my_lock_bot"}
    if method == "getUpdates":
        if params.get("offset") is None:
            return updates                 # detect: a peek, no offset
        if params["offset"] > 7:
            raise KeyboardInterrupt        # end the listener loop in the test
        return updates
    if method == "sendMessage":
        sent.append((params["chat_id"], params["text"]))
    return True


telegram.api = fake_api
try:
    c.telegram_setup("123:bad", ["111"], True)
    ok(False, "a wrong token is refused")
except core.OpError as e:
    ok("token is wrong" in str(e), "a wrong token is refused with a clear message")
ok([f["id"] for f in c.telegram_detect("123456:AAgoodtokenvalue")] == ["111", "999"], "detect lists the chats that wrote to the bot")
ok(all(m != "getUpdates" or (p or {}).get("offset") is None for m, p in api_calls), "detect only peeks (no offset)")
c.telegram_setup("123456:AAgoodtokenvalue", ["111"], alerts=True, listen=True, forward="echo hi")
tok, chats = telegram.creds(c.cfg)
ok(tok == "123456:AAgoodtokenvalue" and chats == ["111"], "token and chats saved")
ok(oct(telegram.DEFAULT_ENV.stat().st_mode & 0o777) == "0o600", "the token file is private (0600)")
ok("123456:AAgoodtokenvalue" not in config.CONFIG_FILE.read_text(), "the token is not in config.toml")
ok(("svc", ("enable", telegram.SERVICE)) in calls, "listener service enabled")
ok(any(m == "setMyCommands" for m, _ in api_calls), "the /cl command is registered in the bot menu")
st = c.telegram_status()
ok(st["token"].startswith("123456") and "good" not in st["token"] and st["alerts"] and st["listen"], f"status masks the token ({st['token']})")
c.telegram_test()
ok(sent and sent[-1][0] == "111", "test message goes to the chat")

forwarded = []
telegram.subprocess = __import__("types").SimpleNamespace(
    Popen=lambda cmd, **k: forwarded.append((cmd, k["env"]["TG_TEXT"], k["env"]["TG_ALLOWED"])), DEVNULL=-3)
answered = []
sent.clear()
try:
    telegram.listen(c.cfg, lambda words: (answered.append(words), "ANSWER")[1])
except KeyboardInterrupt:
    pass
ok(answered == [["sessions"]], "/cl sessions from your chat is answered")
ok(sent == [("111", "ANSWER")], "the answer goes back only to your chat; the stranger gets nothing")
ok(("echo hi", "hello bot", "1") in forwarded and ("echo hi", "/cl kill", "0") in forwarded,
   "other messages (and strangers) go to your own command, flagged")
ok(telegram.OFFSET.read_text() == "7", "offset remembered")

telegram.api = lambda *a, **k: (_ for _ in ()).throw(telegram.TgError(telegram._why(409, "Conflict"), 409))
try:
    telegram.send(c.cfg, "x")
except core.OpError as e:
    ok("Another program" in str(e), "a 409 conflict explains that another program reads the bot")
txt = c.answer(["help"])
ok("/cl sessions" in txt and "/cl tokens" in txt and "/cl learn" in txt, "help text lists the commands")
c.telegram_forget()
ok(not telegram.DEFAULT_ENV.exists() and not c.cfg.telegram, "remove: token deleted, alerts off")

print("phone API: pairing, pinned TLS, tokens, actions")
from claudelock import api  # noqa: E402
import hashlib as _hl, http.client as _hc, socket as _so, ssl as _ssl, threading as _th, urllib.parse as _up  # noqa: E401,E402
core.PHONE_SERVICE_FILE = TMP / "claude-lock-api.service"
ok(str(api.API_DIR).startswith(str(TMP)), "API files live in the test folder")
api.addresses = lambda: ["127.0.0.1"]
with _so.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    c.cfg.api_port = _s.getsockname()[1]
pd = c.phone_pair("Test phone")
q = {k: v[0] for k, v in _up.parse_qs(_up.urlparse(pd["uri"]).query).items()}
ok(pd["uri"].startswith("claudelock://pair?") and q["h"] == "127.0.0.1" and len(q["f"]) == 64, "QR link has host, port, fingerprint")
ok(q["t"] not in api.DEVICES.read_text(), "only a hash of the token is stored")
ok(oct(api.DEVICES.stat().st_mode & 0o777) == "0o600" and oct(api.KEY.stat().st_mode & 0o777) == "0o600",
   "devices file and TLS key are private")
ok(len(api.qr_png(pd["uri"])) > 500 and "█" in api.qr_text(pd["uri"]), "QR renders as PNG and as text")
srv = api.Server(("127.0.0.1", c.cfg.api_port), api.make_handler(c, api._Fails()))
srv.secure(api.CERT, api.KEY)
_th.Thread(target=srv.serve_forever, daemon=True).start()


def call(method, path, token=None, body=None):
    ctx = _ssl.SSLContext(_ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = _ssl.CERT_NONE          # like the phone: trust only the pinned fingerprint
    conn = _hc.HTTPSConnection("127.0.0.1", c.cfg.api_port, context=ctx, timeout=20)
    conn.connect()
    fp = _hl.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()
    h = {"Authorization": f"Bearer {token}"} if token else {}
    data = json.dumps(body).encode() if body is not None else None
    if data:
        h["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=h)
    r = conn.getresponse()
    return fp, r.status, json.loads(r.read() or b"null")


half = _so.create_connection(("127.0.0.1", c.cfg.api_port))     # a phone that vanished in the middle of the handshake
fp, code, d = call("GET", "/v1/ping")
half.close()
ok(code == 200 and fp == q["f"], "ping works and the certificate matches the pinned fingerprint")
_, code, _ = call("GET", "/v1/status", "wrong-token")
ok(code == 401, "a wrong token is refused")
system.proxy_check = lambda *a, **k: system.ProxyCheck(True, 120.0, 404)
real_tail, core.Controller.tailscale_status = core.Controller.tailscale_status, lambda self: {
    **core.tailnet.read(True, {"BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/secret",
                               "Self": {"DNSName": "desk.tail1.ts.net."}}, {}, {}, True, True, True), "busy": ""}
_, code, ts = call("GET", "/v1/tailscale", q["t"])
core.Controller.tailscale_status = real_tail
ok(code == 200 and ts["name"] == "desk" and "exit" in ts and "offered" in ts, "the phone learns what Tailscale calls this computer")
ok("secret" not in json.dumps(ts), "but never the link to sign in with")
_, code, st = call("GET", "/v1/status", q["t"])
ok(code == 200 and "health" in st and "sessions" in st and "telegram" in st, f"status for the phone: {st['health']['title']}")
ok(st["telegram"] is None or "token" not in st["telegram"], "the bot token never goes to the phone")
_, code, rules = call("GET", "/v1/rules", q["t"])
ok(code == 200 and "claude.ai" in rules["domains_suffix"], "shared rules served")
_, code, hist = call("GET", "/v1/history", q["t"])
ok(code == 200 and len(hist["hourly"]) == 24, "history served")
fake_pids[:] = [7777, 8888]
calls[:] = [x for x in calls if x[0] != "signal"]
core.time = __import__("time")
core.EVENTS.unlink(missing_ok=True)                 # some above are from a clock that ran ahead
_, code, w0 = call("GET", "/v1/wait", q["t"])
ok(code == 200 and w0["now"] > 0 and w0["alerts"] == [], "a phone starts watching from now on")
_, code, w1 = call("GET", f"/v1/wait?since={w0['now']}&s=1", q["t"])
ok(w1 == {"now": w0["now"], "alerts": []}, "nothing happened: it hears so after the time it asked for")
_th.Timer(0.5, lambda: core.alert(c.cfg, "down", "Claude route down", "why")).start()
began = __import__("time").monotonic()
_, code, w1 = call("GET", f"/v1/wait?since={w0['now']}&s=15", q["t"])
ok([(a["kind"], a["title"], a["body"], a["urgent"]) for a in w1["alerts"]] == [("down", "Claude route down", "why", True)]
   and __import__("time").monotonic() - began < 5 and w1["now"] > w0["now"], "an alert is told at once")
core.event("unlock", "Lock off")
_, code, w2 = call("GET", f"/v1/wait?since={w1['now']}&s=15", q["t"])
ok(w2["alerts"] == [] and w2["now"] > w1["now"], "another change wakes the phone too, without an alert")
_, code, _ = call("GET", "/v1/wait", "wrong-token")
ok(code == 401, "only for paired phones")
_, code, u = call("GET", "/v1/usage?days=3", q["t"])
ok(code == 200 and len(u["days"]) == len(u["daily"]) == 3 and all("path" not in x for x in u["projects"]), "token use, without the folders' full paths")
_, code, r = call("POST", "/v1/actions/kill", q["t"], {})
ok(code == 400 and not any(x[0] == "signal" for x in calls), "an empty kill is refused, nothing is killed")
_, code, r = call("POST", "/v1/actions/lock", q["t"], {})
ok(code == 400, "an empty lock request does not turn the lock off")


def call_chunked(path, token, body):
    """Like Dart's HttpClient: the body in chunks, no Content-Length."""
    ctx = _ssl.SSLContext(_ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = _ssl.CERT_NONE
    conn = _hc.HTTPSConnection("127.0.0.1", c.cfg.api_port, context=ctx, timeout=20)
    data = json.dumps(body).encode()
    conn.request("POST", path, body=iter([data[:5], data[5:]]), encode_chunked=True,
                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    r = conn.getresponse()
    return r.status, json.loads(r.read() or b"null")


real_kill = sessions.kill
killed = []
sessions.kill = lambda pids=None: killed.append(pids) or len(pids or [])
code, r = call_chunked("/v1/actions/kill", q["t"], {"pid": 7777})
sessions.kill = real_kill
ok(code == 200 and killed == [[7777]], f"a chunked body arrives: only PID 7777 killed ({r['message']})")
code, r = call_chunked("/v1/actions/freeze", q["t"], {"pid": 8888})
sigs = [x for x in calls if x[0] == "signal"]
ok(code == 200 and ("signal", 8888, signal.SIGSTOP) in sigs and ("signal", 7777, signal.SIGSTOP) not in sigs,
   "freezing one session leaves the others alone")
_, code, r = call("POST", "/v1/actions/freeze", q["t"], {"all": True})
ok(code == 200 and r["ok"] and ("signal", 7777, signal.SIGSTOP) in calls, f"freeze all only when asked: {r['message']}")
_, code, r = call("POST", "/v1/actions/nope", q["t"], {})
ok(code == 404, "unknown action refused")
_, code, r = call("POST", "/v1/actions/resume", q["t"], {"id": "doesnotexist"})
ok(code == 409 and not r["ok"], "a failing action returns its message")

print("phone API: the rest of what the desktop app can do")
ok(st["platform"] == "linux" and st["version"] and st["device"] == pd["device"]["id"] and st["settings"]["on_drop"] in ("freeze", "kill"),
   "status says which system, which version, and the settings")
_, code, r = call("POST", "/v1/actions/option", q["t"], {"on_drop": "kill", "freeze_max": 300})
ok(code == 200 and c.cfg.on_drop == "kill" and config.load().freeze_max == 300, "settings are saved")
for bad in ({}, {"on_drop": "explode"}, {"freeze_max": 1}, {"auto_resume": "yes"}, {"kill_switch": False}, {"claude_settings": "/x"}):
    _, code, r = call("POST", "/v1/actions/option", q["t"], bad)
    ok(code == 400, f"refused: {bad}")
other = config.load()                             # the desktop app, another process, changes something
other.on_drop, other.failover_after = "freeze", 77
config.save(other)
_, code, r = call("POST", "/v1/actions/option", q["t"], {"auto_resume": False})
now = config.load()
ok(code == 200 and (now.on_drop, now.failover_after, now.auto_resume) == ("freeze", 77, False),
   "a change from the phone keeps what the desktop app changed meanwhile")
_, code, r = call("POST", "/v1/actions/tokens", q["t"], {"mode": "saver"})
_, _, st = call("GET", "/v1/status", q["t"])
ok(code == 200 and st["tokens"]["mode"] == "saver", "token saver mode from the phone")
from claudelock import learn  # noqa: E402
learn.LIVE.write_text(json.dumps({"updatedAt": 1, "rules": [{"id": "a", "text": "Rule A"}, {"id": "b", "text": "Rule B"}]}))
_, code, r = call("POST", "/v1/actions/learn", q["t"], {"forget": "b"})
ok(code == 200 and [x["id"] for x in learn.status(settings)["rules"]] == ["a"], "a learned rule is forgotten by its id")
_, code, r = call("POST", "/v1/actions/learn", q["t"], {"forget": "b"})
ok(code == 409, "one that is gone already takes no other rule with it")
real_tg = telegram.api
telegram.api = fake_api
_, code, r = call("POST", "/v1/actions/telegram", q["t"], {"token": "123456:AAgoodtokenvalue", "chats": ["42"], "alerts": True, "forward": "rm -rf /", "proxy": "http://x"})
ok(code == 200 and c.cfg.telegram and c.cfg.telegram_forward != "rm -rf /" and c.cfg.telegram_proxy != "http://x",
   "Telegram is set up from the phone, but never a command or a proxy")
_, _, st = call("GET", "/v1/status", q["t"])
ok(st["telegram"]["has_token"] and st["telegram"]["chats"] == ["42"] and "123456:AAgoodtokenvalue" not in json.dumps(st), "its token never comes back")
_, code, r = call("POST", "/v1/actions/telegram-forget", q["t"], {})
ok(code == 200 and not c.cfg.telegram, "and removed again")
telegram.api = real_tg
_, code, devs = call("GET", "/v1/devices", q["t"])
ok(code == 200 and [d["name"] for d in devs] == ["Test phone"] and "hash" not in devs[0], "paired phones are listed without secrets")
ok(any(e["kind"] == "phone" and "Test phone: freeze" in e["msg"] for e in core.events(80)), "phone actions are in the activity log")
import subprocess as _sp  # noqa: E402
saved_run, saved_sp = system.run, system.subprocess
system.run = lambda cmd, *a, **k: _sp.CompletedProcess(cmd, 1, "", "sudo: a password is required")
system.subprocess = __import__("types").SimpleNamespace(
    run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not prompt")), CompletedProcess=_sp.CompletedProcess)
os.environ["CLAUDE_LOCK_NOPROMPT"] = "1"
r = ORIG_SUDO(["true"])
os.environ.pop("CLAUDE_LOCK_NOPROMPT")
system.run, system.subprocess = saved_run, saved_sp
ok(r.returncode == 1 and "sudo password on the computer" in r.stderr, "sudo never prompts for the API, it explains instead")
_, code, _ = call("POST", "/v1/actions/unpair", q["t"], {"id": pd["device"]["id"]})
ok(code == 200, "the phone can remove its own pairing")
_, code, _ = call("GET", "/v1/status", q["t"])
ok(code == 401, "after unpairing the token stops working")
srv.shutdown()

print(f"\nall good ({sum(1 for r in calls if r == ('throne', 'stop'))} mocked Throne restarts)")
shutil.rmtree(TMP)
