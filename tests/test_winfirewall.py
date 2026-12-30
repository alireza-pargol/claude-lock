"""The Windows kill-switch in the real Windows Firewall, with a real tunnel like Throne's (sing-box, Wintun).

It changes the firewall, so it only runs where that is meant: an administrator, CLAUDE_LOCK_REAL_FIREWALL=1 (GitHub's
machine), and the path of sing-box.exe as the argument. What Tailscale passes on for a phone leaves Windows as an ordinary
connection of a program, not bound to any address: that is what `plain` does here."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

if sys.platform != "win32" or os.environ.get("CLAUDE_LOCK_REAL_FIREWALL") != "1":
    sys.exit("only for a Windows machine that may lose its firewall rules: set CLAUDE_LOCK_REAL_FIREWALL=1")
TMP = Path(tempfile.mkdtemp(prefix="claude-lock-fw-"))
os.environ.update(XDG_STATE_HOME=str(TMP / "state"), XDG_CONFIG_HOME=str(TMP / "config"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for s in (sys.stdout, sys.stderr):
    s.reconfigure(encoding="utf-8")

from claudelock import config, system, winadmin, winsys  # noqa: E402

failed = []
TUN = "172.19.0.1"
cfg = config.load()
RANGES = cfg.block_ranges
IP = system._probe_ip(RANGES)
LOG = TMP / "box.log"


def ok(cond, what, extra=""):
    print(("  ✓ " if cond else "  ✗ ") + what + ("" if cond else f"   <<< {str(extra)[:900]}"), flush=True)
    if not cond:
        failed.append(what)


def reach(kind=socket.SOCK_STREAM, me="", port=443):
    """(stopped by the firewall, the address it left from, what happened)"""
    s = socket.socket(socket.AF_INET, kind)
    s.settimeout(3)
    try:
        if me:
            s.bind((me, 0))
        s.connect((IP, port))
        if kind == socket.SOCK_DGRAM:
            s.send(b"x")
        return False, s.getsockname()[0], "connected"
    except OSError as e:
        return e.winerror == 10013, s.getsockname()[0], str(e)
    finally:
        s.close()


def plain(**kw):
    return reach(**kw)


def tunnel():
    (TMP / "box.json").write_text(json.dumps({
        "log": {"level": "debug", "output": str(LOG)},
        "inbounds": [{"type": "tun", "interface_name": "throne-tun", "address": [f"{TUN}/24"], "auto_route": True, "strict_route": True,
                      "route_address": ["160.79.104.0/23"]}],
        "outbounds": [{"type": "direct"}], "route": {"auto_detect_interface": True}}))
    p = subprocess.Popen([sys.argv[1], "run", "-c", str(TMP / "box.json"), "-D", str(TMP)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.time() + 40
    while time.time() < end and p.poll() is None and not winadmin.tunnel_ip():
        time.sleep(.3)
    time.sleep(2)
    return p


def through(ip):
    cfg.phone_through = ip
    config.save(cfg)


box = None
try:
    print("without a tunnel")
    ok(not winsys.killswitch_there() and not winsys.killswitch_current(RANGES), "no rule yet")
    ok(not reach()[0], "and nothing stops a direct connection", reach())
    winsys.killswitch_apply(RANGES)
    for r in winadmin.rules(winadmin.KS_RULE):
        print("   ", r)
    ok(winsys.killswitch_current(RANGES) and winsys.killswitch_active(RANGES) is True, "the rule: read back complete, at work", winadmin.rules(winadmin.KS_RULE))
    ok(reach()[0], "a direct connection is stopped", reach())
    card = winsys._outside()
    print("    the network card:", card)

    print("Throne's tunnel is up, the phone was not let through")
    box = tunnel()
    ok(winadmin.tunnel_ip() == TUN, "its address is found", (winadmin.tunnel_ip(), LOG.read_text(errors="replace")[-600:] if LOG.exists() else "no log"))
    ok(plain()[0], "what Tailscale passes on is stopped: this is why it needs to know the tunnel", plain())

    print("the phone is let through")
    ok(winadmin.run_verb("ks_apply", [RANGES, card])[0] is False, "never through the network card's address")
    through(TUN)
    ok(not winsys.killswitch_current(RANGES), "the old rule is seen as old")
    winsys.killswitch_apply(RANGES)
    for r in winadmin.rules(winadmin.KS_RULE):
        print("   ", r)
    ok(winsys.killswitch_current(RANGES), "the new rules: read back complete", winadmin.rules(winadmin.KS_RULE))
    seen = LOG.stat().st_size
    t, u = plain(), plain(kind=socket.SOCK_DGRAM)
    ok(not t[0] and not u[0] and u[1] == TUN, "TCP and UDP pass, from the tunnel's address", (t, u))
    time.sleep(1)
    log = LOG.read_text(errors="replace")[seen:]
    ok(f"{IP}:443" in log, "and arrive in the tunnel", log[-900:])
    ok(reach(me=card)[0] and reach(kind=socket.SOCK_DGRAM, me=card)[0], "around the tunnel, from the network card: stopped", (reach(me=card), reach(kind=socket.SOCK_DGRAM, me=card)))
    ok(winsys.killswitch_active(RANGES) is True, "the proof that it works still works")
    ok("forbidden" in log.lower() or "access" in log.lower(), "even the tunnel's own program cannot go there directly", log[-900:])

    print("Throne closes")
    box.kill()
    box.wait(10)
    time.sleep(2)
    ok(winadmin.tunnel_ip() == "", "the tunnel is gone")
    ok(plain()[0] and plain(kind=socket.SOCK_DGRAM)[0], "the same connections are stopped at once", (plain(), plain(kind=socket.SOCK_DGRAM)))
    ok(winsys.killswitch_active(RANGES) is True and winsys.killswitch_current(RANGES), "and the lock says so")

    print("the phone is no longer let through")
    through("")
    winsys.killswitch_apply(RANGES)
    ok(winsys.killswitch_current(RANGES) and len(winadmin.rules(winadmin.KS_RULE)) == 1 and plain()[0], "one rule for everybody again", winadmin.rules(winadmin.KS_RULE))
    winsys.killswitch_remove()
    ok(not winsys.killswitch_there() and not reach()[0], "removed: nothing is left", reach())
finally:
    if box and box.poll() is None:
        box.kill()
        box.wait(10)
    winadmin.run_verb("ks_remove", [])
time.sleep(.5)
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + (f"{len(failed)} FAILED: {failed}" if failed else "all good"))
sys.exit(bool(failed))
