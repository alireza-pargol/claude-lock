"""Administrator work on Windows: one permission prompt (UAC) per action, for a short list of fixed jobs.

There is no cached sudo on Windows, so a small helper process is started elevated. It connects back to
the action that asked for it over a private pipe, does only the jobs in VERBS below, and ends with that
action. It takes no commands, no paths and no scripts from the pipe."""
from __future__ import annotations

import ctypes
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from ctypes import wintypes as W
from multiprocessing.connection import Client, Listener
from pathlib import Path

NO_WINDOW = 0x08000000
SYS32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
HOSTS = SYS32 / r"drivers\etc\hosts"
BEGIN = b"# BEGIN claude-lock (direct access to Claude blocked; only via Throne proxy)"
END = b"# END claude-lock"
KS_RULE = "Claude Lock kill-switch"
PHONE_RULE = "Claude Lock phone access"
RULES_KEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"
PHONE_FROM = "LocalSubnet,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10"    # home, VPNs, Tailscale


class AdminError(RuntimeError):
    pass


# ---------- hosts file, byte for byte ----------
def hosts_with(raw: bytes, names: list[str]) -> bytes:
    if BEGIN in raw:
        return raw
    for n in names:
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", n):
            raise AdminError(f"not a host name: {n!r}")
    nl = b"\r\n" if b"\r\n" in raw or b"\n" not in raw else b"\n"
    block = [BEGIN] + [ln.encode() for h in names for ln in (f"0.0.0.0 {h}", f":: {h}")] + [END]
    return raw + nl + nl.join(block) + nl


def hosts_without(raw: bytes) -> bytes:
    """Exactly the file from before the block, whatever its line ends and encoding."""
    return re.sub(rb"\r?\n?" + re.escape(BEGIN) + rb".*?" + re.escape(END) + rb"\r?\n?", b"", raw, flags=re.S)


def _write_hosts(new: bytes) -> None:
    old = HOSTS.read_bytes()
    if new == old:
        return
    ro = not os.access(HOSTS, os.W_OK)
    try:
        if ro:
            os.chmod(HOSTS, 0o600)
        with open(HOSTS, "r+b") as f:                 # in place: keeps the file's own permissions
            f.write(new)
            f.truncate()
            f.flush()
            os.fsync(f.fileno())
        if HOSTS.read_bytes() != new:
            raise AdminError("the hosts file did not keep the change (an antivirus may protect it)")
    except PermissionError:
        raise AdminError("Windows refused to change the hosts file (an antivirus may protect it)")
    finally:
        if ro:
            os.chmod(HOSTS, 0o400)


def hosts_block(names: list[str]) -> str:
    _write_hosts(hosts_with(HOSTS.read_bytes() if HOSTS.exists() else _new_hosts(), names))
    return ""


def _new_hosts() -> bytes:
    HOSTS.write_bytes(b"")
    return b""


def hosts_unblock() -> str:
    if HOSTS.exists():
        _write_hosts(hosts_without(HOSTS.read_bytes()))
    return ""


# ---------- Windows Firewall, adapter metric ----------
def _netsh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(SYS32 / "netsh.exe"), *args], capture_output=True, text=True, encoding="oem",
                          errors="replace", timeout=40, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)


def _netsh_ok(*args: str) -> None:
    r = _netsh(*args)
    if r.returncode:
        raise AdminError((r.stdout + r.stderr).strip().splitlines()[0] if (r.stdout + r.stderr).strip() else "netsh failed")


def rule_text(name: str) -> str:
    """The firewall rule as netsh prints it, or "" when there is none. Needs no rights."""
    r = _netsh("advfirewall", "firewall", "show", "rule", f"name={name}", "verbose")
    return r.stdout if r.returncode == 0 else ""


def rules(name: str) -> list[dict]:
    """The firewall rules of that name as Windows stores them: the same words in every language. Needs no rights.
    {"Action": ["Block"], "RA4": ["160.79.104.0/255.255.254.0"], "LA4": […], …}"""
    import winreg
    res = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, RULES_KEY) as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                try:
                    text = str(winreg.EnumValue(k, i)[1])
                except OSError:                        # one was removed meanwhile
                    break
                if f"|Name={name}|" not in text:
                    continue
                r: dict = {}
                for part in text.split("|"):
                    word, eq, v = part.partition("=")
                    if eq:
                        r.setdefault(word, []).append(v)
                res.append(r)
    except OSError:
        pass
    return res


def all_but(ip: str) -> list[str]:
    """Every IPv4 address except this one, as the ranges Windows Firewall takes."""
    n = int(ipaddress.IPv4Address(ip))
    if not 0 < n < 2 ** 32 - 1:
        raise AdminError(f"not an address of this computer: {ip}")
    a = ipaddress.IPv4Address
    return [f"{a(0)}-{a(n - 1)}", f"{a(n + 1)}-{a(2 ** 32 - 1)}"]


