"""Throne (sing-box/Xray GUI): its SQLite database and its process."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from . import system
from .config import Config
from .system import OpError


@dataclass
class Profile:
    id: int
    name: str
    type: str
    group: str
    server: str
    port: int | None
    bound: str = ""          # interface our Wi-Fi lock bound it to
    latency: int = 0         # Throne's own last test in ms (0: never tested, -1: it failed)
    country: str = ""        # where that test came out

    @property
    def core(self) -> str:
        return "Xray" if self.type.startswith("xray") else "sing-box"

    @property
    def tested(self) -> str:
        """Throne's last test in words, or ""."""
        return (f"{self.latency} ms" + (f" · {self.country}" if self.country else "") if self.latency > 0
                else "last test failed" if self.latency < 0 else "")

    @property
    def proto(self) -> str:
        t = self.type.removeprefix("xray")
        return {"vless": "VLESS", "vmess": "VMess", "trojan": "Trojan", "hysteria": "Hysteria2",
                "shadowsocks": "Shadowsocks", "tuic": "TUIC", "wireguard": "WireGuard"}.get(t, t)


def _jdump(o) -> str:
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _server(o: dict) -> tuple[str, int | None]:
    s = o.get("settings") or {}
    if "vnext" in s or "servers" in s:
        v = (s.get("vnext") or s.get("servers") or [{}])[0]
        return v.get("address", ""), v.get("port")
    return (o.get("server") or s.get("address") or "", o.get("server_port") or s.get("port"))


def _bound(t: str, o: dict) -> str:
    if t.startswith("xray"):
        return ((o.get("streamSettings") or {}).get("sockopt") or {}).get("interface", "")
    return o.get("bind_interface", "")


