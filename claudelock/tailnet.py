"""Tailscale: reach this computer from anywhere, and let the phone go out through it (exit node).

Every step can be checked here, so the UIs show one list that ticks itself off. Two steps only the owner can do in
Tailscale's console: allowing the exit node, and a DNS server the phone keeps using with it. (Without that, the phone
asks this computer for names, where the lock blocks Claude's.)"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

from . import config, system, throne
from .system import OpError

TITLE = "Tailscale"
HELP = "Reach this computer from anywhere, and let the phone use its route"
CONSOLE = "https://console.tailscale.com/admin"
DOWNLOAD = "https://tailscale.com/download"
INSTALLER = "https://tailscale.com/install.sh"
SYSCTL = "/etc/sysctl.d/99-claude-lock-exit-node.conf"
FORWARD = Path("/proc/sys/net/ipv4/ip_forward")
SIGN_IN = 300                              # seconds to sign in in the browser


def binary() -> str | None:
    if found := shutil.which("tailscale"):
        return found
    if system.WINDOWS:
        p = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
        return str(p) if p.exists() else None
    return next((p for p in ("/usr/bin/tailscale", "/usr/local/bin/tailscale", "/usr/sbin/tailscale") if os.path.exists(p)), None)


def _cli(*args: str, timeout: float = 10) -> subprocess.CompletedProcess:
    exe = binary()
    if not exe:
        return subprocess.CompletedProcess(args, 127, "", "Tailscale is not installed")
    return system.run([exe, *args], timeout)


def _json(*args: str) -> dict:
    r = _cli(*args)
    try:
        d = json.loads(r.stdout) if r.returncode == 0 else {}
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def tun_on() -> bool | None:
    """Throne takes the traffic this computer passes on only in TUN mode."""
    if system.WINDOWS:
        return bool(system.tunnel_ip())
    return any(p.parent.name != "tailscale0" and system.iface_up(p.parent.name)
               for p in Path("/sys/class/net").glob("*/tun_flags"))


def forwarding() -> bool:
    """Linux has to be told to pass traffic on. On Windows Tailscale does it by itself, as a program of its own."""
    try:
        return system.WINDOWS or FORWARD.read_text().strip() == "1"
    except OSError:
        return False


def read(installed: bool, st: dict, prefs: dict, netmap: dict, forward: bool, tun: bool | None, guard: bool | None,
         fix: bool = False, rule: bool | None = None) -> dict:
    """What the UIs show, from what Tailscale says about itself. fix: the button can put the kill-switch right.
    rule: Throne's rule for Claude knows its addresses too (None: not needed here)."""
    me = st.get("Self") if isinstance(st.get("Self"), dict) else {}
    backend = st.get("BackendState") or ""
    state = ("missing" if not installed else "stopped" if not backend or backend == "NoState" else
             "login" if backend == "NeedsLogin" else "approval" if backend == "NeedsMachineAuth" else
             "off" if backend == "Stopped" else "on" if backend == "Running" else "starting")
    on = state == "on"
    ip = next((i for i in me.get("TailscaleIPs") or st.get("TailscaleIPs") or [] if ":" not in i), "")
    offered = "0.0.0.0/0" in (prefs.get("AdvertiseRoutes") or [])
    dns = netmap.get("DNS") if isinstance(netmap.get("DNS"), dict) else None
    own_dns = None if dns is None else any(isinstance(r, dict) and r.get("UseWithExitNode") for r in dns.get("Resolvers") or [])
    phones = [{"name": p.get("HostName") or "phone", "os": p.get("OS"), "online": bool(p.get("Online")),
               "ip": next((i for i in p.get("TailscaleIPs") or [] if ":" not in i), "")}
              for p in (st.get("Peer") or {}).values() if isinstance(p, dict) and p.get("OS") in ("android", "iOS")]
    steps = []

    def step(key, title, done, text="", url=""):
        steps.append({"key": key, "title": title, "done": bool(done), "text": "" if done else text, "url": "" if done else url})

    step("install", "Tailscale is installed", installed, "The button installs it with Tailscale's own installer", DOWNLOAD)
    step("login", "Signed in" + (f" · {ip}" if on and ip else ""), on,
         "Allow this computer in Tailscale's console" if state == "approval" else
         "The button opens Tailscale's page: sign in and press Connect",
         f"{CONSOLE}/machines" if state == "approval" else st.get("AuthURL") or "")
    step("offer", "This computer offers its route", on and offered and forward, "The button does this")
    step("allow", "Allowed in Tailscale's console", on and offered and me.get("ExitNodeOption"),
         "Machine settings → Edit exit node → Allow exit node routing → Save", f"{CONSOLE}/machines/{ip}" if ip else f"{CONSOLE}/machines")
    if on and own_dns is not None or not on:
        step("dns", "The phone keeps a DNS server of its own", on and own_dns,
             "Add nameserver → Cloudflare, then ⋯ → Edit → Use with exit node → Save. Otherwise Claude's names "
             "stay blocked on the phone", f"{CONSOLE}/dns")
    step("tun", "Throne runs in TUN mode", tun, "Switch TUN mode on in Throne: otherwise the phone goes around it")
    if guard is not None:
        step("guard", "The kill-switch covers the phone", guard,
             "The button lets the phone through Throne's tunnel, and only there" if fix else
             f"Lock Claude to a profile, or turn the {system.KS_LABEL.lower()} off and on")
    if rule is not None:
        step("rule", "Throne's rule knows Claude's addresses too", rule,
             "Turn the lock off and on once: a rule made before 1.10.0 knows only the names")
    step("phone", "A phone is in your Tailscale network" + (f" · {phones[0]['name']}" if phones else ""), phones,
         "Install Tailscale on the phone and sign in with the same account", "")
    todo = next((s for s in steps if not s["done"]), None)
    alone = {"install", "login", "offer", *(["guard"] if fix else [])}       # what the button can do
    name = str(me.get("DNSName") or "").split(".")[0]            # what the phone's Tailscale calls it
    return {"title": TITLE, "installed": installed, "state": state, "ip": ip, "name": name, "exit": True, "offered": on and offered,
            "ready": todo is None, "steps": steps, "phones": phones, "next": todo["key"] if todo else "",
            "button": "Set up" if todo and todo["key"] in alone else "",
            "summary": "Ready: choose this computer under Exit node on the phone" if todo is None else
            HELP if state in ("missing", "stopped", "login") else f"Next: {todo['title'][0].lower()}{todo['title'][1:]}"}


