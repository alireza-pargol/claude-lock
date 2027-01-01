"""Talking to the OS: commands, sudo, /etc/hosts, Claude settings, processes, network."""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import files

WINDOWS = os.name == "nt"
HOME = Path.home()
HOSTS = Path("/etc/hosts")
CURL = ["curl"]
# how the UIs name things on this system
HOSTS_NAME = "/etc/hosts"
KS_LABEL = "Kernel kill-switch"
KS_TOOL = "nftables"
KS_BY = "the kernel"
HOSTS_BEGIN = "# BEGIN claude-lock (direct access to Claude blocked; only via Throne proxy)"
HOSTS_END = "# END claude-lock"
ASKPASS = Path(__file__).with_name("askpass.py")


class OpError(RuntimeError):
    """An operation failed; the message is meant for the user."""


def run(cmd: list[str], timeout: float = 15, input: str | None = None, env=None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, input=input, env=env)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]}: timed out")


def out(cmd: list[str], timeout: float = 15) -> str:
    return run(cmd, timeout).stdout.strip()


def self_cmd() -> list[str]:
    """The command that runs this very install, whatever PATH says."""
    mine = Path(sys.executable).with_name("claude-lock")
    return [str(mine) if mine.exists() else (shutil.which("claude-lock") or str(HOME / ".local/bin/claude-lock"))]


# ---------- processes and locks ----------
def pid_alive(pid: int) -> bool:
    return bool(pid) and os.path.exists(f"/proc/{pid}")


