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

HOME = Path.home()
HOSTS = Path("/etc/hosts")
HOSTS_BEGIN = "# BEGIN claude-lock (direct access to Claude blocked; only via Throne proxy)"
HOSTS_END = "# END claude-lock"
ASKPASS = Path(__file__).with_name("askpass.py")


class OpError(RuntimeError):
    """An operation failed; the message is meant for the user."""


def run(cmd: list[str], timeout: float = 15, input: str | None = None, env=None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=input, env=env)
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"{cmd[0]}: timed out")


def out(cmd: list[str], timeout: float = 15) -> str:
    return run(cmd, timeout).stdout.strip()


# ---------- root ----------
def sudo(cmd: list[str], input: str | None = None, timeout: float = 120) -> subprocess.CompletedProcess:
    """Run cmd as root: cached sudo, else a terminal prompt, else a graphical password dialog."""
    r = run(["sudo", "-n", *cmd], timeout, input)
    if r.returncode == 0 or "password" not in r.stderr.lower():
        return r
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
        return HOSTS_BEGIN in HOSTS.read_text()
    except OSError:
        return False


def hosts_block(names: list[str], state_dir: Path) -> None:
    text = HOSTS.read_text()
    if HOSTS_BEGIN in text:
        return
    (state_dir / "hosts.before-lock").write_text(text)
    block = [HOSTS_BEGIN] + [ln for h in names for ln in (f"0.0.0.0 {h}", f":: {h}")] + [HOSTS_END]
    new = text.rstrip("\n") + "\n\n" + "\n".join(block) + "\n"
    sudo_ok(["tee", str(HOSTS)], "Blocking direct Claude access in /etc/hosts", new)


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
        return json.loads(path.read_text()).get("env", {}).get("HTTPS_PROXY")
    except (OSError, ValueError):
        return None


def settings_env(path: Path, add: bool, proxy: str = "", no_proxy: str = "") -> None:
    d = json.loads(path.read_text()) if path.exists() else {}
    env = d.setdefault("env", {})
    if add:
        env.update(HTTPS_PROXY=proxy, HTTP_PROXY=proxy, NO_PROXY=no_proxy)
    else:
        for k in PROXY_KEYS:
            env.pop(k, None)
        if not env:
            d.pop("env")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)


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


def notify(title: str, body: str, urgent: bool = True) -> None:
    if shutil.which("notify-send"):
        run(["notify-send", "-u", "critical" if urgent else "normal", "-a", "Claude Lock",
             "-i", "security-high", title, body], 5)


# ---------- systemd user service ----------
def svc(*args: str) -> subprocess.CompletedProcess:
    return run(["systemctl", "--user", *args], 30)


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
    r = run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code} %{time_total}", "--noproxy", "",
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
        cache = json.loads(_DNS_CACHE.read_text())
    except (OSError, ValueError):
        cache = {}
    hit = cache.get(host)
    if hit and time.time() - hit["t"] < ttl:
        return set(hit["ips"])
    ips: set[str] = set()
    if proxy:
        for rr in ("A", "AAAA"):
            r = run(["curl", "-s", "--noproxy", "", "-x", proxy, "--max-time", "5", "-H", "accept: application/dns-json",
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
            _DNS_CACHE.write_text(json.dumps(cache))
        except OSError:
            pass
        return ips
    return set(hit["ips"]) if hit else set()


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