def status(cfg) -> dict:
    installed = bool(binary())
    st = _json("status", "--json") if installed else {}
    on = st.get("BackendState") == "Running"
    prefs = _json("debug", "prefs") if on else {}
    netmap = _json("debug", "netmap") if on else {}
    tun, guard, fix, rule = tun_on(), None, False, None
    if cfg.kill_switch:
        guard = system.killswitch_current(cfg.block_ranges)
        if system.WINDOWS:                 # its rule stops every program, so Tailscale too: it has to know the tunnel
            ip, there = system.tunnel_ip(), system.killswitch_there()
            guard = guard and there and bool(cfg.phone_through) and ip in ("", cfg.phone_through)
            fix = there and bool(ip)
    if system.WINDOWS:                     # in TUN mode Throne itself is above Windows Firewall: its own rule has to be complete
        th = throne.Throne(cfg)
        try:
            rule = None if th.rule_profile_id() is None else th.rule_by_address()
        except (OpError, OSError, ValueError, sqlite3.Error):
            pass
    return read(installed, st, prefs, netmap, forwarding(), tun, guard, fix, rule)


def _let_through(cfg, on: bool, progress=lambda _m: None) -> None:
    """Windows: what the phone sends may leave through Throne's tunnel, and still nowhere else. Linux: its rules know that."""
    if not system.WINDOWS:
        return
    ip = system.tunnel_ip() if on else ""
    if on and not ip:                      # TUN mode is off: that step comes first
        return
    old, cfg.phone_through = cfg.phone_through, ip
    config.save(cfg)
    if not system.killswitch_there() or system.killswitch_current(cfg.block_ranges):
        return
    progress("Windows Firewall: only Throne's tunnel for the phone (Windows asks for permission)…")
    try:
        system.killswitch_apply(cfg.block_ranges)
    except BaseException:                  # No in the prompt, cancelled: the rule is still the old one
        cfg.phone_through = old
        config.save(cfg)
        raise


# ---------- the button ----------
def _proxied(cfg) -> dict:
    """tailscale.com is blocked in some countries: through Throne when it is up."""
    if system.proxy_check(cfg.proxy, cfg.check_url, 6).ok:
        return {k: cfg.proxy for k in ("https_proxy", "http_proxy", "HTTPS_PROXY", "HTTP_PROXY")}
    return {}


def install(cfg, progress) -> None:
    if system.WINDOWS:
        progress("Installing Tailscale (Windows asks for permission)…")
        r = system.run(["winget", "install", "--id", "Tailscale.Tailscale", "--exact", "--silent", "--source", "winget",
                        "--accept-package-agreements", "--accept-source-agreements"], 900)
        if not binary():
            said = (r.stderr or r.stdout).strip().splitlines()
            raise OpError(f"Tailscale could not be installed ({said[-1].strip() if said else 'winget failed'}). "
                          f"Install it from {DOWNLOAD}, then press the button again")
        return
    progress("Fetching Tailscale's installer…")
    env = _proxied(cfg)
    r = system.run([*system.CURL, "-fsSL", "--proto", "=https", "--max-time", "60", INSTALLER], 70, env={**os.environ, **env})
    if r.returncode != 0 or not r.stdout.startswith("#!/bin/sh"):
        raise OpError(f"tailscale.com cannot be reached. Install Tailscale from {DOWNLOAD}, then press the button again")
    with tempfile.TemporaryDirectory(prefix="claude-lock-") as d:
        f = Path(d) / "install.sh"
        f.write_text(r.stdout)
        progress("Installing Tailscale…")
        done = system.sudo(["env", *(f"{k}={v}" for k, v in env.items()), "sh", str(f)], timeout=900)
    if not binary():
        said = (done.stderr or done.stdout).strip().splitlines()
        raise OpError(f"Tailscale could not be installed: {said[-1] if said else 'the installer failed'}")