def proc_state(pid: int) -> str:
    """One letter as in /proc/PID/stat; "T" is stopped (frozen). Empty when the process is gone."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return ""


def proc_cwd(pid: int) -> str:
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""


def proc_started(pid: int) -> float:
    try:
        return os.stat(f"/proc/{pid}").st_mtime
    except OSError:
        return 0


def lock_fd(fd: int) -> None:
    """Take the file lock or raise BlockingIOError at once. The kernel drops it if we die."""
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock_fd(fd: int) -> None:
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_UN)


def arm_cancel(handler) -> None:
    """From now on interrupt(our pid) raises in this process: handler runs in the main thread."""
    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)          # closing the terminal must not cut it short


def interrupt(pid: int) -> bool:
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def spawn(cmd: list[str], log, new_session: bool = True) -> None:
    """Start our own background process; it outlives the window that asked for it."""
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=new_session,
                     close_fds=True)


# ---------- root ----------
def sudo(cmd: list[str], input: str | None = None, timeout: float = 120) -> subprocess.CompletedProcess:
    """Run cmd as root: cached sudo, else a terminal prompt, else a graphical password dialog."""
    r = run(["sudo", "-n", *cmd], timeout, input)
    if r.returncode == 0 or "password" not in r.stderr.lower():
        return r
    if os.environ.get("CLAUDE_LOCK_NOPROMPT"):      # the phone API: never pop a dialog on an unattended screen
        return subprocess.CompletedProcess(cmd, 1, "", "this needs your sudo password on the computer "
                                                       "(run it there once, or 'sudo -v' in a terminal)")
    if sys.stdin.isatty() and not os.environ.get("CLAUDE_LOCK_GUI") and not os.environ.get("CLAUDE_LOCK_TUI"):
        try:
            p = subprocess.run(["sudo", *cmd], input=input, text=True, timeout=timeout,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return p
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(cmd, 124, "", "sudo timed out")
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return subprocess.CompletedProcess(cmd, 1, "", "sudo needs a password: run 'sudo -v' first")
    env = dict(os.environ, SUDO_ASKPASS=_askpass_program())
    return run(["sudo", "-A", *cmd], timeout, input, env)


def _askpass_program() -> str:
    os.chmod(ASKPASS, 0o755)
    return str(ASKPASS)


def sudo_ok(cmd: list[str], what: str, input: str | None = None) -> None:
    r = sudo(cmd, input)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise OpError(f"{what} failed: {msg[-1] if msg else 'sudo was refused'}")


# ---------- /etc/hosts ----------
def hosts_blocked() -> bool:
    try:
        return HOSTS_BEGIN in files.read_text(HOSTS)
    except OSError:
        return False


def hosts_block(names: list[str], state_dir: Path) -> None:
    text = HOSTS.read_text()
    if HOSTS_BEGIN in text:
        return
    backup = state_dir / "hosts.before-lock"          # replaced, not rewritten: the first version left it to root
    tmp = backup.with_suffix(".tmp")
    tmp.write_text(text)
    files.replace(tmp, backup)
    block = [HOSTS_BEGIN] + [ln for h in names for ln in (f"0.0.0.0 {h}", f":: {h}")] + [HOSTS_END]
    new = text.rstrip("\n") + "\n\n" + "\n".join(block) + "\n"
    sudo_ok(["tee", str(HOSTS)], f"Blocking direct Claude access in {HOSTS_NAME}", new)


def hosts_unblock() -> None:
    text = HOSTS.read_text()
    if HOSTS_BEGIN not in text:
        return
    new = re.sub(r"\n*" + re.escape(HOSTS_BEGIN) + r".*?" + re.escape(HOSTS_END) + r"\n?", "\n",
                 text, flags=re.S).rstrip("\n") + "\n"
    sudo_ok(["tee", str(HOSTS)], "Removing the /etc/hosts block", new)


# ---------- Claude settings (proxy env) ----------
PROXY_KEYS = ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")


def settings_proxy(path: Path) -> str | None:
    try:
        return json.loads(files.read_text(path)).get("env", {}).get("HTTPS_PROXY")
    except (OSError, ValueError):
        return None


def settings_env(path: Path, add: bool, proxy: str = "", no_proxy: str = "") -> None:
    d = json.loads(files.read_text(path)) if path.exists() else {}
    env = d.setdefault("env", {})
    if add:
        env.update(HTTPS_PROXY=proxy, HTTP_PROXY=proxy, NO_PROXY=no_proxy)
    else:
        for k in PROXY_KEYS:
            env.pop(k, None)
        if not env:
            d.pop("env")
    tmp = path.with_suffix(".tmp")
    files.write_text(tmp, json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    files.replace(tmp, path)


# ---------- Claude processes ----------
def claude_pids() -> list[int]:
    pids = []
    me = os.getpid()
    for p in Path("/proc").iterdir():
        if not p.name.isdigit() or int(p.name) == me:
            continue
        try:
            exe = os.readlink(p / "exe")
        except OSError:
            continue
        if exe.startswith(str(HOME / ".local/share/claude/versions/")) or \
           re.search(r"/anthropic\.claude-code-[^/]*/resources/native-binary/claude$", exe):
            pids.append(int(p.name))
    return pids


def claude_sessions() -> list[dict]:
    res = []
    for pid in claude_pids():
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            cwd = "?"
        try:
            start = os.stat(f"/proc/{pid}").st_mtime
        except OSError:
            start = 0
        res.append({"pid": pid, "cwd": cwd.replace(str(HOME), "~", 1), "since": start})
    return res


def kill_claude() -> int:
    pids = claude_pids()
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    if pids:
        time.sleep(2)
        for pid in claude_pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    return len(pids)


def open_url(url: str) -> None:
    """In the browser of the person at the screen; nothing happens without one (the address is also in the text)."""
    env = {**os.environ, **desktop_env()}
    if not url.startswith("https://") or not shutil.which("xdg-open") or not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        return
    try:
        subprocess.Popen(["xdg-open", url], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def notify(title: str, body: str, urgent: bool = True) -> None:
    if shutil.which("notify-send"):
        run(["notify-send", "-u", "critical" if urgent else "normal", "-a", "Claude Lock",
             "-i", "security-high", title, body], 5)


# ---------- systemd user service ----------
def svc(*args: str) -> subprocess.CompletedProcess:
    return run(["systemctl", "--user", *args], 30)


def desktop_env() -> dict[str, str]:
    """The screen of the logged-in desktop, for a program started from a background service."""
    keys = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE")
    kv = dict(ln.split("=", 1) for ln in svc("show-environment").stdout.splitlines() if "=" in ln)
    return {k: kv[k] for k in keys if kv.get(k)}


def svc_active(name: str) -> bool:
    return svc("is-active", "--quiet", name).returncode == 0


def svc_enabled(name: str) -> bool:
    return svc("is-enabled", "--quiet", name).returncode == 0


# ---------- proxy health ----------
@dataclass
class ProxyCheck:
    ok: bool
    ms: float | None = None
    code: int | None = None
    error: str = ""
    at: float = field(default_factory=time.time)


def proxy_check(proxy: str, url: str, timeout: float = 6) -> ProxyCheck:
    """Any HTTP answer from the URL through the proxy counts as working."""
    r = run([*CURL, "-s", "-o", os.devnull, "-w", "%{http_code} %{time_total}", "--noproxy", "",
             "--max-time", str(timeout), "-x", proxy, url], timeout + 3)
    try:
        code, t = r.stdout.split()
        code = int(code)
    except ValueError:
        return ProxyCheck(False, error=r.stderr.strip() or "no answer")
    if 100 <= code <= 599:
        return ProxyCheck(True, float(t) * 1000, code)
    return ProxyCheck(False, error={28: "timed out", 7: "proxy refused", 56: "connection reset",
                                     35: "TLS failed", 97: "proxy handshake failed"}.get(r.returncode,
                                     f"curl exit {r.returncode}"))


def port_listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


# ---------- network ----------
@dataclass
class Link:
    iface: str
    kind: str              # "wifi" | "ethernet"
    connected: bool
    ip: str = ""
    name: str = ""         # SSID or NM connection name
    signal: int | None = None


def links() -> list[Link]:
    res = []
    for line in out(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]).splitlines():
        parts = line.split(":", 3)
        if len(parts) < 4 or parts[1] not in ("wifi", "ethernet") or parts[2] == "unmanaged":
            continue
        dev, kind, state, conn = parts
        if dev.startswith(("veth", "docker", "br-", "virbr")):
            continue
        ip = ""
        m = re.search(r"inet (\S+)/", out(["ip", "-4", "-o", "addr", "show", "dev", dev]))
        if m:
            ip = m.group(1)
        res.append(Link(dev, kind, state == "connected" and bool(ip), ip, conn))
    sig = {}
    for line in out(["nmcli", "-t", "-f", "IN-USE,SIGNAL,DEVICE", "device", "wifi", "list", "--rescan", "no"]).splitlines():
        p = line.split(":")
        if len(p) >= 3 and p[0] == "*":
            sig[p[2]] = int(p[1]) if p[1].isdigit() else None
    for ln in res:
        if ln.kind == "wifi":
            ln.signal = sig.get(ln.iface)
    return res


def wifi_iface() -> str | None:
    for ln in links():
        if ln.kind == "wifi":
            return ln.iface
    return None


def vpn_ips() -> list[str]:
    """Our addresses on private networks a phone may share with us: Tailscale, ZeroTier, WireGuard."""
    res = []
    for line in out(["ip", "-4", "-o", "addr"]).splitlines():
        parts = line.split()
        if len(parts) > 3 and parts[1].startswith(("tailscale", "zt", "wg")):
            res.append(parts[3].split("/")[0])
    return res


def no_conns_note(profile) -> str:
    """Why the Claude traffic line may be empty although traffic flows (Windows only)."""
    return ""


def phone_port(port: int, on: bool) -> str:
    """Open the API's port in the computer's own firewall; returns a note for the user (Windows only)."""
    return ""


def iface_up(iface: str) -> bool:
    return "inet " in out(["ip", "-4", "-o", "addr", "show", "dev", iface])


def default_iface() -> str | None:
    best = None
    for line in out(["ip", "-4", "route", "show", "default"]).splitlines():
        m = re.search(r"dev (\S+)", line)
        mm = re.search(r"metric (\d+)", line)
        if m:
            metric = int(mm.group(1)) if mm else 0
            if best is None or metric < best[0]:
                best = (metric, m.group(1))
    return best[1] if best else None


_DNS_CACHE = Path(os.environ.get("XDG_CACHE_HOME", HOME / ".cache")) / "claude-lock-dns.json"


def resolve(host: str, proxy: str | None = None, ttl: int = 600) -> set[str]:
    """IPs of host. System DNS can be filtered for proxy servers, so ask DNS-over-HTTPS
    through the proxy, cache the answer, and fall back to the cache when everything fails."""
    import ipaddress
    try:
        ipaddress.ip_address(host)
        return {host}
    except ValueError:
        pass
    try:
        cache = json.loads(files.read_text(_DNS_CACHE))
    except (OSError, ValueError):
        cache = {}
    hit = cache.get(host)
    if hit and time.time() - hit["t"] < ttl:
        return set(hit["ips"])
    ips: set[str] = set()
    if proxy:
        for rr in ("A", "AAAA"):
            r = run([*CURL, "-s", "--noproxy", "", "-x", proxy, "--max-time", "5", "-H", "accept: application/dns-json",
                     f"https://cloudflare-dns.com/dns-query?name={host}&type={rr}"], 8)
            try:
                ips |= {a["data"] for a in json.loads(r.stdout).get("Answer", []) if a.get("type") in (1, 28)}
            except ValueError:
                pass
    if not ips:
        import concurrent.futures as cf
        ex = cf.ThreadPoolExecutor(1)
        try:
            ips = {ai[4][0] for ai in ex.submit(socket.getaddrinfo, host, None).result(timeout=3)}
        except Exception:
            pass
        ex.shutdown(wait=False)
    if ips:
        cache[host] = {"t": time.time(), "ips": sorted(ips)}
        try:
            _DNS_CACHE.parent.mkdir(parents=True, exist_ok=True)
            files.write_text(_DNS_CACHE, json.dumps(cache))
        except OSError:
            pass
        return ips
    return set(hit["ips"]) if hit else set()


def bind_socket(s: socket.socket, iface: str) -> None:
    """This connection leaves over that network card, past any tunnel."""
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, iface.encode())


def sockets_to(ips: set[str]) -> dict[str, int]:
    """Count live TCP/UDP sockets to these IPs per bound interface ("" = not bound)."""
    counts: dict[str, int] = {}
    if not ips:
        return counts
    for line in out(["ss", "-tunH"]).splitlines():
        cols = line.split()
        if len(cols) < 6:
            continue
        loc, peer = cols[4], cols[5]
        pip = peer.rsplit(":", 1)[0].strip("[]")
        if pip not in ips:
            continue
        dev = ""
        if "%" in loc:
            dev = loc.split("%", 1)[1].rsplit(":", 1)[0]
        counts[dev] = counts.get(dev, 0) + 1
    return counts


def ethernet_iface() -> str | None:
    for ln in links():
        if ln.kind == "ethernet":
            return ln.iface
    return None


def link_up(iface: str) -> bool:
    """Bring a NetworkManager device back (auto-reconnect of the locked link)."""
    return run(["nmcli", "device", "connect", iface], 40).returncode == 0


# ---------- default route for "the rest" ----------
def nm_connection(iface: str) -> str:
    return out(["nmcli", "-g", "GENERAL.CONNECTION", "device", "show", iface])


def nm_metrics(conn: str) -> tuple[str, str]:
    o = out(["nmcli", "-g", "ipv4.route-metric,ipv6.route-metric", "connection", "show", conn]).splitlines()
    return (o[0] if o else "-1"), (o[1] if len(o) > 1 else "-1")


def nm_set_metric(conn: str, iface: str, v4: str, v6: str) -> None:
    """Change a connection's route metric and apply it without dropping the link."""
    cmd = ["nmcli", "connection", "modify", conn, "ipv4.route-metric", v4, "ipv6.route-metric", v6]
    if run(cmd, 20).returncode != 0:
        sudo_ok(cmd, "Changing the route metric")
    if run(["nmcli", "device", "reapply", iface], 20).returncode != 0:
        sudo_ok(["nmcli", "device", "reapply", iface], "Applying the route metric")


