"""Tailscale with one button, against a pretend `tailscale` program that keeps its state in a file.
Nothing of the real Tailscale is touched. Linux and Windows. Run: python tests/test_tailnet.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="claude-lock-tailnet-"))
os.environ.update(XDG_STATE_HOME=str(TMP / "state"), XDG_CONFIG_HOME=str(TMP / "config"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for s in (sys.stdout, sys.stderr):
    s.reconfigure(encoding="utf-8")

from claudelock import core, system, tailnet  # noqa: E402

failed = []


def ok(cond, what, extra=""):
    print(("  ✓ " if cond else "  ✗ ") + what + ("" if cond else f"   <<< {str(extra)[:600]}"), flush=True)
    if not cond:
        failed.append(what)


# ---------- what it says about itself → the steps ----------
ALL = ["0.0.0.0/0", "::/0"]
PHONE = {"k": {"OS": "android", "HostName": "phone", "Online": True, "TailscaleIPs": ["100.1.1.2"]}}
ST = {"BackendState": "Running", "Self": {"TailscaleIPs": ["fd7a::1", "100.1.1.1"], "ExitNodeOption": True}, "Peer": PHONE}
NET = {"DNS": {"Resolvers": [{"Addr": "1.1.1.1", "UseWithExitNode": True}]}}


def read(installed=True, st=ST, routes=ALL, net=NET, forward=True, tun=True, guard=True, fix=False, rule=None):
    return tailnet.read(installed, st, {"AdvertiseRoutes": routes}, net, forward, tun, guard, fix, rule)


print("the steps")
d = read()
ok(d["ready"] and not d["button"] and d["ip"] == "100.1.1.1" and d["phones"][0]["name"] == "phone", "everything done: ready", d)
for want, button, kw in [
    ("install", True, dict(installed=False, st={})), ("login", True, dict(st={"BackendState": "NeedsLogin"})),
    ("login", True, dict(st={"BackendState": "Stopped"})), ("login", True, dict(st={})),
    ("offer", True, dict(routes=None)), ("offer", True, dict(forward=False)),
    ("allow", False, dict(st={**ST, "Self": {"TailscaleIPs": ["100.1.1.1"]}})),
    ("dns", False, dict(net={"DNS": {"Resolvers": [{"Addr": "1.1.1.1"}]}})), ("dns", False, dict(net={"DNS": {}})),
    ("tun", False, dict(tun=False)), ("guard", False, dict(guard=False)), ("phone", False, dict(st={**ST, "Peer": None})),
    ("rule", False, dict(rule=False)),
]:
    d = read(**kw)
    ok(d["next"] == want and bool(d["button"]) == button and not d["ready"], f"missing: {want} {list(kw)}", d)
ok("dns" not in [s["key"] for s in read(net={})["steps"]], "an older Tailscale that does not tell its DNS is not held against it")
ok("guard" not in [s["key"] for s in read(guard=None)["steps"]], "no kill-switch wanted: no step for it")
d = read(guard=False, fix=True)
ok(d["next"] == "guard" and d["button"] and "button" in next(s for s in d["steps"] if s["key"] == "guard")["text"], "Windows: the button puts the kill-switch right", d)
ok(read(st={**ST, "Self": {**ST["Self"], "DNSName": "desk.tail1.ts.net."}})["name"] == "desk", "the name the phone's Tailscale knows it by")
ok(read(st={"BackendState": "NeedsMachineAuth"})["steps"][1]["url"].startswith(tailnet.CONSOLE), "approval opens the console")
for junk in ({"Self": None}, {"Self": [], "Peer": {"x": None}}, {"BackendState": "Running", "Self": {}, "Peer": {}}):
    ok(not read(st=junk)["ready"], f"junk is no reason to fall over: {junk}")

# ---------- the button ----------
STATE, LOG = TMP / "ts.json", TMP / "log"
(TMP / "fake.py").write_text('''
import json, os, sys, time
F, LOG = sys.argv[1], sys.argv[2]
a = sys.argv[3:]
def load(): return json.load(open(F))
def save(d):
    t = F + str(os.getpid()); json.dump(d, open(t, "w"))
    for _ in range(100):
        try: return os.replace(t, F)
        except PermissionError: time.sleep(.02)
d = load()
if a[0] in ("up", "set"): open(LOG, "a").write(" ".join(a) + "\\n")
if a[0] == "status": print(json.dumps(d["st"]))
elif a[:2] == ["debug", "prefs"]: print(json.dumps(d["prefs"]))
elif a[:2] == ["debug", "netmap"]: print(json.dumps(d["net"]))
elif a[0] == "set":
    if d.get("refuse") and not d.get("operator") and "--operator" not in a[1]: sys.exit("Access denied: prefs write access denied")
    if "--operator" in a[1]: d["operator"] = 1
    if a[1] == "--advertise-exit-node=true": d["prefs"]["AdvertiseRoutes"] = ["0.0.0.0/0", "::/0"]
    if a[1] == "--advertise-exit-node=false": d["prefs"]["AdvertiseRoutes"] = None
    save(d)
elif a[0] == "up":
    if d.get("broken"): sys.exit("backend error: no such luck")
    if d["st"]["BackendState"] == "NeedsLogin":
        d["st"]["AuthURL"] = "https://login.tailscale.com/a/abc"; save(d)
        while not os.path.exists(F + ".signed"):
            if not os.path.exists(F): sys.exit()          # the test is over
            time.sleep(.05)
        d = load()
    d["st"].update(BackendState="Running", AuthURL=""); save(d)
''', encoding="utf-8")
if system.WINDOWS:
    exe = TMP / "tailscale.cmd"
    exe.write_text(f'@"{sys.executable}" -I "{TMP / "fake.py"}" "{STATE}" "{LOG}" %*\r\n')
else:
    exe = TMP / "tailscale"
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{TMP / "fake.py"}" "{STATE}" "{LOG}" "$@"\n')
    exe.chmod(0o755)
FWD = TMP / "ip_forward"
sudo = []


def fake_sudo(cmd, input=None, timeout=120):
    sudo.append(cmd)
    if cmd[0] == str(exe):
        return system.run(cmd, 10)
    if "sysctl" in " ".join(cmd):
        FWD.write_text("1\n")
    return subprocess.CompletedProcess(cmd, 0, "", "")


tailnet.binary = lambda: str(exe) if exe.exists() else None
tailnet.FORWARD, tailnet.SYSCTL = FWD, str(TMP / "sysctl.conf")
real_tun_on, tailnet.tun_on = tailnet.tun_on, lambda: True
system.sudo = fake_sudo
system.killswitch_current = lambda ranges: True
if system.WINDOWS:
    system.tunnel_ip, system.killswitch_there = lambda: "172.19.0.1", lambda: True
opened = []
system.open_url = opened.append
ctl = core.Controller()


def begin(st, **more):
    STATE.write_text(json.dumps({"st": {"Self": ST["Self"], "Peer": PHONE, **st}, "prefs": {}, "net": NET, **more}))
    Path(f"{STATE}.signed").unlink(missing_ok=True)
    LOG.write_text("")
    FWD.write_text("0\n")
    opened.clear()
    sudo.clear()


def until(f, seconds=15):
    end = time.time() + seconds
    while time.time() < end and not f():
        time.sleep(.05)
    return f()


def refused(fn, *a):
    try:
        fn(*a)
    except system.OpError as e:
        return str(e)
    return ""


print("the button")
begin({"BackendState": "NeedsLogin"})
said, out = [], []
t = threading.Thread(target=lambda: out.append(ctl.tailscale_on(said.append)))
t.start()
ok(until(lambda: opened) == ["https://login.tailscale.com/a/abc"], "the page to sign in on opens, once", opened)
b = ctl.tailscale_status()
ok("Sign in" in b["busy"] and not b["ready"], "meanwhile the window says what it waits for", b["busy"])
ok("being set up" in refused(ctl.tailscale_on), "a second press changes nothing")
ok(core._op_busy() is None, "and the watchdog is not held up")
Path(f"{STATE}.signed").touch()
t.join(30)
d = ctl.tailscale_status()
ok(out and "Ready" in out[0] and d["ready"] and not d["busy"], "signed in: the rest happens by itself", (out, d))
log = LOG.read_text()
ok("--accept-dns=false" in log, "the computer keeps its own DNS", log)
ok(log.index("up ") < log.index("--advertise-exit-node=true"), "offered after the sign-in, which drops earlier settings", log)
ok(tailnet.forwarding(), "traffic may pass through")
Path(tailnet.SYSCTL).touch()
if system.WINDOWS:
    ok(not sudo and ctl.cfg.phone_through == "172.19.0.1", "Windows: the firewall is told Throne's tunnel", (sudo, ctl.cfg.phone_through))
    current, applied = {"v": False}, []
    system.killswitch_current = lambda ranges: current["v"]
    system.killswitch_apply = lambda ranges, interactive=True: applied.append(ctl.cfg.phone_through) or current.update(v=True)
    ctl.cfg.phone_through = ""
    d = ctl.tailscale_status()
    ok(d["next"] == "guard" and d["button"], "a rule that does not know the tunnel yet: the button's work", d)
    ctl.tailscale_on()
    ok(applied == ["172.19.0.1"] and ctl.tailscale_status()["ready"], "and it does it", applied)
    system.tunnel_ip = lambda: "172.31.0.1"
    ok(ctl.tailscale_status()["next"] == "guard", "Throne's tunnel has another address now: said")
    system.tunnel_ip, tailnet.tun_on = lambda: "", real_tun_on
    ok(ctl.tailscale_status()["next"] == "tun", "TUN mode off: said first")
    system.tunnel_ip = lambda: "172.19.0.1"

    def no(ranges, interactive=True):
        raise system.OpError("you said No")

    def yes(ranges, interactive=True):
        current["v"] = True

    system.killswitch_apply, current["v"], ctl.cfg.phone_through = no, False, ""
    ok("said No" in refused(ctl.tailscale_on) and ctl.cfg.phone_through == "", "No in the prompt: nothing is noted as done")
    system.killswitch_apply = yes
    ctl.tailscale_on()
    current["v"] = False
    ctl.tailscale_off()
    ok(ctl.cfg.phone_through == "" and current["v"] and not ctl.tailscale_status()["offered"], "off: the tunnel is closed for the phone again")
else:
    ctl.tailscale_off()
    ok(not ctl.tailscale_status()["offered"] and any("rm" in c for c in sudo), "off: no longer offered, and the setting is gone")
if not system.WINDOWS:
    begin({"BackendState": "Running"}, refuse=True)
    ctl.tailscale_on()
    ok(ctl.tailscale_status()["ready"], "signed in long ago by root: it takes charge first")
begin({"BackendState": "Running", "Self": {"TailscaleIPs": ["100.1.1.1"]}})
msg = ctl.tailscale_on()
ok(opened == [f"{tailnet.CONSOLE}/machines/100.1.1.1"] and "Next" in msg, "not allowed yet: the console opens on this computer", (opened, msg))
begin({"BackendState": "NeedsLogin"}, broken=True)
ok("no such luck" in refused(ctl.tailscale_on) and not ctl.tailscale_status()["busy"], "what Tailscale says when it fails is passed on")
begin({"BackendState": "NeedsLogin"})
ok("Nobody signed in" in refused(tailnet.sign_in, lambda m: None, lambda u: None, 3), "nobody signs in: it stops waiting")

print("cancel, with the action as the process it really is")
p = subprocess.Popen([sys.executable, "-c", """
import os, sys, time
sys.path.insert(0, sys.argv[1])
from claudelock import core, system
system.arm_cancel(core._on_term)
class Slow:
    def __del__(self):
        print(os.getpid(), flush=True)
        end = time.monotonic() + 3
        while time.monotonic() < end: time.sleep(.01)
