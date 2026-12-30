"""The Windows kill-switch in the real Windows Firewall, with a real tunnel like Throne's (sing-box, Wintun).

It changes the firewall, so it only runs where that is meant: an administrator, CLAUDE_LOCK_REAL_FIREWALL=1 (GitHub's
machine), and the path of sing-box.exe as the argument. What Tailscale passes on for a phone leaves Windows as an ordinary
connection of a program, not bound to any address: that is what `reach` does here."""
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
WEB, NTP = "1.1.1.1", "162.159.200.1"
RANGES = [*cfg.block_ranges, f"{WEB}/32", f"{NTP}/32"]
LOG = TMP / "box.log"


def ok(cond, what, extra=""):
    print(("  ✓ " if cond else "  ✗ ") + what + ("" if cond else f"   <<< {str(extra)[:900]}"), flush=True)
    if not cond:
        failed.append(what)


def reach(udp=False, me=""):
    """(an answer came, the address it left from, what happened). Only an answer proves that something got out: Windows
    also says "sent" for a UDP packet its firewall throws away. So two servers that answer are in the blocked ranges here."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if udp else socket.SOCK_STREAM)
    s.settimeout(3)
    got = b""
    try:
        if me:
            s.bind((me, 0))
        s.connect((NTP, 123) if udp else (WEB, 80))
        s.send(b"\x23" + bytes(47) if udp else b"HEAD / HTTP/1.0\r\n\r\n")
        got = s.recv(100)
        what = "answered" if got else "closed"
    except OSError as e:
        what = str(e)
    try:
        return bool(got), s.getsockname()[0], what
    finally:
        s.close()


def both(me=""):
    return reach(me=me), reach(udp=True, me=me)


def tunnel():
    (TMP / "box.json").write_text(json.dumps({
        "log": {"level": "debug", "output": str(LOG)},
        "inbounds": [{"type": "tun", "interface_name": "throne-tun", "address": [f"{TUN}/24"], "auto_route": True, "strict_route": True,
                      "route_address": ["160.79.104.0/23", f"{WEB}/32", f"{NTP}/32"]}],
        "outbounds": [{"type": "direct", "tag": "rest"}, {"type": "direct", "tag": "pinned"}],
        # like the lock's rule in Throne: names or addresses, either is enough
        "route": {"auto_detect_interface": True, "rules": [{"domain_suffix": ["anthropic.com"], "ip_cidr": [f"{WEB}/32"], "outbound": "pinned"}]}}))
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
    ok(all(x[0] for x in both()), "TCP and UDP get their answer", both())
    winsys.killswitch_apply(RANGES)
    for r in winadmin.rules(winadmin.KS_RULE):
        print("   ", r)
    ok(winsys.killswitch_current(RANGES) and winsys.killswitch_active(RANGES) is True, "the rule: read back complete, at work", winadmin.rules(winadmin.KS_RULE))
    ok(not any(x[0] for x in both()), "TCP and UDP are stopped", both())
    card = winsys._outside()
    print("    the network card:", card)

    print("Throne's tunnel is up, the phone was not let through")
    box = tunnel()
    ok(winadmin.tunnel_ip() == TUN, "its address is found", (winadmin.tunnel_ip(), LOG.read_text(errors="replace")[-600:] if LOG.exists() else "no log"))
    ok(not any(x[0] for x in both()), "what Tailscale passes on is stopped: this is why it needs to know the tunnel", both())

    print("the phone is let through")
    ok(winadmin.run_verb("ks_apply", [RANGES, card])[0] is False, "never through the network card's address")
    through(TUN)
    ok(not winsys.killswitch_current(RANGES), "the old rule is seen as old")
    winsys.killswitch_apply(RANGES)
    for r in winadmin.rules(winadmin.KS_RULE):
        print("   ", r)
    ok(winsys.killswitch_current(RANGES), "the new rules: read back complete", winadmin.rules(winadmin.KS_RULE))
    seen = LOG.stat().st_size
    t, u = both()
    ok(t[1] == u[1] == TUN and "forbidden" not in t[2], "TCP and UDP leave from the tunnel's address", (t, u))
    time.sleep(1)
    log = LOG.read_text(errors="replace")[seen:]
    ok(f"to {WEB}:80" in log and f"to {NTP}:123" in log, "and arrive in the tunnel", log[-900:])
    ok("[pinned]: outbound connection to " + WEB in log and "[rest]: outbound packet connection" in log, "the rule catches an address without a name", log[-900:])
    print("    what the tunnel's own program got directly:", t, u, [x[:260] for x in log.splitlines() if "ERROR" in x][:4])
    ok(not any(x[0] for x in both(card)), "around the tunnel, from the network card: stopped", both(card))
    ok(winsys.killswitch_active(RANGES) is True, "the proof that it works still works")

    print("Throne closes")
    box.kill()
    box.wait(10)
    time.sleep(2)
    ok(winadmin.tunnel_ip() == "", "the tunnel is gone")
    ok(not any(x[0] for x in both()), "the same connections are stopped", both())
    ok(winsys.killswitch_active(RANGES) is True and winsys.killswitch_current(RANGES), "and the lock says so")

    print("the phone is no longer let through")
    through("")
    winsys.killswitch_apply(RANGES)
    ok(winsys.killswitch_current(RANGES) and len(winadmin.rules(winadmin.KS_RULE)) == 1 and not any(x[0] for x in both()), "one rule for everybody again", winadmin.rules(winadmin.KS_RULE))
    winsys.killswitch_remove()
    ok(not winsys.killswitch_there() and all(x[0] for x in both()), "removed: nothing is left", both())
finally:
    if box and box.poll() is None:
        box.kill()
        box.wait(10)
    winadmin.run_verb("ks_remove", [])
time.sleep(.5)
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + (f"{len(failed)} FAILED: {failed}" if failed else "all good"))
sys.exit(bool(failed))