# ---------- direct-to-Anthropic traffic ----------
def _in_ranges(ip: str, ranges: list[str]) -> bool:
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for r in ranges:
        try:
            if a in ipaddress.ip_network(r, strict=False):
                return True
        except ValueError:
            pass
    return False


def direct_sockets(ranges: list[str]) -> int:
    """Open sockets straight to Anthropic's API ranges, i.e. not through the local proxy."""
    n = 0
    for line in out(["ss", "-tnH", "state", "established"]).splitlines():
        cols = line.split()
        if len(cols) >= 4 and _in_ranges(cols[-1].rsplit(":", 1)[0].strip("[]"), ranges):
            n += 1
    return n


# ---------- nftables kill-switch ----------
NFT_TABLE = "claude_lock"


def _probe_ip(ranges: list[str]) -> str | None:
    import ipaddress
    for r in ranges:
        try:
            n = ipaddress.ip_network(r, strict=False)
        except ValueError:
            continue
        if n.version == 4:
            return str(n.network_address + 10)
    return None


NFT_FILE = "/etc/claude-lock/killswitch.nft"
NFT_UNIT = "/etc/systemd/system/claude-lock-killswitch.service"


def killswitch_rules(ranges: list[str]) -> str:
    """Two chains: what this computer sends itself, before any NAT or redirect (TUN), and what it passes on for
    others: a phone that uses it as Tailscale exit node, containers. Throne takes those connections before they are
    passed on, or they leave through its TUN; when it is closed they would go straight out."""
    reject = []
    for word, some in (("ip", [r for r in ranges if ":" not in r]), ("ip6", [r for r in ranges if ":" in r])):
        if some:
            to = f"    {word} daddr {{ {', '.join(some)} }}"
            reject += [f"{to} meta l4proto tcp counter reject with tcp reset", f"{to} counter reject"]
    return "\n".join([f"table inet {NFT_TABLE} {{}}", f"delete table inet {NFT_TABLE}", f"table inet {NFT_TABLE} {{",
                      "  chain out {", "    type filter hook output priority -310; policy accept;", *reject, "  }",
                      "  chain passing {", "    type filter hook forward priority -10; policy accept;",
                      '    meta oifkind "tun" accept', *reject, "  }", "}"]) + "\n"