def tunnel_ip() -> str:
    """This computer's address inside Throne's tunnel, or "" while TUN mode is off. Only the adapter Throne makes, never
    a network card: what leaves from this address leaves through Throne."""
    import socket

    import psutil

    from . import winapi
    names = {a.alias for a in winapi.adapters() if a.up and not a.hardware and a.alias.lower().startswith("throne-tun")}
    for name, addrs in psutil.net_if_addrs().items():
        for x in addrs if name in names else ():
            if x.family == socket.AF_INET and ipaddress.ip_address(x.address).is_private and not x.address.startswith("169.254."):
                return x.address
    return ""


def may_pass(ip: str) -> bool:
    """A private address, and no other adapter has it. (Throne may be closed right now: then nobody has it.)"""
    import psutil
    try:
        if not ipaddress.IPv4Address(ip).is_private or ip.startswith("127."):
            return False
    except ValueError:
        return False
    return ip == tunnel_ip() or not any(x.address == ip for addrs in psutil.net_if_addrs().values() for x in addrs)


def ks_apply(ranges: list[str], through: str = "") -> str:
    """Block these ranges. With `through`, the address of Throne's tunnel, what leaves from that address may pass: a phone's
    traffic that Tailscale passes on. When Throne closes, the address is gone and the same traffic is blocked."""
    nets = [ipaddress.ip_network(r, strict=False) for r in ranges]
    if not nets:
        raise AdminError("no address ranges to block")
    if through and not may_pass(through):
        raise AdminError(f"{through} is not the address of Throne's tunnel")
    v4, v6 = [str(n) for n in nets if n.version == 4], [str(n) for n in nets if n.version == 6]
    # a rule with IPv4 addresses on one side never matches IPv6: those get a rule of their own
    jobs = [(v4, all_but(through)), (v6, [])] if through else [(v4 + v6, [])]
    _netsh("advfirewall", "firewall", "delete", "rule", f"name={KS_RULE}")
    for to, here in jobs:
        if to:
            _netsh_ok("advfirewall", "firewall", "add", "rule", f"name={KS_RULE}", "dir=out", "action=block", "enable=yes",
                      "profile=any", f"remoteip={','.join(to)}", *([f"localip={','.join(here)}"] if here else []),
                      "description=Blocks direct connections to Anthropic. Added by Claude Lock; turn it off there.")
    return ""


def ks_remove() -> str:
    if rule_text(KS_RULE):
        _netsh_ok("advfirewall", "firewall", "delete", "rule", f"name={KS_RULE}")
    return ""


def phone_open(port: int) -> str:
    if not 1 <= int(port) <= 65535:
        raise AdminError("bad port")
    _netsh("advfirewall", "firewall", "delete", "rule", f"name={PHONE_RULE}")
    _netsh_ok("advfirewall", "firewall", "add", "rule", f"name={PHONE_RULE}", "dir=in", "action=allow", "enable=yes",
              "profile=any", "protocol=TCP", f"localport={int(port)}", f"remoteip={PHONE_FROM}",
              "description=Lets the Claude Lock phone app reach this computer from private networks.")
    return ""


def phone_close() -> str:
    if rule_text(PHONE_RULE):
        _netsh_ok("advfirewall", "firewall", "delete", "rule", f"name={PHONE_RULE}")
    return ""


def metric(index: int, v4: str, v6: str) -> str:
    """Set an adapter's metric; "-1" gives it back to Windows (automatic)."""
    for fam, v in (("ipv4", v4), ("ipv6", v6)):
        if v == "":
            continue
        n = int(v)
        if not -1 <= n <= 9999:
            raise AdminError("bad metric")
        _netsh_ok("interface", fam, "set", "interface", str(int(index)), "metric=" + ("automatic" if n < 0 else str(n)))
    return ""


# ---------- Throne, when it runs as administrator ----------
_stopped: list[tuple[str, list[str]]] = []


def throne_stop() -> str:
    from . import winproc
    _stopped[:] = winproc.throne_commands()            # first: a Throne that quits must come back
    winproc.throne_stop()
    return ""


def throne_start() -> str:
    """Start again exactly the Throne this helper stopped, nothing else."""
    from . import winproc
    if not _stopped:
        raise AdminError("Throne was not stopped by this helper")
    exe, args = _stopped[0]
    _stopped.clear()
    winproc.throne_start(exe, args)
    return ""


def ping() -> str:
    return "ok"


