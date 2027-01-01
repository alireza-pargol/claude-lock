"""system.py for Windows: the same functions with the same results, so everything above stays shared.

sudo → one UAC prompt per action (winadmin) · /etc/hosts → the Windows hosts file · nftables → Windows
Firewall · SIGSTOP → suspend · systemd → scheduled tasks (winsvc) · NetworkManager → the IP Helper API."""
from __future__ import annotations

import errno
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

from . import config, system, winadmin, winapi, winproc

__all__ = [
    "CURL", "HOSTS", "HOSTS_NAME", "KS_LABEL", "KS_TOOL", "KS_BY", "run", "self_cmd", "pid_alive", "proc_state",
    "proc_cwd", "proc_started", "proc_signal", "lock_fd", "unlock_fd", "arm_cancel", "interrupt", "spawn", "sudo",
    "admin", "hosts_blocked", "hosts_block", "hosts_unblock", "claude_pids", "kill_claude", "notify", "open_url", "svc",
    "svc_active", "svc_enabled", "svc_register", "links", "iface_up", "vpn_ips", "phone_port", "no_conns_note", "default_iface",
    "bind_socket",
    "sockets_to", "link_up", "nm_connection", "nm_metrics", "nm_set_metric", "direct_sockets", "killswitch_apply",
    "killswitch_remove", "killswitch_active", "killswitch_current", "killswitch_there", "tunnel_ip", "make_cert", "find_throne", "throne_proxy", "child_env", "python",
    "powershell"]

NO_WINDOW = 0x08000000
SYS32 = winadmin.SYS32
HOSTS = winadmin.HOSTS
HOSTS_NAME = "the hosts file"
KS_LABEL = "Firewall kill-switch"
KS_TOOL = "Windows Firewall"
KS_BY = "Windows Firewall"
# Windows' own curl uses the system TLS stack, which would also ask the certificate's revocation server.
# That server is often unreachable behind a filter, and a check that fails for it is a false alarm.
CURL = [str(SYS32 / "curl.exe"), "--ssl-no-revoke"]
AUMID = "io.github.alirezapargol.ClaudeLock"

admin = winadmin.Admin()


# ---------- commands ----------
def run(cmd: list[str], timeout: float = 15, input: str | None = None, env=None) -> subprocess.CompletedProcess:
    """Like system.run, without a console window, and in short waits so Cancel gets through."""
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=env,
                             creationflags=NO_WINDOW)
    except (FileNotFoundError, NotADirectoryError):
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not found")
    except OSError as e:
        return subprocess.CompletedProcess(cmd, 126, "", f"{cmd[0]}: {e.strerror or e}")
    end = time.monotonic() + timeout
    try:
        while True:
            try:
                out, err = p.communicate(input, timeout=max(0.01, min(0.25, end - time.monotonic())))
                return subprocess.CompletedProcess(cmd, p.returncode, out, err)
            except subprocess.TimeoutExpired:
                input = None                           # already on its way
                if time.monotonic() >= end:
                    return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]}: timed out")
    finally:
        if p.poll() is None:
            p.kill()
            try:
                p.communicate(timeout=2)
            except (subprocess.TimeoutExpired, ValueError):
                pass


def python(window: bool = False) -> str:
    """This install's python.exe (or the one without a console)."""
    p = Path(sys.executable).with_name("pythonw.exe" if window else "python.exe")
    return str(p if p.exists() else sys.executable)


def self_cmd() -> list[str]:
    return [python(), "-I", "-m", "claudelock.cli"]


