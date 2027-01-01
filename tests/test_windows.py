"""The Windows side, tested on Windows without touching the computer: a made-up Throne database, a hosts
file in a temp folder, and every administrator job, scheduled task and Throne restart recorded instead of
done. Freezing, ending, console reading, cancel and the services run for real, on dummy programs that
this file starts itself. Run: python tests/test_windows.py [part]"""
import dataclasses
import io
import itertools
import json
import os
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

if os.name != "nt":
    sys.exit("this test is for Windows; on Linux run tests/test_actions.py")

TMP = Path(tempfile.mkdtemp(prefix="claude-lock-test-")).resolve()
os.environ.update(XDG_STATE_HOME=str(TMP / "state"), XDG_CONFIG_HOME=str(TMP / "config"),
                  XDG_CACHE_HOME=str(TMP / "cache"), CLAUDE_CONFIG_DIR=str(TMP / "claude"))
for k in ("CLAUDE_LOCK_NOPROMPT", "SSH_CONNECTION"):
    os.environ.pop(k, None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for s in (sys.stdout, sys.stderr):
    s.reconfigure(encoding="utf-8")

import psutil  # noqa: E402

from claudelock import api, config, core, files, sessions, system, throne  # noqa: E402
from claudelock import winadmin, winapi, wincon, winproc, winsvc, winsys, winthrone  # noqa: E402

PY = system.python()
started: list[subprocess.Popen] = []


T0 = time.monotonic()


def ok(cond, what):
    print(f"{'  ✓' if cond else '  ✗'} {what}  [{time.monotonic() - T0:.1f}s]", flush=True)
    if not cond:
        raise SystemExit(1)


def dummy(code: str, **kw) -> subprocess.Popen:
    p = subprocess.Popen([PY, "-I", "-c", code], **{"creationflags": 0x08000000, **kw})
    started.append(p)
    return p


def wait(cond, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.05)
    return cond()


# ---------- the fake computer ----------
ORIGINAL = b"# hosts by \xd8\xa7\xd9\x84\xdb\x8c\r\n127.0.0.1 localhost\r\n10.0.0.5  intranet # caf\xe9"      # mixed bytes, no last newline
hosts = TMP / "hosts"
hosts.write_bytes(ORIGINAL)
system.HOSTS = winadmin.HOSTS = hosts
calls: list = []
fake_pids: list[int] = []
fw: dict[str, list] = {}
through = {"v": ""}


def fw_rules(name, text=lambda r: r):
    """What Windows would have stored for the rules in fw."""
    to, base = fw.get(name, []), {"Action": ["Block"], "Active": ["TRUE"], "Dir": ["Out"], "Name": [name]}
    v4, v6 = [r for r in to if ":" not in r], [r for r in to if ":" in r]
    if not to:
        return []
    if not through["v"]:
        return [{**base, "RA4": v4, "RA6": v6}]
    return [{**base, "RA4": v4, "LA4": winadmin.all_but(through["v"])}, {**base, "RA6": v6}]


metric = {"v": ("-1", "-1")}
running = {"v": True}
svc_state = {"active": False}
admin_answer = {"ok": True, "msg": ""}


def fake_admin(verb, *args):
    calls.append((verb, *args))
    if not admin_answer["ok"]:
        return False, admin_answer["msg"]
    if verb.startswith("hosts_"):
        return winadmin.run_verb(verb, list(args))       # on the temp file
    if verb == "ks_apply":
        fw[winadmin.KS_RULE] = list(args[0])
        through["v"] = args[1]
    if verb == "ks_remove":
        fw.pop(winadmin.KS_RULE, None)
    if verb == "phone_open":
        fw[winadmin.PHONE_RULE] = [str(args[0])]
    if verb == "phone_close":
        fw.pop(winadmin.PHONE_RULE, None)
    if verb == "metric":
        metric["v"] = tuple(new or old for new, old in zip(args[1:], metric["v"]))
    return True, ""


def fake_svc(*args):
    calls.append(("svc", args))
    if "enable" in args or "restart" in args:
        svc_state["active"] = True
    if "disable" in args:
        svc_state["active"] = False
    return subprocess.CompletedProcess(args, 0, "", "")


REAL = SimpleNamespace(call=system.admin.call, svc=system.svc, active=system.svc_active, sig=system.proc_signal,
                       pids=system.claude_pids, state=sessions._proc_state, check=system.proxy_check, run=system.run)
system.admin.call = fake_admin
winadmin.rule_text = lambda name: " ".join(fw.get(name, []))
winadmin.rules = fw_rules
system.port_listening = lambda port: running["v"]
system.killswitch_active = lambda ranges: (winadmin.KS_RULE in fw) or None
system.claude_pids = lambda: list(fake_pids)
system.proc_signal = lambda pid, what: calls.append(("signal", pid, what))
system.notify = lambda *a, **k: None
system.svc, system.svc_active, system.svc_enabled = fake_svc, lambda n: svc_state["active"], lambda n: svc_state["active"]
system.proxy_check = lambda *a, **k: system.ProxyCheck(True, 100.0, 404)
system.exit_check = lambda *a: system.Exit(True, "1.2.3.4", "DE", "FRA")
WIFI, LAN = system.Link("Wi-Fi", "wifi", True, "192.168.1.20", "Home", 80), system.Link("Ethernet", "ethernet", True, "10.0.0.2", "Ethernet")
system.links = lambda: [WIFI, LAN]
system.iface_up = lambda i: True
default = {"v": "Ethernet"}
system.default_iface = lambda: default["v"]
winsys._card = lambda i: SimpleNamespace(index={"Wi-Fi": 5, "Ethernet": 25}[i], alias=i, type=6, up=True, guid="")
system.nm_metrics = lambda c: metric["v"]
system.resolve = lambda host, proxy=None: {"203.0.113.9"}
system.sockets_to = lambda ips: {"Wi-Fi": 2}
system.direct_sockets = lambda r: 0
throne.Throne.running = staticmethod(lambda: running["v"])
throne.Throne.can_restart = lambda self: calls.append(("throne", "ask"))
throne.Throne.stop = lambda self: (calls.append(("throne", "stop")), running.update(v=False))
throne.Throne.start = lambda self: (calls.append(("throne", "start")), running.update(v=True))
winproc.throne = lambda name="": []                   # never look at, or stop, a real Throne

db = TMP / "Thr öne/config/throne.db"
db.parent.mkdir(parents=True)


@contextmanager
def opened():
    con = sqlite3.connect(db)                          # closed at the end, or the folder cannot be removed
    try:
        with con:
            yield con
    finally:
        con.close()


with opened() as x:
    x.executescript("""
    create table settings (key text primary key, value text not null);
    create table groups (id integer primary key, name text not null default '', route_id integer not null default -1);
    create table profiles (id integer primary key, type text, name text, gid integer, outbound_json text);
    create table route_profiles (id integer primary key, name text, is_raw integer not null default 0);
    create table route_rules (route_profile_id integer not null, rule_order integer not null, name text not null default '',
      type integer not null default 0, ip_version text, network text, protocol text, domain_suffix_json text,
      ip_cidr_json text, source_ip_is_private integer not null default 0, ip_is_private integer not null default 0,
      invert integer not null default 0, outbound_id integer not null default -2, action text not null default 'route',
      disabled integer not null default 0, created_at integer not null default (strftime('%s','now')),
      primary key (route_profile_id, rule_order));
    insert into settings values ('current_route_id','3'),('remember_id','7'),('inbound_socks_port','2085');
    insert into groups values (1,'Main',-1),(2,'Own route',4);
    insert into route_profiles values (1,'Default',0),(3,'Bypass Iran',0),(4,'Group route',0),(5,'Raw',1);
    insert into route_rules (route_profile_id,rule_order,name,network,action,outbound_id,disabled) values
      (3,0,'sniff','','sniff',-2,0),(3,1,'old','tcp','route',-1,1),(3,2,'direct','','route',-2,0),(3,3,'last','','route',-1,0);
    """)
    x.executemany("insert into profiles values (?,?,?,?,?)", [
        (7, "xrayvless", "Germany ۱", 1, json.dumps({"settings": {"vnext": [{"address": "de.example.net", "port": 443}]},
                                                     "streamSettings": {"network": "tcp"}})),
        (8, "hysteria", "Finland", 1, json.dumps({"server": "203.0.113.9", "server_port": 8443})),
        (9, "vless", "Sweden", 2, json.dumps({"server": "203.0.113.10", "server_port": 443}))])
settings = TMP / "claude/settings.json"
settings.parent.mkdir()
settings.write_text(json.dumps({"model": "x", "env": {"FOO": "سلام"}}, ensure_ascii=False), encoding="utf-8-sig")

cfg = config.Config(throne_dir=str(TMP), throne_db=str(db), claude_settings=str(settings), profile_id=0)
config.save(cfg)
ok(config.load() == cfg, "config.toml round trip keeps Windows paths")
c = core.Controller(cfg)
log = lambda m: None  # noqa: E731


def q(sql, *a):
    with opened() as con:
        return con.execute(sql, a).fetchall()


def rule():
    return q("select route_profile_id, rule_order, outbound_id, disabled, network, domain_suffix_json from route_rules "
             "where name=?", cfg.rule_name)


def bound():
    return {p.id: p.bound for p in c.throne.profiles() if p.bound}


def signals():
    return [x for x in calls if x[0] == "signal"]


def refused(fn, *words):
    try:
        fn()
    except core.OpError as e:
        return all(w in str(e) for w in words)
    return False


work = TMP / "work dir"
work.mkdir()


def actions():
    print("lock on and off")
    ok(winthrone.proxy_url(db) == "http://127.0.0.1:2085", "a first config takes Throne's own port")
    with opened() as x:
        x.execute("update settings set value='-1' where key='remember_id'")
    ok(refused(lambda: c.lock_on(log), "Choose a Throne profile"), "no profile chosen, and Throne remembers none: refused")
    ok(hosts.read_bytes() == ORIGINAL and not rule(), "really nothing changed")
    with opened() as x:
        x.execute("update settings set value='7' where key='remember_id'")
    ok(c.snapshot().connect_label == "Connect" and not c.snapshot().auto_connect_due, "Throne's own profile is offered, nothing starts by itself")
    c.lock_on(log)
    ok(c.cfg.profile_id == 7, "one press adopts the profile Throne ran last")
    r = rule()
    ok(len(r) == 1 and r[0][:3] == (3, 2, 7), "the rule sits in the active route profile, before the first direct rule")
    ok(r[0][3] == 0 and not r[0][4], "it is enabled and matches every network, whatever the copied rule was")
    ok("claude.ai" in r[0][5], "it carries the Claude domains")
    ok([x[0] for x in q("select rule_order from route_rules where route_profile_id=3 order by 1")] == [0, 1, 2, 3, 4], "rule orders stay contiguous")
    raw = hosts.read_bytes()
    ok(raw.startswith(ORIGINAL + b"\r\n# BEGIN claude-lock") and b"0.0.0.0 claude.ai\r\n:: claude.ai\r\n" in raw, "hosts block added with Windows line ends")
    ok((core.STATE_DIR / "hosts.before-lock").read_bytes() == ORIGINAL, "a byte-exact backup of the hosts file")
    s = json.loads(settings.read_text(encoding="utf-8"))
    ok(s["env"]["HTTPS_PROXY"] == cfg.proxy and s["env"]["FOO"] == "سلام", "proxy set in Claude's settings, a BOM and Persian text survive")
    ok(winadmin.KS_RULE in fw and svc_state["active"], "firewall kill-switch on, watchdog started")
    ok(calls.index(("throne", "ask")) < calls.index(("throne", "stop")), "permission to restart Throne is asked before it is stopped")
    snap = c.snapshot()
    ok(snap.lock_state == "on" and snap.health[0] == "ok" and snap.route_profile == "Bypass Iran", f"snapshot: {snap.health[1]}")
    n = len([x for x in calls if x[0].startswith(("hosts_", "ks_"))])
    c.lock_on(log)
    ok(len([x for x in calls if x[0].startswith(("hosts_", "ks_"))]) == n, "lock on twice: no second permission needed")

    ok(c.throne.rule_by_address(), "Throne's rule knows Claude's addresses too")
    with opened() as x:
        x.execute("update route_rules set ip_cidr_json='[]' where name=?", (cfg.rule_name,))
    ok(not c.throne.rule_by_address(), "a rule from before 1.10.0: seen")
    with opened() as x:
        x.execute("update route_rules set ip_cidr_json=? where name=?", (json.dumps(cfg.block_ranges), cfg.rule_name))

    print("Throne closed while the lock is on")
    running["v"] = False
    system.proxy_check = lambda *a, **k: system.ProxyCheck(running["v"], 100.0 if running["v"] else None, error="" if running["v"] else "refused")
    snap = c.snapshot()
    ok(snap.health[1] == "Not connected" and snap.connect_label == "Connect" and snap.auto_connect_due, "the window says so, and connects when it opens")
    c.lock_on(log)
    ok(running["v"] and c.snapshot().health[0] == "ok", "connect starts Throne")
    ok(q("select value from settings where key='remember_enable'") == [("true",)], "and Throne connects by itself at its next start")
    system.proxy_check = lambda *a, **k: system.ProxyCheck(True, 100.0, 404)

    print("link lock: Wi-Fi, LAN, and the rest on the other one")
    c.link_on("ethernet", log)
    ok(bound() == {7: "Ethernet"} and c.link_lock() == {"iface": "Ethernet", "kind": "ethernet"}, "LAN only: profile bound to the card")
    ok(("metric", 25, "900", "900") in calls, "LAN's metric raised, so everything else uses Wi-Fi")
    c.link_on("wifi", log)
    ok(bound() == {7: "Wi-Fi"} and metric["v"] == ("-1", "-1"), "Wi-Fi only: binding moved, LAN's metric automatic again")
    j = json.loads(q("select outbound_json from profiles where id=7")[0][0])
    ok(j["streamSettings"]["sockopt"]["interface"] == "Wi-Fi", "Xray gets sockopt.interface")
    c.set_profile(8, log)
    ok(bound() == {8: "Wi-Fi"} and rule()[0][2] == 8, "a new profile takes the rule and the binding along")
    ok("UDP" in system.no_conns_note(c.throne.profile(8)) and not system.no_conns_note(c.throne.profile(9)), "UDP profiles explain an empty traffic line")
    c.link_off(log)
    ok(not bound() and c.wifi_lock() is None, "released")

    print("Throne's route profile changes")
    with opened() as x:
        x.execute("update settings set value='9' where key='remember_id'")
    ok(c.throne.rule_profile_id() is None and c.throne.route_profile_name() == "Group route", "another group with its own route: the rule is missing there, and that shows")
    ok(c.snapshot().lock_state == "partial", "the lock says it is only partly on")
    c.lock_on(log)
    ok({x[0] for x in rule()} == {3, 4}, "lock on again adds it to the route in use, also when that one is empty")
    c.lock_off(log)
    ok(not rule(), "lock off removes it from every route profile")
    ok(hosts.read_bytes() == ORIGINAL, "hosts file restored to the byte")
    ok(not fw and not svc_state["active"], "firewall rule and watchdog gone")
    s = json.loads(settings.read_text(encoding="utf-8"))
    ok(s == {"model": "x", "env": {"FOO": "سلام"}}, "Claude's settings as before")
    with opened() as x:
        x.execute("update settings set value='5' where key='current_route_id'")
        x.execute("update settings set value='7' where key='remember_id'")
    ok(refused(lambda: c.lock_on(log), "raw"), "a raw route profile ignores rules: refused with the reason")
    ok(running["v"] and not core.MAINTENANCE.exists() and not core.OP_STATE.exists(), "Throne is up again after the refusal")
    with opened() as x:
        x.execute("update settings set value='3' where key='current_route_id'")
    c.lock_off(log)

    print("hosts files of every kind come back exactly")
    for name, b in {"empty": b"", "LF": b"a\nb\n", "CRLF": b"a\r\nb\r\n", "no last newline": b"127.0.0.1 x", "blank tail": b"a\r\n\r\n\r\n",
                    "BOM": b"\xef\xbb\xbf# x\r\n"}.items():
        w = winadmin.hosts_with(b, ["claude.ai"])
        ok(w != b and winadmin.hosts_without(w) == b and winadmin.hosts_with(w, ["claude.ai"]) == w, name)
    w = winadmin.hosts_with(b"a\r\n", ["claude.ai"]) + b"later 1\r\n"
    ok(winadmin.hosts_without(w) == b"a\r\nlater 1\r\n", "lines added after ours stay")
    ok(not winadmin.run_verb("hosts_block", [["a b"]])[0], "a bad host name is refused")

    print("administrator jobs: refusals")
    ok(not winadmin.run_verb("format_disk", [])[0], "unknown jobs are refused")
    ok(not winadmin.run_verb("ks_apply", [["1.2.3.4 action=allow"]])[0], "only address ranges get into the firewall rule")
    ok(not winadmin.run_verb("metric", [5, "1 & calc", ""])[0], "only numbers get into the metric")
    admin_answer.update(ok=False, msg="you said No to the Windows administrator prompt")
    ok(refused(lambda: c.lock_on(log), "you said No"), "No in the UAC prompt: the reason reaches the user")
    ok(not svc_state["active"], "and the watchdog was not started")
    admin_answer.update(ok=True)
    c.lock_off(log)

    print("cancel: Throne comes back")
    c.lock_on(log)
    real_stop = throne.Throne.stop


    def cancelled(self):
        real_stop(self)
        raise core.Cancelled("Cancelled")


    core.OPS_DIR.mkdir(parents=True, exist_ok=True)
    throne.Throne.stop = cancelled
    c.run_op("t1", {"name": "link_on", "args": ["wifi"]})
    throne.Throne.stop = real_stop
    ok(c.op_result("t1").get("cancelled") and running["v"], "cancelled while Throne was down: it was started again")

    print("an outage, start to end")
    sessions.SESSIONS_DIR.mkdir(parents=True)
    pdir = sessions.PROJECTS_DIR / "x"
    pdir.mkdir(parents=True)
    (pdir / "abc123.jsonl").write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "درستش کن"}}, ensure_ascii=False) + "\n", encoding="utf-8")
    fake_pids[:] = [4242]
    (sessions.SESSIONS_DIR / "4242.json").write_text(json.dumps({"pid": 4242, "sessionId": "abc123", "cwd": str(work), "status": "busy",
                                                                  "entrypoint": "cli", "name": "job"}), encoding="utf-8")
    sessions.time = SimpleNamespace(time=lambda: clock["t"], sleep=lambda s: None)
    sessions._proc_state = lambda pid: "T" if signals() and signals()[-1][2] == "stop" else "S"
    launched = []
    wincon.launch, real_launch = lambda *a: launched.append(a) or "a new terminal", wincon.launch
    sessions._claude_win, real_bin = lambda: [r"C:\x\claude.exe"], sessions._claude_win
    clock = {"t": 2_000_000_000.0}
    core.time = SimpleNamespace(time=lambda: clock["t"], sleep=lambda s: clock.update(t=clock["t"] + s))
    script = [False] * 7 + [True] * 4
    i = {"n": 0}


    def scripted(*a, **k):
        n = i["n"]
        i["n"] += 1
        if n >= len(script):
            raise KeyboardInterrupt
        if ("signal", 4242, "term") in calls:
            fake_pids.clear()
        return system.ProxyCheck(script[n], 100.0 if script[n] else None, error="" if script[n] else "timed out")


    system.proxy_check = scripted
    c.cfg.fails_to_kill, c.cfg.freeze_max, c.cfg.ok_to_recover, c.cfg.interval = 2, 10, 3, 4
    calls.clear()
    try:
        c.watch()
    except KeyboardInterrupt:
        pass
    ok([x[2] for x in signals()][:3] == ["stop", "cont", "term"], "frozen when the route dropped, ended after freeze_max")
    ok(len(launched) == 1 and launched[0][1][:4] == [r"C:\x\claude.exe", "--resume", "abc123", c.cfg.resume_prompt] and launched[0][2] == str(work),
       "reopened in its folder when the route came back, and told to continue")
    ok({"down", "freeze", "kill", "up", "resume"} <= {e["kind"] for e in core.events(30)}, "every step is in the activity log")
    fake_pids[:] = [5151]
    script[:] = [False, False, False, True, True, True]
    i["n"] = 0
    calls.clear()
    launched.clear()
    c.cfg.freeze_max = 600
    try:
        c.watch()
    except KeyboardInterrupt:
        pass
    ok({x[2] for x in signals()} == {"stop", "cont"} and not launched, "a short drop: frozen, then the same process carries on")
    core.time, sessions.time = time, time
    system.proxy_check = lambda *a, **k: system.ProxyCheck(True, 100.0, 404)
    wincon.launch, sessions._claude_win = real_launch, real_bin
    c.lock_off(log)
    sessions._proc_state = REAL.state


