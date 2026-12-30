"""The kill-switch rules in a small network of its own: phone -> computer -> internet, each a network namespace.
The firewall and the connections of this computer are not touched. Needs root: sudo python3 tests/test_killswitch.py"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from claudelock import system  # noqa: E402

RANGES = ["160.79.104.0/23", "2607:6bc0::/48"]
CLAUDE, CLAUDE6, OTHER = "160.79.104.10", "2607:6bc0::10", "9.9.9.9"
PHONE, PC, NET = (f"cl{os.getpid()}{x}" for x in ("a", "b", "c"))
failed = []


def ok(cond, what, extra=""):
    print(f"  {'✓' if cond else '✗'} {what}" + ("" if cond else f"   <<< {extra}"), flush=True)
    if not cond:
        failed.append(what)


def sh(*cmd, ns="", **kw):
    return subprocess.run([*(["ip", "netns", "exec", ns] if ns else []), *cmd], check=True, capture_output=True, text=True, **kw).stdout


CLIENT = """
import socket, sys
ip, kind = sys.argv[1:]
s = socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM if kind == "tcp" else socket.SOCK_DGRAM)
s.settimeout(1.5)
try:
    s.connect((ip, 443))
    s.send(b"hi")
    print(s.recv(9).decode())
except TimeoutError:
    print("silence")
except OSError:
    print("refused")
"""
SERVER = """
import select, socket, sys
socks = []
for ip in sys.argv[1:]:                                # one by one: a UDP answer has to come from the address asked
    for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
        s = socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, kind)
        s.bind((ip, 443))
        if kind == socket.SOCK_STREAM:
            s.listen()
        socks.append(s)
print("up", flush=True)
while True:
    for s in select.select(socks, [], [])[0]:
        if s.type == socket.SOCK_STREAM:
            c = s.accept()[0]
            c.sendall(b"reached")
            c.close()
        else:
            _, who = s.recvfrom(9)
            s.sendto(b"reached", who)
"""


def go(ns, ip, kind="tcp"):
    return sh(sys.executable, "-c", CLIENT, ip, kind, ns=ns).strip()


def load(ranges):
    with tempfile.NamedTemporaryFile("w", suffix=".nft") as f:
        f.write(system.killswitch_rules(ranges))
        f.flush()
        sh("nft", "-f", f.name, ns=PC)


if os.geteuid():
    print("needs root: sudo python3 tests/test_killswitch.py")
    sys.exit(2)
server = None
try:
    for ns in (PHONE, PC, NET):
        sh("ip", "netns", "add", ns)
        sh("ip", "link", "set", "lo", "up", ns=ns)
    for a, b, dev_a, dev_b, net in ((PHONE, PC, "up0", "phone0", 1), (PC, NET, "up0", "pc0", 2)):
        sh("ip", "link", "add", dev_a, "netns", a, "type", "veth", "peer", "name", dev_b, "netns", b)
        for ns, dev, host in ((a, dev_a, 2), (b, dev_b, 1)):
            sh("ip", "addr", "add", f"10.0.{net}.{host}/24", "dev", dev, ns=ns)
            sh("ip", "addr", "add", f"fd00:{net}::{host}/64", "dev", dev, "nodad", ns=ns)
            sh("ip", "link", "set", dev, "up", ns=ns)
        sh("ip", "route", "add", "default", "via", f"10.0.{net}.1", ns=a)
        sh("ip", "-6", "route", "add", "default", "via", f"fd00:{net}::1", ns=a)
    sh("sysctl", "-qw", "net.ipv4.ip_forward=1", "net.ipv6.conf.all.forwarding=1", ns=PC)
    sh("ip", "route", "add", "10.0.1.0/24", "via", "10.0.2.2", ns=NET)
    sh("ip", "-6", "route", "add", "fd00:1::/64", "via", "fd00:2::2", ns=NET)
    for ip in (CLAUDE, OTHER, CLAUDE6):
        sh("ip", "addr", "add", ip, "dev", "lo", *(["nodad"] if ":" in ip else []), ns=NET)
    server = subprocess.Popen(["ip", "netns", "exec", NET, sys.executable, "-c", SERVER, CLAUDE, OTHER, CLAUDE6], stdout=subprocess.PIPE, text=True)
    server.stdout.readline()
    everything = [(ip, kind) for ip in (CLAUDE, CLAUDE6) for kind in ("tcp", "udp")]

    print("without the kill-switch (the network itself works)")
    for _ in range(5):                                 # IPv6 takes a moment to come up
        if go(PHONE, CLAUDE6) == "reached":
            break
    got = {(ns, *x): go(ns, *x) for ns in (PHONE, PC) for x in everything}
    ok(set(got.values()) == {"reached"}, "phone and computer reach Claude directly", got)
    print("with it, Throne closed")
    load(RANGES)
    for ns, who in ((PC, "the computer"), (PHONE, "a phone that goes out through it")):
        got = {x: go(ns, *x) for x in everything}
        ok(set(got.values()) == {"refused"}, f"{who}: Claude is refused at once, IPv4 and IPv6, TCP and QUIC", got)
        ok(go(ns, OTHER) == go(ns, OTHER, "udp") == "reached", f"{who}: everything else works")
    print("with it, through a tunnel")
    sh("ip", "tuntap", "add", "tun9", "mode", "tun", ns=PC)
    sh("ip", "link", "set", "tun9", "up", ns=PC)
    sh("ip", "route", "add", RANGES[0], "dev", "tun9", ns=PC)
    got = go(PHONE, CLAUDE), go(PHONE, CLAUDE, "udp")
    ok(got == ("silence", "silence"), "the phone's connection goes into the tunnel (nobody listens there in this test)", got)
    sh("ip", "link", "del", "tun9", ns=PC)
    ok(go(PHONE, CLAUDE) == "refused", "the tunnel is gone: refused again")
    print("loading")
    load(RANGES)
    rules = sh("nft", "list", "table", "inet", system.NFT_TABLE, ns=PC)
    ok(rules.count("tcp reset") == 4, "loading it twice changes nothing", rules)
    load(RANGES[:1])
    ok(go(PHONE, CLAUDE) == "refused" and go(PHONE, CLAUDE6) == "reached", "only the ranges it is given")
finally:
    if server:
        server.kill()
    for ns in (PHONE, PC, NET):
        subprocess.run(["ip", "netns", "del", ns], capture_output=True)
print(f"\n{len(failed)} FAILED: {failed}" if failed else "\nall good")
sys.exit(bool(failed))