class Throne:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    # ---------- database ----------
    @property
    def installed(self) -> bool:
        return self.cfg.db.exists()

    def _ro(self) -> sqlite3.Connection:
        return sqlite3.connect(f"{self.cfg.db.absolute().as_uri()}?mode=ro", uri=True, timeout=5)

    def _rw(self) -> sqlite3.Connection:
        return sqlite3.connect(self.cfg.db, timeout=10)

    def profiles(self) -> list[Profile]:
        if not self.installed:
            return []
        with self._ro() as c:
            groups = dict(c.execute("select id, name from groups"))
            have = {r[1] for r in c.execute("pragma table_info(profiles)")}       # older Thrones test less
            lat, land = ("latency" if "latency" in have else "0"), ("test_country" if "test_country" in have else "''")
            res = []
            for i, t, n, g, j, ms, cc in c.execute(f"select id, type, name, gid, outbound_json, {lat}, {land} "
                                                   "from profiles order by gid, id"):
                try:
                    o = json.loads(j)
                except ValueError:
                    o = {}
                srv, port = _server(o)
                res.append(Profile(i, n, t, groups.get(g, ""), srv, port, _bound(t, o), ms or 0, cc or ""))
        return res

    def endpoints(self) -> list[dict]:
        """[{"id", "server", "port", "udp", "tls", "sni"}]: what it takes to ask each profile's server whether it is there."""
        if not self.installed:
            return []
        res = []
        with self._ro() as c:
            rows = c.execute("select id, type, outbound_json from profiles").fetchall()
        for i, t, j in rows:
            try:
                o = json.loads(j)
            except ValueError:
                continue
            if not isinstance(o, dict):
                continue
            srv, port = _server(o)
            st, tls = o.get("streamSettings") or {}, o.get("tls") or {}
            net = st.get("network") or (o.get("transport") or {}).get("type") or ""
            sec = st.get("tlsSettings") or st.get("realitySettings") or {}
            alpn = sec.get("alpn") or tls.get("alpn") or []
            res.append({"id": i, "server": srv, "port": port, "tls": bool(tls.get("enabled")) or st.get("security") in ("tls", "reality"),
                        "udp": t.removeprefix("xray") in ("hysteria", "hysteria2", "tuic", "wireguard") or net in ("kcp", "mkcp", "quic", "hysteria")
                        or alpn == ["h3"], "sni": sec.get("serverName") or tls.get("server_name") or srv})
        return res

    def profile(self, pid: int) -> Profile | None:
        return next((p for p in self.profiles() if p.id == pid), None)

    def suggested(self) -> Profile | None:
        """Nothing chosen yet: the profile Throne itself ran last, or the only one there is."""
        ps = self.profiles()
        try:
            with self._ro() as c:
                r = c.execute("select value from settings where key='remember_id'").fetchone()
            hit = next((p for p in ps if r and str(p.id) == r[0]), None)
        except sqlite3.Error:
            hit = None
        return hit or (ps[0] if len(ps) == 1 else None)

    def autoconnect(self, pid: int) -> None:
        """Throne starts without any profile running unless it remembers one, and then nothing listens on
        the proxy port. Make it remember: the profile it ran last, or pid. Only while Throne is stopped."""
        try:
            with self._rw() as c:
                s = dict(c.execute("select key, value from settings where key in ('remember_enable', 'remember_id')"))
                want = {}
                if s.get("remember_enable") != "true":
                    want["remember_enable"] = "true"
                if not c.execute("select 1 from profiles where cast(id as text)=?", (s.get("remember_id", ""),)).fetchone():
                    want["remember_id"] = str(pid)
                for k, v in want.items():
                    c.execute("insert into settings (key, value) values (?, ?) "
                              "on conflict(key) do update set value=excluded.value", (k, v))
        except sqlite3.OperationalError:          # a Throne without this table: it starts the way it always did
            pass

    def route_id(self, c: sqlite3.Connection) -> int:
        """The route profile the Claude rule lives in: the configured one, or (0) the one Throne uses now,
        which is the group's own route when the running profile's group has one."""
        if self.cfg.route_profile_id:
            return self.cfg.route_profile_id
        s = {}
        try:
            s = dict(c.execute("select key, value from settings where key in ('current_route_id', 'remember_id')"))
            r = c.execute("select g.route_id from groups g join profiles p on p.gid = g.id where p.id=?",
                          (int(s.get("remember_id") or -1),)).fetchone()
            if r and r[0] is not None and r[0] >= 0 and \
                    c.execute("select 1 from route_profiles where id=?", (r[0],)).fetchone():
                return r[0]
        except (sqlite3.OperationalError, ValueError):        # an older Throne without these columns
            pass
        try:
            return int(s.get("current_route_id") or 1)
        except ValueError:
            return 1

    def rule_profile_id(self) -> int | None:
        if not self.installed:
            return None
        with self._ro() as c:
            r = c.execute("select outbound_id from route_rules where route_profile_id=? and name=?",
                          (self.route_id(c), self.cfg.rule_name)).fetchone()
        return r[0] if r else None

    def rule_by_address(self) -> bool:
        """The rule also catches Claude by its addresses, not only by name. (A rule from before 1.10.0 does not.)"""
        if not self.installed:
            return False
        with self._ro() as c:
            try:
                r = c.execute("select ip_cidr_json from route_rules where route_profile_id=? and name=?",
                              (self.route_id(c), self.cfg.rule_name)).fetchone()
            except sqlite3.OperationalError:              # a Throne without that column
                return False
        return bool(r) and set(self.cfg.block_ranges) <= set(json.loads(r[0] or "[]"))

    def route_profile_name(self) -> str:
        with self._ro() as c:
            r = c.execute("select name from route_profiles where id=?", (self.route_id(c),)).fetchone()
        return r[0] if r else "?"

    def backup(self, tag: str, state_dir: Path) -> None:
        state_dir.mkdir(parents=True, exist_ok=True)
        dst = state_dir / f"throne.db.before-{tag}-{int(time.time())}"
        with self._ro() as src, closing(sqlite3.connect(dst)) as d:       # closed: or its -wal file stays for a moment
            src.backup(d)
        olds = sorted((p for p in state_dir.glob("throne.db.before-*") if p.name[-1].isdigit()),
                      key=lambda p: int(p.name.rsplit("-", 1)[1]))
        for p in olds[:-15]:      # keep the newest 15
            p.unlink(missing_ok=True)

    def _shift(self, c, rp: int, start: int, delta: int) -> None:
        # UNIQUE(route_profile_id, rule_order): negate first, then set the final values
        c.execute("update route_rules set rule_order=-(rule_order+?)-1000 where route_profile_id=? and rule_order>=?",
                  (delta, rp, start))
        c.execute("update route_rules set rule_order=-(rule_order+1000) where route_profile_id=? and rule_order<=-1000",
                  (rp,))

    def rule_add(self, pid: int) -> None:
        name = self.cfg.rule_name
        with self._rw() as c:
            rp = self.route_id(c)
            if self._is_raw(c, rp):
                raise OpError("Throne's active route profile is a raw JSON one, which ignores rules. "
                              "Choose a normal route profile in Throne, then try again")
            info = c.execute("pragma table_info(route_rules)").fetchall()
            cols = [r[1] for r in info]
            # names and addresses in one rule: either is enough. A phone or a container may come with the address alone.
            by_ip = {"ip_cidr_json": json.dumps(self.cfg.block_ranges)} if "ip_cidr_json" in cols else {}
            if c.execute("select 1 from route_rules where route_profile_id=? and name=?", (rp, name)).fetchone():
                new = {"outbound_id": pid, **by_ip}
                c.execute(f"update route_rules set {', '.join(f'{k}=?' for k in new)} where route_profile_id=? and name=?",
                          (*new.values(), rp, name))
                return
            # right before the first "direct" rule, after the explicit route-to-profile rules
            pos = c.execute("select min(rule_order) from route_rules where route_profile_id=? and action='route' "
                            "and outbound_id=-2", (rp,)).fetchone()[0]
            if pos is None:
                pos = (c.execute("select max(rule_order) from route_rules where route_profile_id=?",
                                 (rp,)).fetchone()[0] or 0) + 1
            else:
                self._shift(c, rp, pos, 1)
            tmpl = c.execute("select * from route_rules where route_profile_id=? and action='route' "
                             "order by rule_order limit 1", (rp,)).fetchone()
            if tmpl is not None:
                row = dict(zip(cols, tmpl))
            elif all(dflt is not None or not notnull or k in ("route_profile_id", "rule_order")
                     for _i, k, _t, notnull, dflt, _pk in info):
                row = {k: c.execute(f"select {dflt}").fetchone()[0] if dflt is not None else None
                       for _i, k, _t, _n, dflt, _pk in info}      # an empty route profile: the table's defaults
            else:
                raise OpError("Throne route profile has no rule to copy the format from")
            for k in cols:
                if k.endswith("_json"):
                    row[k] = "[]"
            # the copied rule may be switched off or narrowed to one network: ours must match always
            row.update({k: v for k, v in (("disabled", 0), ("type", 0), ("network", ""), ("protocol", ""),
                                          ("ip_version", "")) if k in cols})
            row.update(route_profile_id=rp, rule_order=pos, name=name, action="route", outbound_id=pid,
                       domain_suffix_json=json.dumps(self.cfg.domains_suffix), **by_ip, invert=0,
                       ip_is_private=0, source_ip_is_private=0)
            c.execute(f"insert into route_rules ({','.join(cols)}) values ({','.join('?' * len(cols))})",
                      [row[k] for k in cols])

    def rule_remove(self) -> None:
        name = self.cfg.rule_name
        with self._rw() as c:
            # route_profile_id 0 follows Throne, so the rule may sit in a route profile used earlier
            where, args = ("route_profile_id=? and name=?", (self.cfg.route_profile_id, name)) \
                if self.cfg.route_profile_id else ("name=?", (name,))
            for rp, order in c.execute(f"select route_profile_id, rule_order from route_rules where {where}", args).fetchall():
                c.execute("delete from route_rules where route_profile_id=? and name=?", (rp, name))
                self._shift(c, rp, order + 1, -1)

    @staticmethod
    def _is_raw(c, rp: int) -> bool:
        try:
            r = c.execute("select is_raw from route_profiles where id=?", (rp,)).fetchone()
        except sqlite3.OperationalError:
            return False
        return bool(r and r[0])

    def bind(self, pid: int | None, iface: str = "") -> None:
        """Bind profile pid's outbound to iface and clear the binding everywhere else (pid=None: clear all)."""
        with self._rw() as c:
            for i, t, j in c.execute("select id, type, outbound_json from profiles").fetchall():
                try:
                    o = json.loads(j)
                except ValueError:
                    continue
                before = _jdump(o)
                if t.startswith("xray"):
                    ss = o.get("streamSettings")
                    so = ss.get("sockopt") if isinstance(ss, dict) else None
                    if isinstance(so, dict):
                        so.pop("interface", None)
                        if not so:
                            ss.pop("sockopt")
                    if i == pid:
                        o.setdefault("streamSettings", {}).setdefault("sockopt", {})["interface"] = iface
                else:
                    o.pop("bind_interface", None)
                    if i == pid:
                        o["bind_interface"] = iface
                if _jdump(o) != before:
                    c.execute("update profiles set outbound_json=? where id=?", (_jdump(o), i))

    # ---------- process ----------
    def can_restart(self) -> None:
        """Raise OpError when Throne could be stopped but not brought back (Windows: no admin rights)."""

    @staticmethod
    def running() -> bool:
        return system.run(["pgrep", "-x", "Throne"], 5).returncode == 0

    @staticmethod
    def core_running() -> bool:
        return system.run(["pgrep", "-x", "ThroneCore"], 5).returncode == 0

    def stop(self) -> None:
        system.run(["pkill", "-TERM", "-x", "Throne"], 5)
        for _ in range(40):
            if not self.running() and not self.core_running():
                return
            time.sleep(0.25)
        system.run(["pkill", "-KILL", "-x", "Throne"], 5)
        if self.core_running():
            system.sudo(["pkill", "-KILL", "-x", "ThroneCore"])
        time.sleep(1)

    def start(self) -> None:
        exe = Path(self.cfg.throne_dir) / "Throne"
        if not exe.exists():
            raise OpError(f"Throne not found at {exe}")
        env = dict(os.environ)
        if not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):       # from a service: the desktop's own values
            env.update(system.desktop_env())
        env.setdefault("DISPLAY", ":1")
        env.setdefault("XAUTHORITY", f"/run/user/{os.getuid()}/gdm/Xauthority")
        env.pop("CLAUDE_LOCK_GUI", None)
        cmd = [str(exe), "-appdata"]
        if env.get("INVOCATION_ID") and shutil.which("systemd-run"):
            # started by one of our services: out of its cgroup, or restarting the service would stop Throne
            cmd = ["systemd-run", "--user", "--scope", "--collect", "-q", *cmd]
        subprocess.Popen(cmd, cwd=self.cfg.throne_dir, env=env, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(160):
            if system.port_listening(self.cfg.proxy_port):
                return
            time.sleep(0.25)
        raise OpError(f"Throne started but port {self.cfg.proxy_port} did not open within 40 s")


if system.WINDOWS:
    from .winthrone import WindowsProcess  # noqa: E402

    class Throne(WindowsProcess, Throne):          # noqa: F811
        """The same Throne, stopped and started the Windows way."""
