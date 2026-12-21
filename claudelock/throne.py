"""Throne (sing-box/Xray GUI): its SQLite database and its process."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import time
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

    @property
    def core(self) -> str:
        return "Xray" if self.type.startswith("xray") else "sing-box"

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
        return sqlite3.connect(f"file:{self.cfg.db}?mode=ro", uri=True, timeout=5)

    def _rw(self) -> sqlite3.Connection:
        return sqlite3.connect(self.cfg.db, timeout=10)

    def profiles(self) -> list[Profile]:
        if not self.installed:
            return []
        with self._ro() as c:
            groups = dict(c.execute("select id, name from groups"))
            res = []
            for i, t, n, g, j in c.execute("select id, type, name, gid, outbound_json from profiles order by gid, id"):
                try:
                    o = json.loads(j)
                except ValueError:
                    o = {}
                srv, port = _server(o)
                res.append(Profile(i, n, t, groups.get(g, ""), srv, port, _bound(t, o)))
        return res

    def profile(self, pid: int) -> Profile | None:
        return next((p for p in self.profiles() if p.id == pid), None)

    def rule_profile_id(self) -> int | None:
        if not self.installed:
            return None
        with self._ro() as c:
            r = c.execute("select outbound_id from route_rules where route_profile_id=? and name=?",
                          (self.cfg.route_profile_id, self.cfg.rule_name)).fetchone()
        return r[0] if r else None

    def route_profile_name(self) -> str:
        with self._ro() as c:
            r = c.execute("select name from route_profiles where id=?", (self.cfg.route_profile_id,)).fetchone()
        return r[0] if r else "?"

    def backup(self, tag: str, state_dir: Path) -> None:
        state_dir.mkdir(parents=True, exist_ok=True)
        dst = state_dir / f"throne.db.before-{tag}-{int(time.time())}"
        with self._ro() as src, sqlite3.connect(dst) as d:
            src.backup(d)
        olds = sorted(state_dir.glob("throne.db.before-*"), key=lambda p: p.stat().st_mtime)
        for p in olds[:-15]:      # keep the newest 15
            p.unlink(missing_ok=True)

    def _shift(self, c, rp: int, start: int, delta: int) -> None:
        # UNIQUE(route_profile_id, rule_order): negate first, then set the final values
        c.execute("update route_rules set rule_order=-(rule_order+?)-1000 where route_profile_id=? and rule_order>=?",
                  (delta, rp, start))
        c.execute("update route_rules set rule_order=-(rule_order+1000) where route_profile_id=? and rule_order<=-1000",
                  (rp,))

    def rule_add(self, pid: int) -> None:
        rp, name = self.cfg.route_profile_id, self.cfg.rule_name
        with self._rw() as c:
            if c.execute("select 1 from route_rules where route_profile_id=? and name=?", (rp, name)).fetchone():
                c.execute("update route_rules set outbound_id=? where route_profile_id=? and name=?", (pid, rp, name))
                return
            # right before the first "direct" rule, after the explicit route-to-profile rules
            pos = c.execute("select min(rule_order) from route_rules where route_profile_id=? and action='route' "
                            "and outbound_id=-2", (rp,)).fetchone()[0]
            if pos is None:
                pos = (c.execute("select max(rule_order) from route_rules where route_profile_id=?",
                                 (rp,)).fetchone()[0] or 0) + 1
            else:
                self._shift(c, rp, pos, 1)
            cols = [r[1] for r in c.execute("pragma table_info(route_rules)")]
            tmpl = c.execute("select * from route_rules where route_profile_id=? and action='route' "
                             "order by rule_order limit 1", (rp,)).fetchone()
            if tmpl is None:
                raise OpError("Throne route profile has no rule to copy the format from")
            row = dict(zip(cols, tmpl))
            for k in cols:
                if k.endswith("_json"):
                    row[k] = "[]"
            row.update(route_profile_id=rp, rule_order=pos, name=name, action="route", outbound_id=pid,
                       domain_suffix_json=json.dumps(self.cfg.domains_suffix), invert=0,
                       ip_is_private=0, source_ip_is_private=0)
            c.execute(f"insert into route_rules ({','.join(cols)}) values ({','.join('?' * len(cols))})",
                      [row[k] for k in cols])

    def rule_remove(self) -> None:
        rp, name = self.cfg.route_profile_id, self.cfg.rule_name
        with self._rw() as c:
            r = c.execute("select rule_order from route_rules where route_profile_id=? and name=?", (rp, name)).fetchone()
            if not r:
                return
            c.execute("delete from route_rules where route_profile_id=? and name=?", (rp, name))
            self._shift(c, rp, r[0] + 1, -1)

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
        env.setdefault("DISPLAY", ":1")
        env.setdefault("XAUTHORITY", f"/run/user/{os.getuid()}/gdm/Xauthority")
        env.pop("CLAUDE_LOCK_GUI", None)
        subprocess.Popen([str(exe), "-appdata"], cwd=self.cfg.throne_dir, env=env, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(160):
            if system.port_listening(self.cfg.proxy_port):
                return
            time.sleep(0.25)
        raise OpError(f"Throne started but port {self.cfg.proxy_port} did not open within 40 s")