def processes():
    print("freeze, thaw and end, for real, on our own dummy programs")
    TREE = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(60)']); time.sleep(60)"
    a, b = dummy(TREE), dummy("import time; print(1, flush=True); time.sleep(60)", stdout=subprocess.PIPE)
    b.stdout.readline()                                 # up and running: one still starting makes threads we would miss
    kids = wait(lambda: len(k := psutil.Process(a.pid).children(recursive=True)) >= 2 and k)
    winproc.suspend(b.pid)
    winproc.suspend(b.pid)
    ok(system.proc_state(b.pid) == "T", "suspended")
    winproc.resume(b.pid)
    ok(system.proc_state(b.pid) == "S", "resumed with one call although two programs had frozen it")
    seen = []
    for _ in range(30):
        winproc.suspend(b.pid)
        seen.append(system.proc_state(b.pid))
        winproc.resume(b.pid)
        seen.append(system.proc_state(b.pid))
    ok(seen == ["T", "S"] * 30, f"and again, 30 times: {seen.count('T')} frozen, {seen.count('S')} running")
    system.claude_pids = lambda: [x.pid for x in (a, b) if x.poll() is None]
    system.proc_signal = REAL.sig
    ok(set(sessions.freeze([a.pid])) == {a.pid} and [s.frozen for s in sessions.live()].count(True) == 1, "freezing one leaves the other alone")
    ok(sessions.kill([a.pid]) == 1 and wait(lambda: a.poll() is not None) , "a frozen session can be ended")
    ok(wait(lambda: not any(k.is_running() for k in kids)), "with everything it had started")
    ok(b.poll() is None, "the other one still runs")
    sessions.kill([b.pid])
    ok(wait(lambda: b.poll() is not None) and not sessions.FROZEN.exists(), "ended too, frozen list cleared")
    system.claude_pids = lambda: []

    print("Throne is asked to quit, and started again as it was")
    app = TMP / "throne.py"
    app.write_text(f"""
import sys
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication(sys.argv)
w = QWidget()
w.setWindowTitle('claude-lock test')
if '-tray' not in sys.argv:
    w.showMinimized()
w.winId()
app.commitDataRequest.connect(lambda m: open({str(TMP / 'saved')!r}, 'w').close())
app.aboutToQuit.connect(lambda: open({str(TMP / 'quit')!r}, 'w').close())
print('up', flush=True)
app.exec()
""", encoding="utf-8")
    fake = dummy(f"import runpy, sys; sys.argv = ['x']; runpy.run_path({str(app)!r}, run_name='__main__')", stdout=subprocess.PIPE)
    fake.stdout.readline()
    real_throne = winproc.throne
    family = [psutil.Process(fake.pid), *psutil.Process(fake.pid).children(recursive=True)]
    winproc.throne = lambda name="throne.exe": [x for x in family if x.is_running()] if name == "throne.exe" else []
    t0 = time.monotonic()
    winproc.throne_stop()
    ok((TMP / "quit").exists() and time.monotonic() - t0 < 5, "it quit by itself and could save its state, nothing was forced")
    winproc.throne = real_throne
    fake = SimpleNamespace(cmdline=lambda: ["Throne.exe", "-wait_pid=44", "-tray", "-appdata", "data"], cwd=lambda: str(db.parent))
    ok(winproc.throne_args(fake) == ["-appdata", str(db.parent.parent)], "its options are kept, a relative data folder made absolute")
    A, AT = ["160.79.104.0/23", "2607:6BC0::/48"], {"Action": ["Block"], "Active": ["TRUE"], "Dir": ["Out"]}
    real_rules, stored = winadmin.rules, {"v": []}
    winadmin.rules = lambda name: stored["v"]
    for how, r in (("a mask", {"RA4": ["160.79.104.0/255.255.254.0"]}), ("a range", {"RA4": ["160.79.104.0-160.79.105.255"]})):
        stored["v"] = [{**AT, **r, "RA6": ["2607:6bc0::/48"]}]
        ok(winsys.killswitch_current(A) and not winsys.killswitch_current(["8.8.8.0/24"]), f"the firewall rule is read: {how}")
    for what, r in (("switched off", {"Active": ["FALSE"]}), ("for one program", {"App": ["x.exe"]}), ("for one kind of network", {"IFType": ["Lan"]}),
                    ("from some addresses only", {"LA4": ["10.0.0.0/8"]}), ("allows", {"Action": ["Allow"]})):
        stored["v"] = [{**AT, "RA4": [A[0]], "RA6": [A[1]], **r}]
        ok(not winsys.killswitch_current(A), f"a rule that is {what} does not count")
    real_load = config.load
    config.load = lambda: SimpleNamespace(phone_through="172.19.0.1")
    v4, v6 = {**AT, "RA4": [A[0]], "LA4": ["0.0.0.0-172.19.0.0", "172.19.0.2-255.255.255.255"]}, {**AT, "RA6": [A[1]]}
    stored["v"] = [v4, v6]
    ok(winsys.killswitch_current(A), "all but the tunnel's address: complete")
    stored["v"] = [v4]
    ok(not winsys.killswitch_current(A), "IPv6 forgotten: not complete")
    stored["v"] = [{**AT, "RA4": [A[0]], "RA6": [A[1]]}]
    ok(not winsys.killswitch_current(A), "a rule that does not know the tunnel yet: not the current one")
    for junk in ("", "x", "1.2.3", None):
        config.load = lambda: SimpleNamespace(phone_through=junk)
        ok(winsys._through() == "" and winsys.killswitch_current(A), f"junk in the settings opens nothing: {junk!r}")
    config.load, winadmin.rules = real_load, real_rules
    ok(winadmin.all_but("172.19.0.1") == ["0.0.0.0-172.19.0.0", "172.19.0.2-255.255.255.255"], "every address but one")
    card = next(a.address for addrs in psutil.net_if_addrs().values() for a in addrs if a.family == 2 and not a.address.startswith("127."))
    ok(winadmin.may_pass("172.19.0.1") and not any(map(winadmin.may_pass, (card, "127.0.0.1", "8.8.8.8", "0.0.0.0/0", "x"))),
       "only a tunnel's address can be let through, never a network card's")

    print("which programs are Claude Code")
    H = str(Path.home())
    for path, yes in ((H + r"\.local\bin\claude.exe", 1), (H + r"\.local\bin\claude.exe.old.1766", 1), (H + r"\.local\share\claude\versions\2.1.9", 1),
                      (H + r"\.vscode\extensions\anthropic.claude-code-2.1.0-win32-x64\resources\native-binary\claude.exe", 1),
                      (H + r"\AppData\Roaming\Claude\claude-code\2.1.353\f56\claude.exe", 1), (H + r"\AppData\Roaming\Claude\claude-code\2.1.3\claude.exe", 1),
                      (H + r"\AppData\Local\Microsoft\WinGet\Packages\Anthropic.ClaudeCode_x\claude.exe", 1),
                      (H + r"\AppData\Roaming\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe", 1),
                      (r"C:\Program Files\WindowsApps\Claude_1.2_x64__pz\app\claude.exe", 0), (H + r"\AppData\Local\AnthropicClaude\app-1.0\claude.exe", 0),
                      (r"C:\games\claude.exe", 0)):
        ok(winproc.is_claude(path) is bool(yes), f"{'yes' if yes else 'no '} {path.replace(H, '~')}")
    me = psutil.Process()
    ok(winproc.same_process(me.pid, str(winproc.filetime(me.create_time()))) and not winproc.same_process(me.pid, "134423221759556765"), "a reused PID is not mistaken for the old session")

    print("cancel reaches a running action")
    p = dummy("import os,sys\nfrom claudelock import system,core\nsystem.arm_cancel(core._on_term)\nprint(os.getpid(),flush=True)\n"
              "try:\n    system.run([sys.executable,'-c','import time;time.sleep(30)'],30)\nexcept core.Cancelled: print('cancelled',flush=True)", stdout=subprocess.PIPE)
    real_pid = int(p.stdout.readline())              # not p.pid: a venv's python.exe starts the real one
    t0 = time.monotonic()
    ok(wait(lambda: system.interrupt(real_pid), 3), "the action has a cancel switch")
    ok(p.stdout.readline().strip() == b"cancelled" and time.monotonic() - t0 < 3, "it stops at once, even inside a running command")
    ok(not system.interrupt(999_999), "no such action: nothing happens")

    print("one action at a time")
    fd = os.open(core.OP_LOCK, os.O_RDWR | os.O_CREAT)
    p = dummy(f"import os,time\nfrom claudelock import system\nfd=os.open({str(core.OP_LOCK)!r},os.O_RDWR)\nsystem.lock_fd(fd)\nprint(1,flush=True)\ntime.sleep(30)", stdout=subprocess.PIPE)
    p.stdout.readline()
    try:
        system.lock_fd(fd)
        ok(False, "locked")
    except BlockingIOError:
        ok(True, "a second action waits while another holds the lock")
    for k in psutil.Process(p.pid).children() + [p]:
        k.kill()


    def free_again():
        try:
            system.lock_fd(fd)
            return True
        except BlockingIOError:
            return False


    ok(wait(free_again, 5), "a dead action's lock is dropped by Windows")
    os.close(fd)

    print("files several programs share")
    f = TMP / "shared.json"
    files.write_text(f, "{}")
    stop, errors = {"v": False}, []


    def reader():
        while not stop["v"]:
            try:
                json.loads(files.read_text(f))
            except Exception as e:  # noqa: BLE001
                errors.append(e)


    ts = [threading.Thread(target=reader) for _ in range(4)]
    [t.start() for t in ts]
    for k in range(300):
        tmp = f.with_suffix(".tmp")
        files.write_text(tmp, json.dumps({"n": k}))
        files.replace(tmp, f)
    stop["v"] = True
    [t.join() for t in ts]
    ok(not errors and json.loads(files.read_text(f)) == {"n": 299}, "300 replacements under 4 readers, no error")

    print("a resumed session in its own window: read its prompt, answer it")
    for key, yes in (("approve", True), ("deny", False)):
        out = TMP / f"{key}.txt"
        prog = TMP / f"{key}.py"
        prog.write_text("import msvcrt,sys\nprint('Bash command\\n  rm -rf build\\n\\nDo you want to proceed?\\n > 1. Yes\\n   2. No, tell Claude (esc)',flush=True)\n"
                        f"k=msvcrt.getwch()\nopen({str(out)!r},'w').write(repr(k))\n", encoding="utf-8")
        name = f"claude-demo-{key}"
        wincon.launch(name, [PY, "-I", str(prog)], str(work), f"claude-lock test {key}", "auto")
        pr = wait(lambda: [x for x in sessions.prompts() if x["id"] == name], 20)
        ok(pr and "rm -rf build" in pr[0]["question"] and pr[0]["options"][0] == "1. Yes", f"prompt found: {pr[0]['question'].splitlines()[-1] if pr else '-'}")
        host = wincon._alive()[name]["host"]
        msg = c.answer_prompt(name, yes)
        ok(wait(out.exists, 5) and wait(out.read_text, 2) == repr("\r" if yes else "\x1b"), f"{msg}: the right key arrived")
        ok(wait(lambda: not sessions.prompts(), 5), "the prompt is gone from the list")
        for k in [*psutil.Process(host).children(recursive=True), psutil.Process(host)]:
            try:
                k.kill()
            except psutil.Error:
                pass
    ok(refused(lambda: sessions.answer("claude-demo-approve", True), "no longer waiting"), "a finished prompt cannot be answered twice")

    print("the administrator helper's pipe (without rights: Windows is not asked)")
    asked = []
    winapi.run_as_admin = lambda exe, params, hwnd=0: asked.append(params) or (started.append(subprocess.Popen([exe, *params.split()])) or 0)
    adm = winadmin.Admin()
    if winapi.elevated():
        ok(adm.call("ping") == (True, "ok"), "already an administrator: done right here")
    else:
        ok(tuple(adm.call("ping")) == (True, "ok"), "the helper connects back and answers")
        ok(tuple(adm.call("nope"))[0] is False and len(asked) == 1, "one prompt for the whole action")
        helper = started[-1]
        adm.close()
        ok(wait(lambda: helper.poll() is not None, 5), "the helper ends with the action")
        r = subprocess.run([PY, "-I", "-m", "claudelock.winadmin", r"\\.\pipe\claude-lock-none", "1", "00" * 32], capture_output=True)
        ok(r.returncode != 0, "the helper does nothing without its action")
        winapi.run_as_admin = lambda *a, **k: 1223
        ok("said No" in winadmin.Admin().call("ping")[1], "No in the prompt gives a clear message")
        os.environ["CLAUDE_LOCK_NOPROMPT"] = "1"
        ok("on the computer" in winadmin.Admin().call("ping")[1], "the phone never makes a prompt pop up, it explains instead")
        os.environ.pop("CLAUDE_LOCK_NOPROMPT")


