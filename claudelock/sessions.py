"""Claude Code sessions: who is running, what each one is doing, freezing, killing and resuming them.

Claude Code writes ~/.claude/sessions/<pid>.json for every live process (session id, folder, status
busy/idle, entrypoint) and the conversation to ~/.claude/projects/<folder>/<session id>.jsonl.
Those two files tell us, without asking Claude, whether a session was in the middle of a task."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import system
from .config import STATE_DIR, Config

HOME = Path.home()
CLAUDE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR", HOME / ".claude"))
SESSIONS_DIR = CLAUDE_DIR / "sessions"
PROJECTS_DIR = CLAUDE_DIR / "projects"
INTERRUPTED = STATE_DIR / "interrupted.json"     # sessions we killed, waiting to be resumed
FROZEN = STATE_DIR / "frozen.json"               # {"since": t, "pids": [...]}
RESUMES = STATE_DIR / "resumes.json"             # resume history per session id (loop guard)


@dataclass
class Session:
    pid: int | None
    id: str = ""
    cwd: str = ""
    name: str = ""
    title: str = ""
    entrypoint: str = ""           # "cli" | "claude-vscode" | ...
    status: str = ""               # Claude's own: "busy" | "idle" | "" (unknown)
    frozen: bool = False
    started: float = 0
    updated: float = 0
    last_prompt: str = ""
    mid_task: bool = False         # the transcript ends with work still pending
    tokens_in: int = 0
    tokens_out: int = 0
    context: int = 0               # tokens in the context window at the last answer
    model: str = ""
    transcript: str = ""

    @property
    def where(self) -> str:
        return "VS Code" if "vscode" in self.entrypoint else "terminal" if self.entrypoint in ("cli", "") else self.entrypoint

    @property
    def short_cwd(self) -> str:
        return self.cwd.replace(str(HOME), "~", 1)

    @property
    def label(self) -> str:
        return self.title or self.name or Path(self.cwd).name or self.id[:8]

    @property
    def working(self) -> bool:
        return self.status == "busy" or self.mid_task

    def to_dict(self) -> dict:
        d = asdict(self)
        d.update(where=self.where, label=self.label, working=self.working)
        return d


# ---------- transcripts ----------
def transcript_path(sid: str, cwd: str) -> Path | None:
    if not sid:
        return None
    p = PROJECTS_DIR / re.sub(r"[^A-Za-z0-9]", "-", cwd) / f"{sid}.jsonl"
    if p.exists():
        return p
    hits = list(PROJECTS_DIR.glob(f"*/{sid}.jsonl"))
    return hits[0] if hits else None


_TCACHE: dict[str, tuple[tuple, dict]] = {}


def transcript_info(path: Path) -> dict:
    """Title, last prompt, token totals, model and whether the last turn finished. Cached by size+mtime."""
    try:
        st = path.stat()
    except OSError:
        return {}
    key = (st.st_size, st.st_mtime)
    hit = _TCACHE.get(str(path))
    if hit and hit[0] == key:
        return hit[1]
    info = {"title": "", "last_prompt": "", "tokens_in": 0, "tokens_out": 0, "context": 0, "model": "", "mid_task": False}
    seen: set = set()
    last = None                                # the last user/assistant entry
    try:
        with path.open(errors="replace") as f:
            for ln in f:
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                t = d.get("type")
                if t in ("ai-title", "custom-title", "summary"):
                    info["title"] = d.get("customTitle") or d.get("aiTitle") or d.get("summary") or info["title"]
                elif t == "last-prompt":
                    info["last_prompt"] = d.get("lastPrompt") or d.get("prompt") or info["last_prompt"]
                elif t in ("user", "assistant") and not d.get("isSidechain"):
                    m = d.get("message") or {}
                    if t == "assistant":
                        mid = m.get("id")
                        u = m.get("usage") or {}
                        if mid and mid not in seen:
                            seen.add(mid)
                            info["tokens_in"] += (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                                                  + u.get("cache_creation_input_tokens", 0))
                            info["tokens_out"] += u.get("output_tokens", 0)
                            info["context"] = (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                                               + u.get("cache_creation_input_tokens", 0) + u.get("output_tokens", 0))
                        info["model"] = m.get("model") or info["model"]
                    elif not d.get("isMeta"):
                        c = m.get("content")
                        text = c if isinstance(c, str) else " ".join(
                            x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text") if isinstance(c, list) else ""
                        if text and not text.startswith("<") and "[Request interrupted" not in text:
                            info["last_prompt"] = text
                    if not d.get("isMeta"):
                        last = d
    except OSError:
        return {}
    info["mid_task"] = _unfinished(last)
    info["last_prompt"] = " ".join(info["last_prompt"].split())[:300]
    _TCACHE[str(path)] = (key, info)
    return info


def _unfinished(d: dict | None) -> bool:
    """True when the conversation stopped with Claude still owing an answer."""
    if not d:
        return False
    m = d.get("message") or {}
    if d.get("type") == "assistant":
        return m.get("stop_reason") not in ("end_turn", "stop_sequence", "max_tokens", "refusal")
    c = m.get("content")
    text = c if isinstance(c, str) else " ".join(
        x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text") if isinstance(c, list) else ""
    if "[Request interrupted by user" in text:      # the user pressed Esc: not ours to resume
        return False
    return True                                     # a prompt or a tool result with no answer yet


# ---------- live sessions ----------
def _meta(pid: int) -> dict:
    try:
        return json.loads((SESSIONS_DIR / f"{pid}.json").read_text())
    except (OSError, ValueError):
        return {}


def _proc_state(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return ""


def _from_meta(pid: int | None, m: dict, cwd: str = "") -> Session:
    s = Session(pid=pid, id=m.get("sessionId", ""), cwd=m.get("cwd") or cwd, name=m.get("name", ""),
                entrypoint=m.get("entrypoint", ""), status=m.get("status", ""),
                started=(m.get("startedAt") or 0) / 1000, updated=(m.get("updatedAt") or 0) / 1000)
    tp = transcript_path(s.id, s.cwd)
    if tp:
        s.transcript = str(tp)
        for k, v in transcript_info(tp).items():
            setattr(s, k, v)
    return s


def live() -> list[Session]:
    res = []
    for pid in system.claude_pids():
        m = _meta(pid)
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            cwd = ""
        s = _from_meta(pid, m, cwd)
        if not s.started:
            try:
                s.started = os.stat(f"/proc/{pid}").st_mtime
            except OSError:
                pass
        s.frozen = _proc_state(pid) == "T"
        res.append(s)
    res.sort(key=lambda s: -s.started)
    return res


def orphans() -> list[Session]:
    """Sessions whose process died without cleaning up while Claude said it was busy (crash, OOM, kill -9)."""
    res = []
    try:
        files = list(SESSIONS_DIR.glob("*.json"))
    except OSError:
        return res
    for f in files:
        if not f.stem.isdigit() or os.path.exists(f"/proc/{f.stem}"):
            continue
        m = _meta(int(f.stem))
        if m.get("status") == "busy" and time.time() - (m.get("updatedAt") or 0) / 1000 < 86400:
            s = _from_meta(None, m)
            if s.mid_task:
                res.append(s)
    return res


# ---------- interrupted (killed by us) ----------
def _load(p: Path, default):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def _save(p: Path, d) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    tmp.replace(p)


def interrupted() -> list[dict]:
    return _load(INTERRUPTED, [])


def remember(sessions: list[Session], why: str, auto: bool) -> None:
    """Keep the sessions about to be killed so they can be resumed; auto=True lets the watchdog do it."""
    cur = {d["id"]: d for d in interrupted() if d.get("id")}
    for s in sessions:
        if not s.id:
            continue
        cur[s.id] = {"id": s.id, "cwd": s.cwd, "label": s.label, "where": s.where, "entrypoint": s.entrypoint,
                     "working": s.working, "last_prompt": s.last_prompt, "killed": time.time(), "why": why,
                     "auto": auto and s.working}
    _save(INTERRUPTED, sorted(cur.values(), key=lambda d: -d["killed"])[:30])


def forget(sid: str) -> None:
    _save(INTERRUPTED, [d for d in interrupted() if d.get("id") != sid])


# ---------- freeze / thaw / kill ----------
def frozen_state() -> dict:
    return _load(FROZEN, {})


def freeze() -> list[int]:
    """SIGSTOP every Claude process not already stopped. A stopped process sends nothing at all."""
    done = []
    for pid in system.claude_pids():
        if _proc_state(pid) == "T":
            continue
        try:
            os.kill(pid, signal.SIGSTOP)
            done.append(pid)
        except OSError:
            pass
    if done:
        st = frozen_state()
        st.setdefault("since", time.time())
        st["pids"] = sorted(set(st.get("pids", [])) | set(done))
        _save(FROZEN, st)
    return done


def thaw() -> int:
    """SIGCONT the processes we stopped (and any Claude process left stopped)."""
    alive = set(system.claude_pids())
    pids = (set(frozen_state().get("pids", [])) & alive) | {p for p in alive if _proc_state(p) == "T"}
    n = 0
    for pid in pids:
        try:
            os.kill(pid, signal.SIGCONT)
            n += 1
        except OSError:
            pass
    FROZEN.unlink(missing_ok=True)
    return n


def kill(pids: list[int] | None = None) -> int:
    """SIGTERM (after SIGCONT, so a frozen process can handle it), then SIGKILL what is left."""
    everything = pids is None
    pids = system.claude_pids() if pids is None else pids
    for pid in pids:
        for sig in (signal.SIGCONT, signal.SIGTERM):
            try:
                os.kill(pid, sig)
            except OSError:
                pass
    if pids:
        time.sleep(2)
        alive = set(system.claude_pids())
        for pid in pids:
            if pid in alive:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
    if everything or not system.claude_pids():
        FROZEN.unlink(missing_ok=True)
    return len(pids)


# ---------- resume ----------
def claude_bin() -> str:
    for c in (shutil.which("claude"), str(HOME / ".local/bin/claude")):
        if c and os.access(c, os.X_OK):
            return c
    vs = sorted((HOME / ".local/share/claude/versions").glob("*"), key=lambda p: p.stat().st_mtime)
    if vs:
        return str(vs[-1])
    raise system.OpError("The claude command was not found")


def _has_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _scope(cmd: list[str]) -> list[str]:
    """Run outside our own cgroup, so restarting the watchdog never takes resumed sessions with it."""
    if shutil.which("systemd-run"):
        return ["systemd-run", "--user", "--scope", "--collect", "-q", *cmd]
    return cmd


def resume_mode(cfg: Config) -> str:
    m = cfg.resume_in
    if m != "auto":
        return m
    if _has_display():
        for t in ("gnome-terminal", "konsole", "kgx", "ptyxis", "kitty", "alacritty", "xterm"):
            if shutil.which(t):
                return t
    return "tmux"


def resume(sid: str, cwd: str, cfg: Config, prompt: str | None = None, label: str = "") -> str:
    """Open the session again in a terminal (or tmux) and tell Claude to carry on."""
    if not os.path.isdir(cwd):
        raise system.OpError(f"The session's folder is gone: {cwd}")
    claude = claude_bin()
    cmd = [claude, "--resume", sid]
    if prompt:
        cmd.append(prompt)
    shell = os.environ.get("SHELL") or "/bin/bash"
    inner = f"{shlex.join(cmd)}; echo; echo '[claude-lock] Claude exited. This shell stays open.'; exec {shlex.quote(shell)} -i"
    title = f"Claude · {label or Path(cwd).name}"
    mode = resume_mode(cfg)
    tname = "claude-" + re.sub(r"[^A-Za-z0-9_-]", "", (label or Path(cwd).name))[:20] + "-" + sid[:6]

    if mode.startswith("tmux"):
        if not shutil.which("tmux"):
            raise system.OpError("tmux is not installed")
        r = system.run(_scope(["tmux", "new-session", "-d", "-s", tname, "-c", cwd, shell, "-lc", inner]), 15)
        if r.returncode != 0:
            raise system.OpError(f"tmux failed: {r.stderr.strip()}")
        where = f"tmux session {tname}"
        if mode == "tmux+terminal" and _has_display():
            _open_terminal(["tmux", "attach", "-t", tname], cwd, title)
            where += " (opened in a terminal)"
    else:
        _open_terminal([shell, "-lc", inner], cwd, title, mode)
        where = "a new terminal"
    _note_resume(sid)
    forget(sid)
    return f"Resumed {label or sid[:8]} in {where}"


def _open_terminal(argv: list[str], cwd: str, title: str, term: str | None = None) -> None:
    order = [term] if term and term not in ("auto", "tmux", "tmux+terminal") else []
    order += ["gnome-terminal", "konsole", "kgx", "ptyxis", "kitty", "alacritty", "xterm"]
    for t in order:
        if not shutil.which(t):
            continue
        if t == "gnome-terminal":
            cmd = [t, f"--working-directory={cwd}", f"--title={title}", "--", *argv]
        elif t == "konsole":
            cmd = [t, "--workdir", cwd, "-p", f"tabtitle={title}", "-e", *argv]
        elif t in ("kgx", "ptyxis"):
            cmd = [t, f"--working-directory={cwd}", "--", *argv]
        elif t == "kitty":
            cmd = [t, "--directory", cwd, "--title", title, *argv]
        elif t == "alacritty":
            cmd = [t, "--working-directory", cwd, "--title", title, "-e", *argv]
        else:
            cmd = [t, "-T", title, "-e", *argv]
        subprocess.Popen(_scope(cmd), cwd=cwd, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    raise system.OpError("No terminal emulator found (set resume_in = \"tmux\")")


def _note_resume(sid: str) -> None:
    h = _load(RESUMES, {})
    now = time.time()
    h[sid] = [t for t in h.get(sid, []) if now - t < 1800] + [now]
    h = {k: v for k, v in h.items() if any(now - t < 86400 for t in v)}
    _save(RESUMES, h)


def recent_resumes(sid: str) -> int:
    return len([t for t in _load(RESUMES, {}).get(sid, []) if time.time() - t < 1800])