def _daemon() -> None:
    """Its service answers; started if it was not."""
    for i in range(20):
        if _json("status", "--json").get("BackendState") not in (None, "", "NoState"):
            return
        if i == 0:
            if system.WINDOWS:
                system.run(["sc.exe", "start", "Tailscale"])
            else:
                system.sudo(["systemctl", "enable", "--now", "tailscaled"])
        time.sleep(0.5)
    raise OpError("The Tailscale service does not answer. Restart the computer, then press the button again")


def _own() -> None:
    """Linux: this user may give Tailscale orders without root from now on."""
    if system.WINDOWS:
        return
    import getpass
    system.sudo_ok([binary(), "set", f"--operator={getpass.getuser()}"], "Taking charge of Tailscale")


def sign_in(progress, show, wait: float = SIGN_IN) -> None:
    """Bring it up; the page to sign in on opens once, and we wait until that is done."""
    st = _json("status", "--json")
    fresh = st.get("BackendState") == "NeedsLogin"
    cmd = [binary(), "up"]
    if fresh:                              # settings made before the first sign-in are dropped by it: say them here
        cmd.append("--accept-dns=false")
        if not system.WINDOWS:
            import getpass
            cmd.append(f"--operator={getpass.getuser()}")
    kw = {"creationflags": 0x08000000} if system.WINDOWS else {}
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as log:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **kw)
        try:
            shown, end = "", time.monotonic() + wait
            while time.monotonic() < end:
                st = _json("status", "--json")
                state, url = st.get("BackendState"), st.get("AuthURL") or ""
                if state == "Running":
                    return
                if state == "NeedsMachineAuth":
                    raise OpError("Signed in. This network wants every device approved: allow this computer in Tailscale's console")
                if url and url != shown and url.startswith("https://"):
                    shown = url
                    progress(f"Sign in to Tailscale in the browser: {url}")
                    show(url)
                if p.poll() not in (None, 0):
                    log.seek(0)
                    said = log.read().strip().splitlines()
                    raise OpError(f"Tailscale: {said[-1] if said else 'could not start'}")
                time.sleep(1)
        finally:
            if p.poll() is None:
                p.terminate()
    raise OpError("Nobody signed in to Tailscale within 5 minutes. Press the button to try again")


def offer(on: bool) -> None:
    r = _cli("set", f"--advertise-exit-node={'true' if on else 'false'}")
    if r.returncode != 0:
        said = (r.stderr or r.stdout).strip().splitlines()
        raise OpError(f"Tailscale: {said[0] if said else 'refused'}")


def turn_on(cfg, progress, show) -> str:
    if not binary():
        install(cfg, progress)
    _daemon()
    if _json("status", "--json").get("BackendState") != "Running":
        _own()
        progress("Signing in to Tailscale…")
        sign_in(progress, show)
    progress("Offering this computer's route to your phone…")
    if not forwarding():
        system.sudo_ok(["sh", "-c", f"echo 'net.ipv4.ip_forward = 1' > {SYSCTL} && sysctl -q -p {SYSCTL}"], "Allowing traffic to pass through")
    try:
        offer(True)
    except OpError:                        # signed in long ago, by root
        _own()
        offer(True)
    _let_through(cfg, True, progress)
    for _ in range(10):                    # the console's answer takes a moment
        d = status(cfg)
        if d["ready"] or d["next"] not in ("offer", "allow", "dns"):
            break
        time.sleep(0.5)
    left = next((s for s in d["steps"] if not s["done"]), None)
    if left and left["url"]:
        show(left["url"])
    return d["summary"] if not left else f"Tailscale is connected. Next: {left['title'][0].lower()}{left['title'][1:]}"


def turn_off(cfg) -> str:
    """The phone no longer goes out through here. Signed in it stays: the phone still reaches the computer."""
    offer(False)
    _let_through(cfg, False)
    if not system.WINDOWS and os.path.exists(SYSCTL):
        system.sudo_ok(["rm", "-f", SYSCTL], "Removing the forwarding setting")
    return "The phone no longer goes out through this computer. It can still reach it"
