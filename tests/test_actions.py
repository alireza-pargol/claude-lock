"""Exercise every action against a copy of the Throne database, with fake /etc/hosts and Claude
settings, and with every process-level effect (Throne stop/start, systemctl, sudo, kill) mocked.
Nothing on the real system is touched. Run: python tests/test_actions.py [path/to/throne.db]"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="claude-lock-test-"))
os.environ["XDG_STATE_HOME"] = str(TMP / "state")
os.environ["XDG_CONFIG_HOME"] = str(TMP / "config")
os.environ["XDG_CACHE_HOME"] = str(TMP / "cache")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from claudelock import config, core, system, throne  # noqa: E402

src = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / ".config/Throne/config/throne.db")
db = TMP / "throne.db"
with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as a, sqlite3.connect(db) as b:
    a.backup(b)
hosts = TMP / "hosts"
hosts.write_text("127.0.0.1 localhost\n")
settings = TMP / "settings.json"
settings.write_text(json.dumps({"model": "x", "env": {"FOO": "1"}}))

calls = []
system.HOSTS = hosts
system.kill_claude = lambda: (_ for _ in ()).throw(AssertionError("kill_claude must not run in tests"))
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

cfg = config.Config(throne_db=str(db), claude_settings=str(settings))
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

print("wifi off, lock off")
c.wifi_off(log)
ok(not bound() and c.wifi_lock() is None, "wifi off: bindings cleared")
c.lock_off(log)
ok(rule() is None and not system.hosts_blocked() and not svc_state["active"], "off: all undone")
ok(hosts.read_text() == "127.0.0.1 localhost\n", "off: hosts file exactly restored")
ok(all(r[0] != "kill" for r in calls), "never killed anything")

print(f"\nall good ({sum(1 for r in calls if r == ('throne', 'stop'))} mocked Throne restarts)")
shutil.rmtree(TMP)