try:
    x = Slow(); del x
    for _ in range(100): time.sleep(.2)          # short ones, as everywhere in the app: Windows does not cut a sleep
    print("lost")
except core.Cancelled: print("cancelled")
""", str(Path(__file__).resolve().parents[1])], stdout=subprocess.PIPE, text=True)
pid = int(p.stdout.readline())
t0 = time.monotonic()
system.interrupt(pid)
said = p.communicate(timeout=40)[0].strip()
ok(said == "cancelled" and time.monotonic() - t0 < 5, "it also arrives while Python is cleaning something up", (said, time.monotonic() - t0))
begin({"BackendState": "NeedsLogin"})
bins = TMP / "bin"
bins.mkdir()
shutil.copy(exe, bins / exe.name)
if not system.WINDOWS:
    for name, body in (("sudo", 'shift; exec "$@"'), ("xdg-open", "exit 0")):
        (bins / name).write_text(f"#!/bin/sh\n{body}\n")
        (bins / name).chmod(0o755)
    os.environ["PATH"] = f"{bins}{os.pathsep}{os.environ['PATH']}"
    oid = ctl.start_op("tailscale_on")
    ok(until(lambda: "Sign in" in ctl.tailscale_status()["busy"], 30), "it waits for the sign-in")
    ok(ctl.tailscale_cancel() and until(lambda: (ctl.op_result(oid) or {}).get("state") == "done"), "cancelled", ctl.op_result(oid))
    r = ctl.op_result(oid) or {}
    ok(r.get("cancelled") and not ctl.tailscale_status()["busy"], "and nothing is left of it", r)

exe.unlink()
real_run, system.run = system.run, lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 6, "", "no network")
tailnet._proxied = lambda cfg: {}
ok(tailnet.DOWNLOAD in refused(ctl.tailscale_on), "no installer to be had: where to get it by hand")
if not system.WINDOWS:
    sudo.clear()
    system.run = lambda cmd, *a, **k: subprocess.CompletedProcess(cmd, 0, "<html>blocked</html>", "")
    ok(refused(ctl.tailscale_on) and not sudo, "a page that is not the installer never runs as root")
system.run = real_run

STATE.unlink(missing_ok=True)
time.sleep(.5)
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + (f"{len(failed)} FAILED: {failed}" if failed else "all good"))
sys.exit(bool(failed))