def services_and_api():
    print("services: the supervisor keeps its program going, and stops with it")
    xml = winsvc._xml("claude-lock.service")
    ok(xml.count("LeastPrivilege") == 1 and "<UserId>S-1-5-" in xml, "the task runs as you, without administrator rights")
    ET.fromstring(xml.split("\n", 1)[1])
    SVC = "claude-lock-bot.service"
    winsvc.DIR.mkdir(parents=True, exist_ok=True)
    # the real supervisor around a harmless child: it only waits (or fails once first)
    dummy(textwrap.dedent(f"""
    import subprocess, sys
    from claudelock import winsvc
    winsvc.UNITS[{SVC!r}] = ("telegram", "bot", 0.5, "bot.log", "")
    real, n = subprocess.Popen, [0]
    class P(real):
        def __init__(self, cmd, **k):
            if "claudelock.cli" in cmd:
                n[0] += 1
                code = "print('failed once')" if n[0] == 1 else (
                    "from claudelock import winsvc; winsvc.follow_supervisor(); print('up', flush=True); import time; time.sleep(60)")
                cmd = [sys.executable, "-I", "-c", code]
            super().__init__(cmd, **k)
    subprocess.Popen = P
    winsvc.supervise({SVC!r})
    """))
    log_text = lambda: winsvc.log_file(SVC).read_text(encoding="utf-8") if winsvc.log_file(SVC).exists() else ""  # noqa: E731
    ok(wait(lambda: "failed once" in log_text() and "up" in log_text().split("failed once")[1], 15) and winsvc.active(SVC), "a program that ends is started again, output in the log file")
    d = winsvc._state(SVC)
    second = dummy(f"from claudelock import winsvc; winsvc.supervise({SVC!r})")
    ok(wait(lambda: second.poll() is not None, 15) and winsvc._state(SVC) == d, "a second supervisor leaves at once: never two watchdogs")
    child = psutil.Process(d["child"])
    grand = child.children(recursive=True)
    psutil.Process(d["pid"]).kill()
    ok(wait(lambda: not any(x.is_running() for x in grand or [child]), 5), "without its supervisor the program ends by itself")
    ok(not winsvc.active(SVC) and winsvc._stop(SVC), "and it counts as stopped")

    print("phone API over TLS")
    c.set_profile(7, log)
    api.addresses = lambda: ["127.0.0.1"]
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        c.cfg.api_port = so.getsockname()[1]
    msg = c.phone_enable(True)
    ok(("phone_open", c.cfg.api_port) in calls and c.cfg.api_enabled, f"phone access on, firewall rule asked for ({msg})")
    api.service_running = lambda: True
    pd = c.phone_pair("Pixel")
    tok = parse_qs(urlparse(pd["uri"]).query)["t"][0]
    srv = api.Server(("127.0.0.1", c.cfg.api_port), api.make_handler(c, api._Fails()))
    srv.secure(api.CERT, api.KEY)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    trust = ssl.create_default_context(cafile=str(api.CERT))
    trust.check_hostname = False


    def get(path, token=tok):
        rq = urllib.request.Request(f"https://127.0.0.1:{c.cfg.api_port}{path}", headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(rq, context=trust, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None


    code, st = get("/v1/status")
    ok(code == 200 and st.get("profile"), f"({code}) the certificate is valid and the status answers")
    ok(get("/v1/status", "wrong")[0] == 401, "a wrong token is refused")
    ok(set(core.snapshot_json(c.snapshot())) <= set(st) | {"now"}, "the same fields as on Linux, so the phone app needs no change")
    srv.shutdown()
    admin_answer.update(ok=False, msg="no")
    c.phone_enable(False)
    fw.clear()
    ok("may still block" in c.phone_enable(True), "no permission for the firewall rule: said, not hidden")
    admin_answer.update(ok=True)
    c.phone_enable(False)
    ok(not c.cfg.api_enabled, "phone access off")

    print("an action in its own process, as the apps start it")
    oid = c.start_op("set_option", (), {"freeze_max": 420})
    ok(wait(lambda: (c.op_result(oid) or {}).get("state") == "done", 20) and c.op_result(oid)["ok"], c.op_result(oid)["msg"])
    ok(config.load().freeze_max == 420, "it did its work")

    print("command line")
    env = dict(os.environ, NO_COLOR="1")
    for args in (["--version"], ["--help"], ["profile"], ["events"], ["sessions"], ["status"], ["history"], ["config"]):
        r = subprocess.run([*system.self_cmd(), *args], capture_output=True, env=env, stdin=subprocess.DEVNULL)
        err = r.stderr.decode("utf-8")
        ok(r.returncode == 0 and "Traceback" not in err, f"claude-lock {args[0]}" + (f" {err[-600:]}" if err else ""))
        if args == ["profile"]:
            ok("Germany ۱" in r.stdout.decode("utf-8"), "names in any script print correctly")

    print("the bot's own command gets a message as text, never as code")
    from claudelock import telegram
    got, evil = TMP / "forwarded", "سلام\"; & ni '" + str(TMP / "pwned") + "' #' | $(1+1) %PATH% & echo"
    fwd = SimpleNamespace(telegram_forward=f"[IO.File]::WriteAllText('{got}.tmp', $env:TG_TEXT + '|' + $env:TG_ALLOWED); "
                                           f"Move-Item '{got}.tmp' '{got}'")
    telegram._forward(fwd, {}, {"text": evil, "chat": {"id": 9}}, False)
    ok(wait(got.exists, 20) and got.read_text(encoding="utf-8") == evil + "|0" and not (TMP / "pwned").exists(),
       "a hostile message arrives unchanged and runs nothing")

def edit(fn):
    d = json.loads(files.read_text(settings))
    fn(d)
    settings.write_text(json.dumps(d), encoding="utf-8")


def claude_stub(reg: dict, calls: list):
    """A stand-in for `claude plugin …`: a registry, and settings.json edited as Claude Code does."""
    from claudelock import modkit

    def fake(*args, timeout=120, input=None):
        calls.append(args)
        if args[:2] == ("plugin", "list"):
            return json.dumps([{"id": k, **v} for k, v in reg.items()])
        verb, pid = args[1], args[2] if len(args) > 2 else ""
        if verb == "install":
            pid = pid if "@" in pid else f"{pid}@{modkit.MARKET}"
            reg[pid] = {"enabled": True}
            edit(lambda d: (d.setdefault("enabledPlugins", {}).update({pid: True}),
                            d.setdefault("pluginConfigs", {}).update({pid: {"options": {"stateDir": args[-1].split("=", 1)[1]}}})))
        elif verb in ("enable", "disable"):
            reg[pid]["enabled"] = verb == "enable"
            edit(lambda d: d.setdefault("enabledPlugins", {}).update({pid: verb == "enable"}))
        elif verb == "uninstall":
            reg.pop(pid)
            edit(lambda d: d.get("enabledPlugins", {}).pop(pid, None))
        return ""
    modkit.claude = fake
    modkit.find_claude = lambda fresh=False: r"C:\fake\claude.exe"


def token_saver():
    from claudelock import cli, modkit, tokens
    print("token saver: claude-lock installs the mod, sets its mode, and undoes only what it changed")
    reg = {"tokenban@my-tools": {"enabled": True}}
    calls: list = []

    claude_stub(reg, calls)
    edit(lambda d: d.setdefault("enabledPlugins", {}).update({"tokenban@my-tools": True}))

    proj = TMP / "claude/projects/p"
    proj.mkdir(parents=True)
    rows = [{"type": "assistant", "message": {"id": f"m{i}", "usage": {"input_tokens": 1000, "cache_read_input_tokens": 99_000,
                                                                       "cache_creation_input_tokens": 0}}} for i in range(30)]
    rows += [rows[0], {"type": "assistant", "isSidechain": True, "message": {"id": "side", "usage": {"input_tokens": 900_000}}}]
    (proj / "a.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    ok(tokens.baseline() == 100_000, "the baseline is the mean context per request, each request once, subagents left out")
    (proj / "a.jsonl").write_text("\n".join(json.dumps(r) for r in rows[:5]), encoding="utf-8")
    ok(tokens.baseline() == 0, "too few requests make no baseline")
    (proj / "a.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

    st = c.tokens_status()
    ok(not st["enabled"] and st["others"] == ["tokenban@my-tools"], "status reads settings.json, without running claude")
    msg = c.tokens_on("balanced", log)
    d = json.loads(files.read_text(settings))
    ok(d["enabledPlugins"] == {"tokenban@my-tools": False, tokens.ID: True} and "tokenban@my-tools disabled" in msg,
       "on: installs the mod and disables another copy, so only one compacts")
    ok(d["pluginConfigs"][tokens.ID]["options"]["stateDir"] == str(config.STATE_DIR), "the mod is pointed at the state folder")
    ok(d["autoCompactWindow"] == tokens.WINDOW and d["env"] == {"FOO": "سلام"} and d["model"] == "x",
       "an unset autoCompactWindow is set; the rest of settings.json is kept")
    ok((config.STATE_DIR / "settings.json.before-tokens").exists(), "settings.json is backed up first")
    shared = json.loads(files.read_text(tokens.TOKENS))
    ok(shared == {"mode": "balanced", "baseline": 100_000}, "mode and baseline go to tokens.json for the mod")
    snap = core.snapshot_json(c.snapshot(check_proxy=False))
    ok(snap["tokens"]["enabled"] and snap["tokens"]["mode"] == "balanced", "the API and the phone see it in the status")

    (config.STATE_DIR / "tokens-live.json").write_text(json.dumps({
        "updatedAt": time.time() * 1000, "mode": "balanced", "profile": "balanced", "context": 120_000, "trigger": 250_000,
        "limits": [{"kind": "five_hour", "percentUsed": 41.6}, {"kind": "seven_day", "percentUsed": 12}],
        "totals": {"requests": 40, "contextSum": 4_000_000, "compactions": 3}, "savedPercent": 18}), encoding="utf-8")
    text = c.answer(["tokens"])
    ok("5-hour 42% · weekly 12%" in text and "100k over 40 requests (before: 100k)" in text and "18%" in text,
       "/cl tokens reports what the mod measured")
    ok("saver" in c.answer(["tokens", "saver"]) and json.loads(files.read_text(tokens.TOKENS))["mode"] == "saver",
       "/cl tokens saver changes the mode")
    ok("Modes:" in c.answer(["tokens", "mode", "nonsense"]), "an unknown mode is refused with the list")
    refused(lambda: tokens.set_mode("turbo"), "Unknown mode")
    cli.main(["tokens", "mode", "quality"])
    ok(json.loads(files.read_text(tokens.TOKENS)) == {"mode": "quality", "baseline": 100_000}, "claude-lock tokens mode quality")

    calls.clear()
    c.tokens_on(None, log)
    ok(("plugin", "configure", tokens.ID, "--values-stdin") in calls and not any(a[1] == "install" for a in calls),
       "on again: no second install, the option is refreshed")
    msg = c.tokens_off(False, log)
    d = json.loads(files.read_text(settings))
    ok(d["enabledPlugins"] == {"tokenban@my-tools": True, tokens.ID: False} and "autoCompactWindow" not in d,
       "off: the mod is disabled, the other copy comes back, autoCompactWindow goes")
    edit(lambda d: d.update(autoCompactWindow=500_000))
    c.tokens_on(None, log)
    c.tokens_off(False, log)
    ok(json.loads(files.read_text(settings))["autoCompactWindow"] == 500_000, "a window you chose yourself is never touched")
    edit(lambda d: d.pop("autoCompactWindow"))
    c.tokens_on(None, log)
    calls.clear()
    c.tokens_off(True, log)
    ok(tokens.ID not in reg and ("plugin", "marketplace", "remove", tokens.MARKET) in calls
       and not tokens.TOKENS.exists() and not tokens.OWN.exists(), "remove: uninstalled, its marketplace and files gone")
    calls.clear()
    ok(tokens.forget(settings) == "" and not calls, "uninstalling the app: nothing to run if it was never on")
    c.tokens_on(None, log)
    ok(tokens.forget(settings).startswith("Token saver removed") and tokens.ID not in reg, "uninstalling the app takes the mod out")
    modkit.find_claude = lambda fresh=False: None
    edit(lambda d: d["enabledPlugins"].update({tokens.ID: True}))
    refused(lambda: c.tokens_off(False, log), "not found")
    ok("tokens_on" in core.OPS and "tokens_mode" in core.OPS, "the windows can start them in the background")
    mod = modkit.MARKET_DIR / "tokenban"
    ok((mod / ".claude-plugin/plugin.json").exists() and (mod / "hooks/register.tsx").exists(), "the mod ships inside the package")


def learning():
    from claudelock import cli, learn, modkit
    print("learning: claude-lock installs the mod, shows and edits what it learned, and undoes only what it changed")
    reg = {"tailor@my-tools": {"enabled": True}}
    calls: list = []
    claude_stub(reg, calls)
    edit(lambda d: d.setdefault("enabledPlugins", {}).update({"tailor@my-tools": True}))
    store = TMP / "claude/plugins/store"
    store.mkdir(parents=True)

    st = c.learn_status()
    ok(not st["enabled"] and st["others"] == ["tailor@my-tools"] and st["rules"] == [], "status reads files, without running claude")
    ok(c.answer(["learn"]).startswith("Learning: off (tailor@my-tools is on instead)"), "/cl learn says it is off")
    msg = c.learn_on("frozen", log)
    d = json.loads(files.read_text(settings))
    ok(d["enabledPlugins"] == {"tailor@my-tools": False, learn.ID: True} and "tailor@my-tools disabled" in msg,
       "on: installs the mod and disables another copy, so only one learns")
    ok(d["pluginConfigs"][learn.ID]["options"]["stateDir"] == str(config.STATE_DIR), "the mod is pointed at the state folder")
    ok(d["env"] == {"FOO": "سلام"} and d["model"] == "x", "the rest of settings.json is kept")
    ok(any(a[:3] == ("plugin", "install", "tailor") and str(modkit.MARKET_DIR) in a for a in calls),
       "installed from the marketplace inside the package")
    ok(json.loads(files.read_text(learn.SHARED)) == {"mode": "frozen"}, "the mode goes to learn.json for the mod")
    ok(json.loads(files.read_text(modkit.MARKET_OWN)) == {"market": True}, "the marketplace is remembered as added by claude-lock")
    refused(lambda: c.learn_on("turbo", log), "Unknown mode")

    now = time.time() * 1000
    rules = [{"id": "r1", "text": "Answer in Persian", "scope": "general", "strength": 5, "pinned": True, "inUse": True},
             {"id": "r2", "text": "Run pytest -q before saying done", "scope": "project", "project": "api", "strength": 2,
              "inUse": True},
             {"id": "r3", "text": "Keep answers short", "scope": "general", "strength": 1, "inUse": False}]
    learn.LIVE.write_text(json.dumps({"updatedAt": now, "rules": rules, "sessions": 9, "prompts": 60, "corrections": 7,
                                      "trend": {"first": 2.5, "lately": 0.8}, "spent": 41_000, "learnedAt": now,
                                      "commands": {"api": ["pytest -q"]}}), encoding="utf-8")
    (store / "tailor_inline-abc.json").write_text("{}", encoding="utf-8")
    st = c.learn_status()
    ok(st["enabled"] and st["mode"] == "frozen" and st["in_use"] == 2 and st["waiting"] == 1, "status counts rules in use")
    text = c.answer(["learn"])
    ok("2 rules in use, 1 waiting" in text and "2.5 at first → 0.8 lately" in text and "1. Answer in Persian" in text
       and "set by you" in text and "41k tokens" in text, "/cl learn shows the rules, the trend and the cost")
    snap = core.snapshot_json(c.snapshot(check_proxy=False))
    ok(snap["learn"]["enabled"] and len(snap["learn"]["rules"]) == 3, "the API and the phone see it in the status")

    ok("Forgot: Keep answers short" in c.answer(["learn", "forget", "3"]), "/cl learn forget 3")
    ok(json.loads(files.read_text(learn.SHARED))["forget"] == ["r3"] and len(c.learn_status()["rules"]) == 2,
       "the id goes to learn.json for the mod, the list drops it now")
    ok("No rule 9" in c.answer(["learn", "forget", "9"]), "a rule that is not there is refused")
    refused(lambda: learn.forget(0), "No rule")

    ok("frozen" in c.answer(["learn", "frozen"]) and "on (" in c.answer(["learn", "mode", "on"]),
       "/cl learn <mode> changes the mode")
    ok(json.loads(files.read_text(learn.SHARED))["mode"] == "on", "the new mode is in learn.json")
    refused(lambda: learn.set_mode("turbo"), "Unknown mode")
    cli.main(["learn", "mode", "frozen"])
    ok(json.loads(files.read_text(learn.SHARED))["mode"] == "frozen", "claude-lock learn mode frozen")

    ok("reset yes" in c.answer(["learn", "reset"]) and learn.LIVE.exists(), "/cl learn reset asks for a yes first")
    ok("forgotten" in c.answer(["learn", "reset", "yes"]), "/cl learn reset yes")
    shared = json.loads(files.read_text(learn.SHARED))
    ok(shared["resetAt"] >= now and "forget" not in shared and not learn.LIVE.exists() and not list(store.iterdir()),
       "reset: the mod is told, its store and the list are deleted")
    learn.LIVE.write_text(json.dumps({"updatedAt": now - 1000, "rules": rules}), encoding="utf-8")
    ok(c.learn_status()["rules"] == [], "rules written before the reset are not shown")
    real_stdin, code = sys.stdin, 0
    learn.LIVE.write_text("{}", encoding="utf-8")
    try:
        sys.stdin = io.StringIO("")                     # no terminal: needs --yes
        cli.main(["learn", "reset"])
    except SystemExit as e:
        code = e.code
    finally:
        sys.stdin = real_stdin
    ok(code not in (0, None) and learn.LIVE.exists(), "claude-lock learn reset without a terminal or --yes is refused")
    cli.main(["learn", "reset", "--yes"])
    ok(not learn.LIVE.exists(), "claude-lock learn reset --yes")

    calls.clear()
    c.learn_on(None, log)
    ok(("plugin", "configure", learn.ID, "--values-stdin") in calls and not any(a[1] == "install" for a in calls),
       "on again: no second install, the option is refreshed")
    msg = c.learn_off(False, log)
    d = json.loads(files.read_text(settings))
    ok(d["enabledPlugins"] == {"tailor@my-tools": True, learn.ID: False} and "tailor@my-tools enabled again" in msg,
       "off: the mod is disabled, the other copy comes back")
    ok(json.loads(files.read_text(learn.SHARED))["mode"] == "frozen", "off keeps the mode and what it learned")

    reg["tokenban@claude-lock"] = {"enabled": True}     # the other mod from the same marketplace
    c.learn_on(None, log)
    calls.clear()
    (store / "tailor_inline-abc.json").write_text("{}", encoding="utf-8")
    msg = c.learn_off(True, log)
    ok(learn.ID not in reg and not any(a[1] == "marketplace" for a in calls), "remove: the marketplace stays for the token saver")
    ok(not learn.SHARED.exists() and not learn.LIVE.exists() and not learn.OWN.exists() and not list(store.iterdir())
       and "what it learned was deleted" in msg, "remove: what it learned is deleted")
    reg.pop("tokenban@claude-lock")
    c.learn_on(None, log)
    calls.clear()
    c.learn_off(True, log)
    ok(("plugin", "marketplace", "remove", modkit.MARKET) in calls and not modkit.MARKET_OWN.exists(),
       "the last mod out takes the marketplace claude-lock added with it")

    calls.clear()
    ok(learn.cleanup(settings) == "" and not calls, "uninstalling the app: nothing to run if it was never on")
    c.learn_on(None, log)
    ok(learn.cleanup(settings).startswith("Learning removed") and learn.ID not in reg, "uninstalling the app takes the mod out")
    reg[learn.ID] = {"enabled": False}                  # installed by hand, from GitHub
    c.learn_on(None, log)
    ok(learn.cleanup(settings).startswith("Learning off") and learn.ID in reg and not reg[learn.ID]["enabled"]
       and not learn.OWN.exists(), "one you installed yourself is only disabled")
    modkit.find_claude = lambda fresh=False: None
    edit(lambda d: d["enabledPlugins"].update({learn.ID: True}))
    refused(lambda: c.learn_off(False, log), "not found")
    ok(all(f"learn_{x}" in core.OPS for x in ("on", "off", "mode", "reset", "forget")), "the windows can start them in the background")
    mod = modkit.MARKET_DIR / "tailor"
    ok((mod / ".claude-plugin/plugin.json").exists() and (mod / "hooks/register.tsx").exists()
       and (mod / "hooks/learn.ts").exists(), "the mod ships inside the package")
    market = json.loads(files.read_text(modkit.MARKET_DIR / ".claude-plugin/marketplace.json"))
    ok({p["name"] for p in market["plugins"]} == {"tokenban", "tailor"}, "the package marketplace lists both mods")


def desktop_app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QToolButton

    from claudelock import gui_win
    app = QApplication([])
    ids = itertools.count()
    c.set_profile(7, log)
    ops: list = []
    core.Controller.start_op = lambda self, name, args=(), kw=None, **k: ops.append((name, tuple(args), dict(kw or {}))) or f"op{next(ids)}"
    core.Controller.op_result = lambda self, oid: {"state": "done", "ok": True, "msg": "done"}
    S = sessions.Session
    system.links = lambda: [WIFI, LAN]
    demo = core.Snapshot(
        throne_installed=True, throne_running=True, route_profile="Default", profile=c.throne.profile(7), links=[LAN, WIFI],
        default_iface="Ethernet", proxy=system.ProxyCheck(True, 120.0, 404), killswitch=False,
        sessions=[S(11, "s-11", str(work), "", "<b>A & B</b>", "cli", "busy", last_prompt="x < y")],
        interrupted=[{"id": "i1", "label": "one", "cwd": str(work), "killed": time.time()}, {"id": "i2", "label": "two", "cwd": str(work)}],
        prompts=[{"id": "claude-x", "key": "k", "label": "x", "question": "Run?", "options": ["1. Yes"]}],
        telegram={"token": "1…2", "has_token": True, "chats": ["4"], "bot": "b"})
    core.Controller.snapshot = lambda self: demo
    sessions.live = lambda: list(demo.sessions)
    w = gui_win.Window()
    w.show()

    def settle(cond=lambda: True, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return False
    ok(settle(lambda: w.snap is not None and w.stab_at), "the window comes up and shows the first status")

    def pressed(name, *args, **kw):
        got = ops[-1] if ops else None
        ops.clear()
        settle()
        return got == (name, args, kw) or print("got", got)

    def find(root, text, kind=QPushButton):
        return next(b for b in root.findChildren(kind) if text in (b.text(), b.accessibleName()) and b.isVisibleTo(root))

    def tap(row):
        for t in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            app.sendEvent(row, QMouseEvent(t, QPointF(20, 20), row.mapToGlobal(QPointF(20, 20)), Qt.MouseButton.LeftButton,
                                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    ok(not ops, "showing a state starts no action")
    w._show_usage({"days": ["2026-12-28", "2026-12-29"], "daily": [0, 1500], "used": 1500, "cached": 9,
                   "projects": [{"name": "<b>shop</b>", "path": "C:\\shop", "used": 1500, "cached": 9, "daily": [0, 1500]}]})
    ok(w.usage_rows[0].title.text() == "<b>shop</b>" and "2k new tokens" in w.g_usage.desc.text(), "token use per project")
    w._show_usage({"error": "x"})
    w.sw_tray.sw.click()
    ok(pressed("set_option", tray=False) and w.tray is None, "the icon beside the clock can be switched off")
    if gui_win.QSystemTrayIcon.isSystemTrayAvailable():
        w.on_tray(True)
        ops.clear()
        ok([a.text() for a in w.tray_items.actions() if a.isEnabled() and a.text()][-2:] == ["Open Claude Lock", "Quit"], "its menu")
        w.close()
        ok(not w.isVisible(), "closing the window leaves the icon")
        w.tray_pick("open")
        ok(w.isVisible(), "which opens it again")
        w.on_tray(False)
        ops.clear()
    held = gui_win.QMenu()                             # the same menu without an icon: a server may have no tray
    w._fill(held, gui_win.traymenu.menu(w.snap, w.ctl.cfg)[2])
    subs = {a.text(): a.menu() for a in held.actions() if a.menu()}
    ok({"Phone", "More"} <= set(subs), "the menu has its submenus")
    ticks = {a.text(): a.isCheckable() for a in subs["Phone"].actions()} if "Phone" in subs else {}
    ok(ticks.get("Control sessions from the phone") is True and ticks.get("Pair a phone…") is False, "with ticks")
    ops.clear()
    next(a for a in subs["More"].actions() if a.text() == "Restart Throne").trigger()
    ok(pressed("restart_throne"), "and a click on one does it")
    w.ctl.cfg.tray = False
    ok(w.hero.go.isVisibleTo(w) and w.hero.go.text() == "Connect", "not locked: the big button shows")
    w.hero.go.click()
    ok(pressed("lock_on"), "Connect")
    w.intent.clear()
    w.render(demo)
    w.sw_lock.sw.click()
    ok(w.sw_lock.sw.isChecked() and pressed("lock_on"), "Claude lock")
    demo.rule = demo.hosts = demo.env = demo.watchdog_active = True
    w.render(demo)
    w.intent.clear()
    w.sw_wifi.sw.click()
    ok(pressed("link_on", "wifi"), "Wi-Fi only")
    w.intent.clear()
    w.render(demo)
    w.sw_lan.sw.click()
    ok(pressed("link_on", "ethernet"), "LAN only")
    w.sw_ks.sw.click()
    ok(pressed("killswitch_on"), "kill-switch")
    ok(not w.hero.go.isVisibleTo(w), "locked and live: no button")
    w.opened, demo.throne_running, demo.port_open, demo.proxy = False, False, False, system.ProxyCheck(False, error="refused")
    w.connect_on_open(demo)
    ok(pressed("lock_on", ask=False), "Throne closed: connects by itself, once, without asking for rights")
    w.connect_on_open(demo)
    ok(not ops, "not a second time")
    demo.throne_running, demo.port_open, demo.proxy = True, True, system.ProxyCheck(True, 120.0, 404)
    w.intent.clear()
    w.render(demo)
    w.sw_auto.sw.click()
    ok(pressed("set_option", auto_connect=False), "Connect automatically")
    find(w, "Suggest").click()
    ok(pressed("backups_auto"), "Suggest backup profiles")
    w.sw_tok.sw.click()
    ok(pressed("tokens_on"), "token saver")
    w.c_tmode.activated.emit(3)
    ok(pressed("tokens_mode", "saver"), "token saver mode")
    demo.tokens = {"enabled": True, "mode": "saver", "fresh": True, "five_hour": 41.6, "seven_day": 12, "requests": 40,
                   "mean": 100_000, "saved": 18, "baseline": 120_000, "compactions": 3}
    w.intent.clear()
    w.render(demo)
    ok(w.sw_tok.sw.isChecked() and w.c_tmode.currentIndex() == 3 and "5-hour 42%" in w.r_tok.sub.text(),
       "the token saver row shows the mod's numbers")
    ok(not w.r_learn.isVisibleTo(w), "learning off: only its switch shows")
    w.sw_learn.sw.click()
    ok(pressed("learn_on"), "learning")
    demo.learn = {"enabled": True, "mode": "on", "in_use": 2, "waiting": 1, "sessions": 9, "trend": {"first": 2.5, "lately": 0.8},
                  "rules": [{"id": "r1", "text": "Answer <in> Persian", "inUse": True}, {"id": "r2", "text": "later", "inUse": False}]}
    w.intent.clear()
    w.render(demo)
    sub = w.r_learn.sub.text()
    ok(w.sw_learn.sw.isChecked() and w.r_learn.isVisibleTo(w) and "2 rules in use, 1 waiting" in sub and "2.5 → 0.8" in sub
       and "• Answer <in> Persian" in sub and "later" not in sub, "the learning row shows what it learned")
    w.c_lmode.activated.emit(1)
    ok(pressed("learn_mode", "frozen"), "learning mode")
    for text, op, args in (("Freeze all", "freeze_sessions", ()), ("Resume all", "resume_all", ()), ("Approve", "answer_prompt", ("claude-x", True)),
                           ("Deny", "answer_prompt", ("claude-x", False)), ("Send test", "telegram_test", ()), ("Remove", "telegram_forget", ())):
        w.r_bot.expand(True)
        find(w, text).click()
        ok(pressed(op, *args), text)
    find(w.int_rows[1][0], "Resume").click()
    ok(pressed("resume_session", "i2"), "Resume one")
    find(w.int_rows[1][0], "Dismiss").click()
    ok(pressed("dismiss_session", "i2"), "Dismiss one")
    ex = w.session_rows[0][1]
    ok(ex.head.title.text() == "<b>A & B</b>" and ex.head.title.textFormat() == Qt.TextFormat.PlainText, "session names are shown as they are")
    tap(ex.head)
    ok(ex.open, "a session opens its details")
    def row():
        return w.session_rows[0][1]
    done = core.Controller.op_result
    core.Controller.op_result = lambda self, oid: {"state": "running"}
    find(ex, "Freeze").click()
    ok(row().open and not find(row(), "Freezing…").isEnabled() and any(b.text() == "freezing…" for b in row().findChildren(gui_win.Badge)),
       "the row says Freezing… at once")
    ok(ops[-1] == ("freeze_session", (11,), {}), "Freeze one")
    core.Controller.op_result = done
    demo.sessions[0].frozen = True
    ok(settle(lambda: not w.pending and any(b.text() == "Unfreeze" for b in row().findChildren(QPushButton))), "then Unfreeze")
    ops.clear()
    find(row(), "Unfreeze").click()
    ok(find(row(), "Unfreezing…") and pressed("thaw_session", 11), "Unfreeze one")
    w.tick.stop()                                  # no full check from here: the sessions refresh by themselves
    demo.sessions = [dataclasses.replace(demo.sessions[0], frozen=False, status="idle")]
    ok(settle(lambda: any(b.text() == "idle" for b in row().findChildren(gui_win.Badge)), 3), "a session's state shows within a second or so")
    w.tick.start()
    find(row(), "Kill").click()
    ok(find(row(), "Killing…") and pressed("kill_session", 11), "Kill one")
    w.session_key = None
    w.render(demo)
    ok(w.session_rows[0][1].open, "details stay open when the list is drawn again")
    w.c_drop.activated.emit(1)
    ok(pressed("set_option", on_drop="kill"), "action when the route drops")
    w.set_opt(on_drop="freeze")
    ops.clear()
    find(w.row_fmax, "More", QToolButton).click()
    find(w.row_fmax, "More", QToolButton).click()
    ok(not ops and settle(lambda: ops, 3) and pressed("set_option", freeze_max=(c.cfg.freeze_max // 60 + 2) * 60), "minutes: several clicks, one save")
    w.sw_resume.sw.click()
    ok(pressed("set_option", auto_resume=not c.cfg.auto_resume), "Auto-resume")
    w.sw_smart.sw.click()
    ok(pressed("set_option", smart_route=not c.cfg.smart_route), "Smart route")
    w.sw_phone.sw.click()
    ok(pressed("phone_enable", True), "phone access")
    w.sw_tglisten.sw.click()
    ok(pressed("telegram_setup", listen=True), "answer /cl commands")
    w.e_chats.setText("5, 6")
    find(w, "Save").click()
    ok(pressed("telegram_setup", None, ["5", "6"], None, None, "", ""), "Telegram save")
    for a, op in (("Restart Throne", "restart_throne"), ("Sync from Throne", "sync"), ("Check exit IP now", "check_exit_msg")):
        next(x for x in w.menu.actions() if x.text() == a).trigger()
        ok(pressed(op), f"menu: {a}")
    dialogs = []
    QDialog.exec = lambda self: dialogs.append(self) or 1
    find(w, "What is this? Protection", QToolButton).click()
    d = dialogs[-1]
    ok(d.windowTitle() == "Protection" and any("main switch" in x.text() for x in d.findChildren(gui_win.QLabel)), "the ? beside a section explains it")
    w.pick_profile()
    d = dialogs[-1]
    d.search.setText("finl")
    left = [r for _n, _g, rows in d.groups for r, _h in rows if r.isVisibleTo(d)]
    ok([r.title.text() for r in left] == ["Finland"], "profile search")
    tap(left[0])
    ok(settle(lambda: ops) and "Finland" in dialogs[-1].findChildren(type(w.wtitle))[0].text() and pressed("set_profile", 8), "a profile is switched only after the question")
    w.add_failover()
    d = dialogs[-1]
    tap(next(r for _n, _g, rows in d.groups for r, _h in rows if r.title.text() == "Sweden"))
    ok(settle(lambda: ops) and pressed("set_option", failover_profiles=[9]), "backup profile added")
    w.confirm_kill()
    ok(pressed("kill_sessions"), "Kill all, after the question")
    w.confirm_learn_reset()
    ok(pressed("learn_reset"), "Forget everything, after the question")
    w.about()
    c.phone_pair = lambda name: {"uri": "claudelock://x", "hosts": ["1.2.3.4"], "port": 8743}
    core.Controller.phone_pair = lambda self, name: c.phone_pair(name)
    tails = [gui_win.tailnet.read(False, {}, {}, {}, True, None, None), gui_win.tailnet.read(
        True, {"BackendState": "Running", "Self": {"TailscaleIPs": ["100.1.1.1"], "ExitNodeOption": True}, "Peer": {"k": {"OS": "android"}}},
        {"AdvertiseRoutes": ["0.0.0.0/0"]}, {}, True, True, True)]
    w.ctl.tailscale_status = lambda: {**tails[0], "busy": ""}
    td = gui_win.TailscaleDialog(w)
    td.show()
    ok(settle(lambda: td.go.isVisible() and td.go.text() == "Set up", 5), "Tailscale: what is missing, and one button")
    ok(len(td.group.findChildren(gui_win.Row)) == 7 and not w.b_tail.isVisibleTo(w), "every step is listed")
    tails.pop(0)
    td.refresh()
    ok(settle(lambda: not td.go.isVisible() and "Ready" in td.info.text(), 5) and w.b_tail.text() == "ready", "the steps tick themselves off")
    td.done(0)
    jobs = {"on": True, "paused": False, "at_once": 2, "found": 3, "dirs": ["C:\\code"], "tasks": [
        {"id": "t1", "now": "running", "state": "running", "name": "shop", "title": "Fix it", "text": "x", "why": "", "note": "", "branch": None, "review": ""}]}
    w.ctl.tasks_status = lambda: jobs
    jd = gui_win.TasksDialog(w)
    jd.show()
    ok(settle(lambda: jd.halt.isVisible() and len(jd.line.findChildren(gui_win.Row)) == 1 and len(jd.dirs.findChildren(gui_win.Row)) == 1, 5),
       "tasks from the phone: the line, Stop all, and the folders that are searched")
    jobs = {**jobs, "paused": True, "tasks": [], "dirs": []}
    jd.refresh()
    ok(settle(lambda: not jd.halt.isVisible() and jd.rest.text() == "Go on", 5), "paused, and nothing runs")
    jobs = {**jobs, "paused": False, "tasks": [{"id": "t2", "now": "done", "state": "done", "name": "shop", "title": "Add a page", "text": "x", "why": "", "note": "Finished", "branch": "task/a", "review": "open"}]}
    seen = {"id": "t2", "review": "open", "own": True, "head": "abc1234", "into": "main", "why": "", "undo": "", "tests": None, "commits": [{}],
            "files": {"list": [{"path": "a", "add": 3, "del": 1}], "hidden": 0}}
    w.ctl.task_review = lambda tid: seen
    jd.refresh()
    ok(settle(lambda: any(b.text() == "to review" for b in jd.line.findChildren(gui_win.Badge)), 5), "a finished task waits for a review")
    row = next(r for r in jd.line.findChildren(gui_win.Row) if r.title.text() == "Add a page")      # the old rows go a moment later
    ok(settle(lambda: row.rect().contains(20, 20), 5), "its row is laid out")
    tap(row)
    d = dialogs[-1]
    ok(isinstance(d, gui_win.ReviewDialog), f"a click opens its review ({type(d).__name__})")
    ok("1 file changed, +3" in " ".join(x.text() for x in d.findChildren(gui_win.QLabel)) and not find(d, "Send back").isEnabled(), "what it did; sending back needs a word")
    find(d, "Accept and merge").click()
    ok(pressed("task_accept", "t2", "abc1234", "main"), "accepted: exactly what was looked at")
    d = gui_win.ReviewDialog(w, jobs["tasks"][0], seen)
    d.findChildren(gui_win.QLineEdit)[0].setText("Shorter")
    find(d, "Send back").click()
    ok(pressed("task_back", "t2", "Shorter"), "sent back with what should be different")
    d = gui_win.ReviewDialog(w, jobs["tasks"][0], {**seen, "review": "accepted", "undo": "It is pushed already"})
    ok(not find(d, "Take it back").isEnabled(), "a pushed one cannot be taken back here")
    jd.done(0)
    pd = gui_win.PairDialog(w)
    pd.show()
    pd.go.click()
    ok(settle(lambda: pd.pic.isVisible()) and "1.2.3.4" in pd.hint.text(), "the pairing code appears")

    def no_start(*a, **k):
        raise core.OpError("busy")
    core.Controller.start_op = no_start
    demo.rule = demo.hosts = demo.env = demo.watchdog_active = False
    w.intent.clear()
    w.render(demo)
    w.sw_lock.sw.click()
    ok(not w.sw_lock.sw.isChecked(), "an action that cannot start puts its switch back")
    gui_win.restyle(app, w)
    started: list = []
    gui_win.popen_detached = started.append
    w.server = SimpleNamespace(close=lambda: started.append("closed"))
    w.tick.stop()
    w._tick()
    ok(not started, "no restart while the code is unchanged")
    real, gui_win._code_stamp = gui_win._code_stamp, lambda: w.code_stamp + 5
    w._tick()
    ok(not started, "an update may still be copying files: wait")
    w.pending["x"] = {}
    w._tick()
    ok(not started, "no restart in the middle of an action")
    w.pending.clear()
    w._tick()
    ok(started == ["closed", [system.python(window=True), "-I", "-m", "claudelock.gui_win"]] and real() > 0, "the window starts again on the updated code")
    demo.profile, demo.throne_installed, demo.links, demo.sessions, demo.telegram = None, False, [], [], {}
    demo.proxy = system.ProxyCheck(False, None, 0, "timed out")
    w.show_poll(demo)
    ok(settle() and not w.sw_lock.sw.isEnabled(), "without Throne it says so and stays usable")
    links: list = []
    gui_win.QDesktopServices = SimpleNamespace(openUrl=lambda u: links.append(u.toString()))
    ok(w.hero.go.isVisibleTo(w) and w.hero.go.text() == "Get Throne", "and the big button leads to it")
    w.hero.go.click()
    ok(links == [gui_win.helptext.LINKS["throne"]], "its download page")
    w.close()


def terminal_app():
    import asyncio

    from claudelock import tui
    c.set_profile(7, log)
    system.links = lambda: [WIFI, LAN]
    ops: list = []
    real_start = core.Controller.start_op
    core.Controller.start_op = lambda self, name, args=(), kw=None, **k: ops.append((name, tuple(args))) or "op1"
    core.Controller.op_result = lambda self, oid: {"state": "done", "ok": True, "msg": "done"}

    async def go():
        app = tui.ClaudeLockTUI()
        async with app.run_test(size=(120, 50)) as pilot:
            for _ in range(100):
                await pilot.pause(0.05)
                if app.snap:
                    break
            ok(app.snap is not None, "the terminal app comes up")
            ok(app._sudo_ready(), "it never asks for a sudo password here")
            await pilot.press("l")
            await pilot.pause(0.2)
            ok(ops and ops[-1][0] == "lock_on", "its keys start the same actions")
            await pilot.press("o")
            await pilot.pause(0.2)
            ok(ops[-1][0] == "tokens_on", "o turns the token saver on")
            await pilot.press("n")
            await pilot.pause(0.2)
            ok(ops[-1][0] == "learn_on", "n turns learning on")
            app.save_screenshot(str(TMP / "tui.svg"))
    asyncio.run(go())
    text = (TMP / "tui.svg").read_text(encoding="utf-8").replace("&#160;", " ")
    ok("Firewall" in text and "nftables" not in text and "/etc/hosts" not in text, "it speaks Windows")
    if os.environ.get("CLAUDE_LOCK_TUI_SHOT"):
        shutil.copy(TMP / "tui.svg", os.environ["CLAUDE_LOCK_TUI_SHOT"])
    core.Controller.start_op = real_start


PARTS = {f.__name__: f for f in (actions, processes, services_and_api, token_saver, learning, desktop_app,
                                           terminal_app)}
if len(sys.argv) < 2:                                  # all parts, side by side, each in its own process and folder
    shutil.rmtree(TMP, ignore_errors=True)
    ps = [subprocess.Popen([PY, "-u", __file__, name], stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for name in PARTS]
    for name, p in zip(PARTS, ps):
        print(f"===== {name}\n" + p.communicate()[0].decode("utf-8", "replace").replace("\r\n", "\n"), end="", flush=True)
    if any(p.returncode for p in ps):
        sys.exit("FAILED: " + ", ".join(n for n, p in zip(PARTS, ps) if p.returncode))
    print("ALL PASS")
    sys.exit()
t0 = time.monotonic()
try:
    PARTS[sys.argv[1]]()
    print(f"passed in {time.monotonic() - t0:.0f} s")
finally:
    for p in started:
        try:
            for k in psutil.Process(p.pid).children(recursive=True):
                k.kill()
            p.kill()
        except psutil.Error:
            pass
    time.sleep(0.5)
    shutil.rmtree(TMP, ignore_errors=True)