def killswitch_apply(ranges: list[str], interactive: bool = True) -> bool:
    """Load the nftables table now and install a root unit that loads it again at every boot."""
    unit = ("[Unit]\nDescription=Claude Lock kill-switch: reject direct packets to Anthropic\n"
            "Before=network-pre.target\nWants=network-pre.target\n\n[Service]\nType=oneshot\n"
            f"RemainAfterExit=yes\nExecStart=/usr/sbin/nft -f {NFT_FILE}\n"
            f"ExecStop=-/usr/sbin/nft delete table inet {NFT_TABLE}\n\n[Install]\nWantedBy=multi-user.target\n")
    script = (f"set -e; mkdir -p {os.path.dirname(NFT_FILE)}; cat > {NFT_FILE}; nft -f {NFT_FILE}; "
              f"printf '%s' {shlex_quote(unit)} > {NFT_UNIT}; systemctl daemon-reload; "
              f"systemctl enable -q {os.path.basename(NFT_UNIT)}")
    cmd = ["sh", "-c", script]
    if not interactive:
        return run(["sudo", "-n", *cmd], 30, killswitch_rules(ranges)).returncode == 0
    sudo_ok(cmd, "Adding the nftables kill-switch", killswitch_rules(ranges))
    return True


def killswitch_remove() -> None:
    script = (f"systemctl disable -q {os.path.basename(NFT_UNIT)} 2>/dev/null; rm -f {NFT_UNIT} {NFT_FILE}; "
              f"systemctl daemon-reload; nft delete table inet {NFT_TABLE} 2>/dev/null; true")
    if not os.path.exists(NFT_UNIT) and killswitch_active(["160.79.104.0/23"]) is not True:
        return
    sudo_ok(["sh", "-c", script], "Removing the nftables kill-switch")