def child_env() -> dict:
    """The environment for programs we open for the user: without our own marks, and without the ones that
    make Claude think it runs inside another Claude."""
    drop = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_CHILD_SESSION")
    return {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_LOCK_") and k.upper() not in drop}


def powershell(script: str) -> list[str]:
    import base64
    return [str(SYS32 / r"WindowsPowerShell\v1.0\powershell.exe"), "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
            "Bypass", "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode()]


def spawn(cmd: list[str], log, new_session: bool = True) -> None:
    env = dict(os.environ)
    if not env.get("CLAUDE_LOCK_HWND"):                # the permission prompt belongs to the window that asked
        env["CLAUDE_LOCK_HWND"] = str(winapi.user32.GetForegroundWindow() or 0)
    winapi.user32.AllowSetForegroundWindow(0xFFFFFFFF)
    winproc.popen_detached(cmd, flags=NO_WINDOW | 0x200, stdout=log, stderr=log, env=env)


# ---------- processes and locks ----------
def pid_alive(pid: int, proc_start: str | None = None) -> bool:
    return bool(pid) and winproc.same_process(int(pid), proc_start)


def proc_state(pid: int) -> str:
    return winproc.state(pid)


def proc_cwd(pid: int) -> str:
    try:
        return psutil.Process(pid).cwd().rstrip("\\")
    except winproc.GONE:
        return ""


def proc_started(pid: int) -> float:
    try:
        return psutil.Process(pid).create_time()
    except winproc.GONE:
        return 0


def proc_signal(pid: int, what: str) -> None:
    """There is no polite signal for a console program here, so term already ends it (and its children)."""
    if what == "stop":
        winproc.suspend(pid)
    elif what == "cont":
        winproc.resume(pid)
    else:
        winproc.end_tree(pid, set(system.claude_pids()))


def lock_fd(fd: int) -> None:
    import msvcrt
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError as e:
        raise BlockingIOError(e.errno, "locked") from e


def unlock_fd(fd: int) -> None:
    import msvcrt
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


def _cancel_name(pid: int) -> str:
    return rf"Local\claude-lock-cancel-{pid}"


_armed = {"on": False}


def arm_cancel(handler) -> None:
    """Windows has no SIGTERM to send: a named event stands in for it, and a thread turns it into one."""
    import _thread
    import signal
    signal.signal(signal.SIGTERM, handler)
    if _armed["on"]:
        return
    ev = winapi.CreateEventW(None, False, False, _cancel_name(os.getpid()))
    if not ev:
        return
    _armed["on"] = True

    def wait():
        while winapi.WaitForSingleObject(ev, 0xFFFFFFFF) == 0:
            _thread.interrupt_main(signal.SIGTERM)     # does nothing while the handler is SIG_IGN
    threading.Thread(target=wait, daemon=True).start()


def interrupt(pid: int) -> bool:
    ev = winapi.OpenEventW(0x0002, False, _cancel_name(pid))
    if not ev:
        return False
    try:
        return bool(winapi.SetEvent(ev))
    finally:
        winapi.CloseHandle(ev)


# ---------- administrator rights ----------
def sudo(cmd: list[str], input: str | None = None, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(cmd, 1, "", "there is no sudo on Windows")


def _admin(what: str, verb: str, *args) -> None:
    ok, msg = system.admin.call(verb, *args)
    if not ok:
        raise system.OpError(f"{what} failed: {msg}")


# ---------- hosts file ----------
def hosts_blocked() -> bool:
    try:
        return winadmin.BEGIN in system.HOSTS.read_bytes()
    except OSError:
        return False


def hosts_block(names: list[str], state_dir: Path) -> None:
    if system.hosts_blocked():
        return
    if system.HOSTS.exists():
        (state_dir / "hosts.before-lock").write_bytes(system.HOSTS.read_bytes())
    _admin("Blocking direct Claude access in the hosts file", "hosts_block", list(names))
    system.run([str(SYS32 / "ipconfig.exe"), "/flushdns"], 10)


def hosts_unblock() -> None:
    if not system.hosts_blocked():
        return
    _admin("Removing the block from the hosts file", "hosts_unblock")
    system.run([str(SYS32 / "ipconfig.exe"), "/flushdns"], 10)


# ---------- Claude processes ----------
def claude_pids() -> list[int]:
    from . import sessions
    found = []
    try:
        for f in sessions.SESSIONS_DIR.glob("*.json"):
            if f.stem.isdigit():
                found.append((int(f.stem), sessions._meta(int(f.stem)).get("procStart")))
    except OSError:
        pass
    return winproc.claude_pids(found)


def kill_claude() -> int:
    from . import sessions
    return sessions.kill()


# ---------- notifications ----------
_TOAST = r"""
$ErrorActionPreference = 'Stop'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml('<toast><visual><binding template="ToastGeneric"><text/><text/></binding></visual></toast>')
$t = $x.GetElementsByTagName('text')
$t.Item(0).InnerText = $env:CL_TITLE
$t.Item(1).InnerText = $env:CL_BODY
if ($env:CL_URGENT -eq '1') { $x.DocumentElement.SetAttribute('duration', 'long') }
$id = $env:CL_AUMID
if (-not (Test-Path "HKCU:\Software\Classes\AppUserModelId\$id")) {
  $id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe' }
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show(
  (New-Object Windows.UI.Notifications.ToastNotification $x))
"""


def open_url(url: str) -> None:
    if url.startswith("https://"):
        try:
            os.startfile(url)
        except OSError:
            pass


def notify(title: str, body: str, urgent: bool = True) -> None:
    """A Windows notification. Never waited for: the watchdog freezes first, whatever this does."""
    env = dict(os.environ, CL_TITLE=title, CL_BODY=body, CL_URGENT="1" if urgent else "0", CL_AUMID=AUMID)
    try:
        subprocess.Popen(system.powershell(_TOAST), env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=NO_WINDOW)
    except OSError:
        pass


# ---------- services ----------
def svc(*args: str) -> subprocess.CompletedProcess:
    from . import winsvc
    return winsvc.svc(*args)


def svc_active(name: str) -> bool:
    from . import winsvc
    return winsvc.active(name)


def svc_enabled(name: str) -> bool:
    from . import winsvc
    return winsvc.enabled(name)


def svc_register(name: str) -> bool:
    """Point an existing task at this install; True when that changed it."""
    from . import winsvc
    return winsvc.refresh(name)


# ---------- network ----------
def _cards() -> list[winapi.Adapter]:
    """Real network cards only: no virtual switches, VPN adapters or Wi-Fi Direct ghosts."""
    return sorted((a for a in winapi.adapters() if a.hardware and a.connector and a.type in (6, 71)
                   and a.phys != 10), key=lambda a: (not a.up, a.index))


def _ipv4() -> dict[str, str]:
    return {name: next((a.address for a in addrs if a.family == socket.AF_INET
                        and not a.address.startswith("169.254.")), "")
            for name, addrs in psutil.net_if_addrs().items()}


def links() -> list[system.Link]:
    ips, res = _ipv4(), []
    for a in _cards():
        wifi, ip = a.type == 71, ips.get(a.alias, "")
        up = a.up and bool(ip)
        ssid, sig = winapi.wifi_now(a.guid) if wifi and up else ("", None)
        res.append(system.Link(a.alias, "wifi" if wifi else "ethernet", up, ip, (ssid or a.alias) if up else "", sig))
    return res


def iface_up(iface: str) -> bool:
    return any(a.alias == iface and a.up for a in winapi.adapters()) and bool(_ipv4().get(iface))


def vpn_ips() -> list[str]:
    return [ip for name, ip in _ipv4().items()
            if ip and name.lower().startswith(("tailscale", "zerotier", "zt", "wg", "wireguard"))]


def default_iface() -> str | None:
    names = {a.index: a.alias for a in _cards()}
    return next((names[i] for _m, i in winapi.default_routes() if i in names), None)


def bind_socket(s: socket.socket, iface: str) -> None:
    """This connection leaves over that network card, past any tunnel."""
    i = next((a.index for a in _cards() if a.alias == iface), 0)
    if not i:
        raise OSError("no such network card")
    s.setsockopt(socket.IPPROTO_IP, 31, socket.htonl(i).to_bytes(4, sys.byteorder))      # IP_UNICAST_IF, in network order


def _tcp() -> list:
    try:
        return psutil.net_connections("tcp")
    except winproc.GONE:
        return []


def sockets_to(ips: set[str]) -> dict[str, int]:
    """Live TCP connections to these IPs per network card. (Windows does not tell who a UDP socket talks to.)"""
    if not ips:
        return {}
    by_ip = {a.address.split("%")[0]: name for name, addrs in psutil.net_if_addrs().items() for a in addrs
             if a.family in (socket.AF_INET, socket.AF_INET6)}
    counts: dict[str, int] = {}
    for c in _tcp():
        if c.raddr and c.raddr.ip in ips and c.status in (psutil.CONN_ESTABLISHED, psutil.CONN_SYN_SENT):
            dev = by_ip.get(c.laddr.ip.split("%")[0], "")
            counts[dev] = counts.get(dev, 0) + 1
    return counts


def no_conns_note(profile) -> str:
    udp = profile and profile.type.lower().removeprefix("xray").startswith(("hysteria", "tuic", "wireguard", "juicity"))
    return f" ({profile.proto} runs over UDP, which Windows does not list per server)" if udp else ""


def direct_sockets(ranges: list[str]) -> int:
    mine = _through()                                  # the phone's, on their way into Throne's tunnel: not direct
    return sum(1 for c in _tcp() if c.raddr and c.status == psutil.CONN_ESTABLISHED and not (mine and c.laddr.ip == mine)
               and system._in_ranges(c.raddr.ip, ranges))


def _card(iface: str) -> winapi.Adapter | None:
    return next((a for a in _cards() if a.alias == iface), None)


def link_up(iface: str) -> bool:
    """Bring a dropped link back: join a saved Wi-Fi network in range, or renew the cable's address."""
    card = _card(iface)
    if not card:
        return False
    end = time.monotonic() + 40
    if card.type == 71:
        for name in winapi.wifi_profiles(card.guid)[:6]:
            r = system.run([str(SYS32 / "netsh.exe"), "wlan", "connect", f"name={name}", f"interface={iface}"], 10)
            stop = min(end, time.monotonic() + (8 if r.returncode == 0 else 0))
            while time.monotonic() < stop:
                if system.iface_up(iface):
                    return True
                time.sleep(0.5)
            if time.monotonic() >= end:
                break
    elif card.up:
        system.run([str(SYS32 / "ipconfig.exe"), "/renew", iface], 30)
    return system.iface_up(iface)


# ---------- default route for "the rest" ----------
def nm_connection(iface: str) -> str:
    return iface if _card(iface) else ""


def nm_metrics(conn: str) -> tuple[str, str]:
    """The card's metrics; "-1" when Windows picks them, "" when it has no IPv6."""
    card, res = _card(conn), []
    for v6 in (False, True):
        m = winapi.ip_metric(card.index, v6) if card else None
        res.append("" if m is None else "-1" if m[0] else str(m[1]))
    return res[0], res[1]


def nm_set_metric(conn: str, iface: str, v4: str, v6: str) -> None:
    card = _card(iface)
    if not card:
        raise system.OpError(f"{iface} is not there")
    have = system.nm_metrics(conn)
    want = tuple("" if h == "" or h == w else w for h, w in zip(have, (v4, v6)))
    if any(want):
        _admin("Changing the network metric", "metric", card.index, *want)


# ---------- phone access ----------
def phone_port(port: int, on: bool) -> str:
    """Let the phone through Windows Firewall, from private networks only."""
    text = winadmin.rule_text(winadmin.PHONE_RULE)
    if on == bool(text) and (not on or re.search(rf"\b{port}\b", text)):
        return ""
    ok, msg = system.admin.call("phone_open", port) if on else system.admin.call("phone_close")
    if ok:
        return ""
    return (f". Windows Firewall may still block the phone: {msg}" if on else
            f". Its firewall rule could not be removed: {msg}")


# ---------- kill-switch ----------
def _nets(texts: list[str]) -> set:
    """Firewall addresses as networks: Windows writes a mask, a range or a prefix."""
    import ipaddress
    res = []
    for t in texts:
        try:
            if "-" in t:
                res += ipaddress.summarize_address_range(*map(ipaddress.ip_address, t.split("-")))
            else:
                res.append(ipaddress.ip_network(t, strict=False))
        except (ValueError, TypeError):
            continue
    return {n for v in (4, 6) for n in ipaddress.collapse_addresses([x for x in res if x.version == v])}


def _through() -> str:
    """The address the phone's traffic may leave from; set when the phone was let out through this computer."""
    import ipaddress
    try:
        return str(ipaddress.IPv4Address(config.load().phone_through))
    except ValueError:                                 # none
        return ""


def tunnel_ip() -> str:
    return winadmin.tunnel_ip()


def killswitch_there() -> bool:
    return bool(winadmin.rules(winadmin.KS_RULE))


def killswitch_current(ranges: list[str]) -> bool:
    """The rules in Windows Firewall are the ones this version writes: every range, blocked for every program, from every
    address but the one in Throne's tunnel, if the phone goes out through it."""
    through = _through()
    want, blocked = _nets(ranges), set()
    here = _nets(winadmin.all_but(through)) if through else set()
    seen_pass = False
    for r in winadmin.rules(winadmin.KS_RULE):
        if r.get("Action") != ["Block"] or r.get("Active") != ["TRUE"] or r.get("Dir") != ["Out"] or \
                {"App", "Svc", "Protocol", "IF", "IFType", "LUAuth", "Profile"} & set(r):       # narrower than it should be
            continue
        local = _nets(r.get("LA4", []) + r.get("LA6", []))
        if local and local != here:
            continue
        seen_pass |= bool(local)
        blocked |= _nets(r.get("RA4", []) + r.get("RA6", []))
    if seen_pass != bool(through and any(n.version == 4 for n in want)):
        return False
    return bool(want) and all(any(w.version == h.version and w.subnet_of(h) for h in blocked) for w in want)


def killswitch_apply(ranges: list[str], interactive: bool = True) -> bool:
    """Windows Firewall rules that block Anthropic's ranges. Windows keeps them across restarts."""
    if system.killswitch_current(ranges) and system.killswitch_active(ranges) is not False:
        return True
    if not interactive and not system.admin.ready():
        return False
    _admin("Adding the firewall kill-switch", "ks_apply", list(ranges), _through())
    if system.killswitch_active(ranges) is False:
        raise system.OpError("The kill-switch rule is in place, but Windows Firewall does not enforce it. "
                             "Turn Windows Firewall on (Windows Security → Firewall), then try again")
    return True


def killswitch_remove() -> None:
    if killswitch_there():
        _admin("Removing the firewall kill-switch", "ks_remove")


def _outside() -> str:
    """An address of this computer that is not in a tunnel."""
    own = [x.ip for x in system.links() if x.connected and x.ip]
    not_it = {_through(), winadmin.tunnel_ip(), *vpn_ips()}
    return next((i for i in own + list(_ipv4().values()) if i and i not in not_it and not i.startswith("127.")), "")


def killswitch_active(ranges: list[str]) -> bool | None:
    """Live proof without rights: the firewall refuses a direct connection at once (WSAEACCES). Anything
    that gets past it, even to a dead end, means the rule is not at work. None: no network to try on."""
    ip = system._probe_ip(ranges)
    if not ip:
        return None
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.5)
    try:
        if _through():                                 # from the tunnel's address it may pass: try from the network card's
            if not (me := _outside()):
                return None
            s.bind((me, 0))
        s.connect((ip, 443))
        return False
    except OSError as e:
        code = getattr(e, "winerror", None) or e.errno
        if code in (10013, errno.EACCES):
            return True
        if code in (10049, 10050, 10051, 10065, errno.ENETUNREACH, errno.EHOSTUNREACH):
            return None
        return False
    finally:
        s.close()


# ---------- API certificate ----------
def make_cert(cert: Path, key: Path) -> None:
    """The same self-signed P-256 certificate openssl makes on Linux."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "claude-lock")])
    now = datetime.datetime.now(datetime.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
         .not_valid_after(now + datetime.timedelta(days=3650))
         .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True).sign(k, hashes.SHA256()))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))


# ---------- Throne ----------
def find_throne(configured: str = ""):
    from . import winthrone
    return winthrone.find(configured)


def throne_proxy(db: Path) -> str | None:
    from . import winthrone
    return winthrone.proxy_url(db)