VERBS = {f.__name__: f for f in (hosts_block, hosts_unblock, ks_apply, ks_remove, phone_open, phone_close, metric,
                                 throne_stop, throne_start, ping)}


def run_verb(verb: str, args: list) -> tuple[bool, str]:
    fn = VERBS.get(verb)
    if not fn:
        return False, f"unknown job {verb!r}"
    try:
        return True, fn(*args)
    except (AdminError, OSError, ValueError, TypeError, subprocess.SubprocessError) as e:
        return False, str(e) or type(e).__name__


# ---------- client: the action that needs the rights ----------
class Admin:
    """Starts the helper on first use and keeps it for the rest of this action."""

    def __init__(self):
        self.conn = None
        self.seq = 0
        self.lock = threading.Lock()

    def ready(self) -> bool:
        from .winapi import elevated
        return self.conn is not None or elevated()

    def call(self, verb: str, *args) -> tuple[bool, str]:
        from .winapi import elevated
        if elevated():                                 # already an administrator: do it right here
            return run_verb(verb, list(args))
        with self.lock:
            if self.conn is None:
                err = self._start()
                if err:
                    return False, err
            try:
                self.seq += 1                          # JSON, not pickle: the helper must not run what it is sent
                self.conn.send_bytes(json.dumps([self.seq, verb, list(args)]).encode())
                while True:
                    while not self.conn.poll(0.2):     # short waits, so Cancel gets through
                        pass
                    n, ok, msg = json.loads(self.conn.recv_bytes(65536))
                    if n == self.seq:                  # an older number: the answer to a cancelled job
                        return ok, msg
            except (EOFError, OSError) as e:
                self.close()
                return False, f"the administrator helper stopped ({e or 'closed'})"

    def _start(self) -> str:
        if os.environ.get("CLAUDE_LOCK_NOPROMPT"):     # phone API and services: nobody may be at the screen
            return ("this needs administrator rights: do it on the computer, in Claude Lock, "
                    "where Windows can ask you")
        if os.environ.get("SSH_CONNECTION"):
            return "this needs administrator rights, and Windows cannot ask for them over SSH: use an administrator account"
        from . import winapi
        name = rf"\\.\pipe\claude-lock-{secrets.token_hex(16)}"
        key = secrets.token_bytes(32)
        got: dict = {}

        def accept():
            try:
                got["conn"] = listener.accept()
            except Exception as e:                      # noqa: BLE001  (closed, wrong key, broken pipe)
                got["err"] = e

        def ask():
            hwnd = int(os.environ.get("CLAUDE_LOCK_HWND") or 0) or winapi.user32.GetForegroundWindow() or 0
            pyw = Path(sys.executable).with_name("pythonw.exe")
            exe = str(pyw if pyw.exists() else sys.executable)
            winapi.user32.AllowSetForegroundWindow(0xFFFFFFFF)
            got["ask"] = winapi.run_as_admin(
                exe, f"-I -m claudelock.winadmin {name} {os.getpid()} {key.hex()}", hwnd)

        listener = Listener(name, "AF_PIPE", authkey=key)
        try:
            for fn in (accept, ask):
                threading.Thread(target=fn, daemon=True).start()
            deadline = time.monotonic() + 180
            while "conn" not in got:
                if got.get("ask"):
                    return ("you said No to the Windows administrator prompt" if got["ask"] == 1223
                            else f"Windows could not start the administrator helper (error {got['ask']})")
                if "ask" in got and "asked" not in got:          # answered Yes: it must report soon
                    got["asked"] = True
                    deadline = time.monotonic() + 30
                if "err" in got or time.monotonic() > deadline:
                    return "the administrator helper did not answer" + (f" ({got['err']})" if "err" in got else "")
                time.sleep(0.05)
            self.conn = got["conn"]
            return ""
        finally:
            listener.close()

    def close(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            except OSError:
                pass
            self.conn = None


# ---------- the elevated side ----------
def _server_pid(conn) -> int:
    pid = W.ULONG()
    ok = ctypes.windll.kernel32.GetNamedPipeServerProcessId(W.HANDLE(conn.fileno()), ctypes.byref(pid))
    return pid.value if ok else 0


def main(argv: list[str]) -> int:
    pipe, parent, key = argv
    conn = Client(pipe, "AF_PIPE", authkey=bytes.fromhex(key))
    if _server_pid(conn) != int(parent):               # someone else took over the pipe's name
        return 1
    try:
        while True:
            n, verb, args = json.loads(conn.recv_bytes(1 << 20))
            conn.send_bytes(json.dumps([n, *run_verb(str(verb), list(args))]).encode())
    except (EOFError, OSError, ValueError):
        pass
    if _stopped:                                       # the action died while Throne was down
        run_verb("throne_start", [])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