def shlex_quote(s: str) -> str:
    import shlex
    return shlex.quote(s)


def killswitch_current(ranges: list[str]) -> bool:
    """The rules on disk are the ones this version writes."""
    try:
        return Path(NFT_FILE).read_text() == killswitch_rules(ranges)
    except OSError:
        return False


def killswitch_ready(ranges: list[str]) -> bool:
    """Loaded now, loaded again at boot, and with exactly these ranges: nothing to ask the password for.
    Offline the probe proves nothing, so then the answer is no."""
    return killswitch_current(ranges) and os.path.exists(NFT_UNIT) and bool(default_iface()) and killswitch_active(ranges) is True


def killswitch_active(ranges: list[str]) -> bool | None:
    """Live proof without root: a direct connection to Anthropic's API is refused at once.
    None when it cannot be told (no network at all)."""
    import errno
    ip = _probe_ip(ranges)
    if not ip:
        return None
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.5)
    try:
        s.connect((ip, 443))
        return False
    except ConnectionRefusedError:
        return True
    except OSError as e:
        if e.errno in (errno.EHOSTUNREACH, errno.EACCES, errno.EPERM):
            return True
        return None
    finally:
        s.close()


# ---------- exit check ----------
@dataclass
class Exit:
    ok: bool
    ip: str = ""
    country: str = ""
    colo: str = ""
    error: str = ""
    at: float = field(default_factory=time.time)


def exit_check(proxy: str, url: str) -> Exit:
    """Cloudflare's trace, fetched exactly the way Claude goes out: the IP and country Claude sees."""
    r = run([*CURL, "-s", "--noproxy", "", "--max-time", "8", "-x", proxy, url], 12)
    kv = dict(ln.split("=", 1) for ln in r.stdout.splitlines() if "=" in ln)
    if not kv.get("ip"):
        return Exit(False, error=r.stderr.strip() or f"curl exit {r.returncode}")
    return Exit(True, kv["ip"], kv.get("loc", ""), kv.get("colo", ""))


# ---------- Windows ----------
if WINDOWS:                                   # the same functions, spoken to Windows instead of Linux
    from .winsys import *  # noqa: E402,F403
