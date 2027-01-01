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

from . import files, system
from .config import STATE_DIR, Config

HOME = Path.home()
CLAUDE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR", HOME / ".claude"))
SESSIONS_DIR = CLAUDE_DIR / "sessions"
PROJECTS_DIR = CLAUDE_DIR / "projects"
INTERRUPTED = STATE_DIR / "interrupted.json"     # sessions we killed, waiting to be resumed
DISMISSED = STATE_DIR / "dismissed.json"         # taken off that list by hand: {id: when}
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
        return "VS Code" if "vscode" in self.entrypoint else "terminal" if self.entrypoint in ("cli", "") \
            else "desktop app" if self.entrypoint == "claude-desktop" else self.entrypoint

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
        with path.open(encoding="utf-8", errors="replace") as f:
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
        return json.loads(files.read_text(SESSIONS_DIR / f"{pid}.json"))
    except (OSError, ValueError):
        return {}


def _proc_state(pid: int) -> str:
    return system.proc_state(pid)


def _signal(pid: int, what: str) -> None:
    """what: stop (freeze) | cont (thaw) | term | kill. Raises OSError when it did not work."""
    if system.WINDOWS:
        return system.proc_signal(pid, what)
    os.kill(pid, {"stop": signal.SIGSTOP, "cont": signal.SIGCONT, "term": signal.SIGTERM, "kill": signal.SIGKILL}[what])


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
        s = _from_meta(pid, m, "" if m.get("cwd") else system.proc_cwd(pid))
        if not s.started:
            s.started = system.proc_started(pid)
        s.frozen = is_frozen(pid)
        res.append(s)
    res.sort(key=lambda s: -s.started)
    return res


def orphans() -> list[Session]:
    """Sessions whose process died without cleaning up while Claude said it was busy (crash, OOM, kill -9)."""
    res, gone = [], _load(DISMISSED, {})
    try:
        files = list(SESSIONS_DIR.glob("*.json"))
    except OSError:
        return res
    for f in files:
        if not f.stem.isdigit():
            continue
        m = _meta(int(f.stem))
        if system.pid_alive(int(f.stem), *([m.get("procStart")] if system.WINDOWS else [])):
            continue
        at = (m.get("updatedAt") or 0) / 1000
        if m.get("status") == "busy" and time.time() - at < 86400 and at > gone.get(m.get("sessionId"), 0):
            s = _from_meta(None, m)
            if s.mid_task:
                res.append(s)
    return res


# ---------- interrupted (killed by us) ----------
def _load(p: Path, default):
    try:
        return json.loads(files.read_text(p))
    except (OSError, ValueError):
        return default


def _save(p: Path, d) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    files.write_text(tmp, json.dumps(d, ensure_ascii=False, indent=1))
    files.replace(tmp, p)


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


def dismiss(sids: list[str]) -> None:
    """Off the list for good. The conversation stays, and a session that is interrupted again later is listed again.
    Also noted for those we killed: Claude's own note of them may still say busy, and they would come back as died."""
    now = time.time()
    _save(DISMISSED, {**{k: t for k, t in _load(DISMISSED, {}).items() if now - t < 2 * 86400}, **dict.fromkeys(sids, now)})
    _save(INTERRUPTED, [d for d in interrupted() if d.get("id") not in sids])


# ---------- freeze / thaw / kill ----------
def frozen_state() -> dict:
    return _load(FROZEN, {})


def _cgroup(pid: int) -> Path | None:
    try:
        for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines():
            if line.startswith("0::"):
                return Path("/sys/fs/cgroup" + line[3:])
    except OSError:
        pass
    return None


def _unit(pid: int) -> str:
    return f"claude-lock-{pid}.scope"


def _cg_frozen(pid: int) -> bool:
    """True when pid sits frozen in its own claude-lock scope (cgroup v2 freezer)."""
    cg = _cgroup(pid)
    if not cg or cg.name != _unit(pid):
        return False
    try:
        return (cg / "cgroup.freeze").read_text().strip() == "1"
    except OSError:
        return False


def _cg_freeze(pid: int, on: bool) -> bool:
    """Freeze or thaw pid with the cgroup v2 freezer, after moving it into a scope of its own.

    Why not SIGSTOP: a stopped foreground job is reported to the shell that started it, which then
    takes the terminal back. Claude Code's mouse tracking is still on in the terminal, so every mouse
    move lands at the shell prompt as "35;97;25M..." garbage, and after SIGCONT Claude only runs in the
    background (the shell owns the terminal) until someone types fg. A cgroup freeze is invisible to
    the parent shell: the terminal stays Claude's, input just waits until it is thawed."""
    unit = _unit(pid)
    cg = _cgroup(pid)
    if not cg:
        return False
    if cg.name != unit:
        if not on:
            return False
        r = system.run(["busctl", "--user", "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                        "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))",
                        unit, "fail", "3", "PIDs", "au", "1", str(pid),
                        "Description", "s", "Claude Code session (Claude Lock)",
                        "CollectMode", "s", "inactive-or-failed", "0"], 10)
        if r.returncode != 0:
            return False
        for _ in range(40):                     # the move is a systemd job: wait for it
            cg = _cgroup(pid)
            if cg and cg.name == unit:
                break
            time.sleep(0.05)
        else:
            return False
    if system.run(["systemctl", "--user", "freeze" if on else "thaw", unit], 15).returncode != 0:
        try:                                     # systemd < 246 or a hiccup: write the knob ourselves
            (cg / "cgroup.freeze").write_text("1" if on else "0")
        except OSError:
            return False
    return _cg_frozen(pid) == on


def is_frozen(pid: int) -> bool:
    return _proc_state(pid) == "T" or _cg_frozen(pid)


def freeze(pids: list[int] | None = None) -> list[int]:
    """Freeze Claude processes not already frozen (all of them, or just pids). A frozen process
    sends nothing at all. cgroup freezer first (the terminal stays usable), SIGSTOP if that fails."""
    alive = system.claude_pids()
    done = []
    for pid in (alive if pids is None else [p for p in pids if p in alive]):
        if is_frozen(pid):
            continue
        if _cg_freeze(pid, True):
            done.append(pid)
            continue
        try:
            _signal(pid, "stop")
            done.append(pid)
        except OSError:
            pass
    if done:
        st = frozen_state()
        st.setdefault("since", time.time())
        st["pids"] = sorted(set(st.get("pids", [])) | set(done))
        _save(FROZEN, st)
    return done


def _unfreeze(pid: int) -> bool:
    ok = False
    if _cg_frozen(pid):
        ok = _cg_freeze(pid, False)
    if _proc_state(pid) == "T" or not ok:
        try:
            _signal(pid, "cont")
            ok = True
        except OSError:
            pass
    return ok


def thaw(pids: list[int] | None = None) -> int:
    """Unfreeze the processes we froze (and any Claude process left frozen); or just pids."""
    alive = set(system.claude_pids())
    every = (set(frozen_state().get("pids", [])) & alive) | {p for p in alive if is_frozen(p)}
    todo = every if pids is None else {p for p in pids if p in alive}
    n = sum(1 for pid in todo if _unfreeze(pid))
    left = sorted((set(frozen_state().get("pids", [])) - todo) & alive) if pids is not None else []
    if left:
        st = frozen_state()
        st["pids"] = left
        _save(FROZEN, st)
    else:
        files.unlink(FROZEN)
    return n


def kill(pids: list[int] | None = None) -> int:
    """SIGTERM (after unfreezing, so a frozen process can handle it), then SIGKILL what is left."""
    everything = pids is None
    pids = system.claude_pids() if pids is None else pids
    for pid in pids:
        if _cg_frozen(pid):
            _cg_freeze(pid, False)
        for what in ("cont", "term"):
            try:
                _signal(pid, what)
            except OSError:
                pass
    if pids:
        time.sleep(2)
        alive = set(system.claude_pids())
        for pid in pids:
            if pid in alive:
                try:
                    _signal(pid, "kill")
                except OSError:
                    pass
    if everything or not system.claude_pids():
        files.unlink(FROZEN)
    return len(pids)


# ---------- resume ----------
def _claude_win() -> list[str]:
    """How to start Claude Code on Windows: its own program, not npm's .cmd wrapper (cmd would mangle the
    prompt) and not the desktop app, which is called claude.exe too."""
    from .winproc import is_claude
    local, roaming = Path(os.environ.get("LOCALAPPDATA", "")), Path(os.environ.get("APPDATA", ""))

    def newest(base: Path, pattern: str) -> list[Path]:
        return sorted((p for p in base.glob(pattern) if p.is_file()), key=lambda p: -p.stat().st_mtime)
    npm = [Path(c).parent for c in (shutil.which("claude.cmd"), str(roaming / "npm/claude.cmd")) if c and os.path.isfile(c)]
    for f in (HOME / ".local/bin/claude.exe", shutil.which("claude.exe"),
              *(d / "node_modules/@anthropic-ai/claude-code/bin/claude.exe" for d in npm),
              *newest(local, "Microsoft/WinGet/Packages/Anthropic.ClaudeCode*/claude.exe"),
              *newest(HOME / ".local/share/claude/versions", "*")):
        if f and os.path.isfile(f) and is_claude(os.path.realpath(f)):
            return [str(f)]
    for d in npm:                                      # an older npm install runs on node
        js = d / "node_modules/@anthropic-ai/claude-code/cli.js"
        node = shutil.which("node", path=str(d)) or shutil.which("node")
        if js.is_file() and node:
            return [node, str(js)]
    for f in newest(roaming / "Claude/claude-code", "*/**/claude.exe"):     # the one inside the desktop app
        return [str(f)]
    raise system.OpError("The claude command was not found")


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
    """auto: inside tmux (so Claude Lock can see and answer approval prompts from the phone or
    Telegram), plus a terminal attached to it when someone may be sitting at the screen."""
    m = cfg.resume_in
    if m != "auto":
        return m
    if shutil.which("tmux"):
        return "tmux+terminal" if _has_display() else "tmux"
    if _has_display():
        for t in ("gnome-terminal", "konsole", "kgx", "ptyxis", "kitty", "alacritty", "xterm"):
            if shutil.which(t):
                return t
    raise system.OpError("No tmux and no terminal: install tmux (sudo apt install tmux)")


def resume(sid: str, cwd: str, cfg: Config, prompt: str | None = None, label: str = "", more: list[str] | None = None) -> str:
    """Open the session again in a terminal (or tmux) and tell Claude to carry on."""
    if not os.path.isdir(cwd):
        raise system.OpError(f"The session's folder is gone: {cwd}")
    title = f"Claude · {label or Path(cwd).name}"
    # -- : a message that starts with a dash is still a message
    ask = [*(["--"] if prompt.startswith("-") else []), prompt] if prompt else []
    where = _launch(sid, ["--resume", sid, *(more or []), *ask], cwd, cfg, label, title)
    _note_resume(sid)
    forget(sid)
    return f"Resumed {label or sid[:8]} in {where}"


def start(cwd: str, cfg: Config, prompt: str = "", sid: str = "", more: list[str] | None = None) -> tuple[str, str]:
    """A new session in a folder: (its id, where it opened)."""
    import uuid
    if not os.path.isdir(cwd):
        raise system.OpError(f"That folder is gone: {cwd}")
    sid = sid or str(uuid.uuid4())
    return sid, _launch(sid, ["--session-id", sid, *(more or []), *(["--", prompt] if prompt else [])], cwd, cfg, "",
                        f"Claude · {Path(cwd).name}")


def _launch(sid: str, args: list[str], cwd: str, cfg: Config, label: str, title: str) -> str:
    """Claude with these arguments in tmux, a terminal or both; returns where, for the message."""
    tname = base = "claude-" + re.sub(r"[^A-Za-z0-9_-]", "", (label or Path(cwd).name))[:20] + "-" + sid[:6]
    if system.WINDOWS:
        from . import wincon
        mode = cfg.resume_in if cfg.resume_in in ("wt", "console") else "auto"
        return wincon.launch(tname, [*_claude_win(), *args], cwd, title, mode)
    shell = os.environ.get("SHELL") or "/bin/bash"
    inner = (f"{shlex.join([claude_bin(), *args])}; echo; echo '[claude-lock] Claude exited. This shell stays open.'; "
             f"exec {shlex.quote(shell)} -i")
    mode = resume_mode(cfg)
    if not mode.startswith("tmux"):
        _open_terminal([shell, "-lc", inner], cwd, title, mode)
        return "a new terminal"
    if not shutil.which("tmux"):
        raise system.OpError("tmux is not installed")
    taken, n = _tmux_sessions(), 2                     # the shell an earlier run left open keeps its name
    while tname in taken:
        tname, n = f"{base}-{n}", n + 1
    r = system.run(_scope(["tmux", "new-session", "-d", "-s", tname, "-c", cwd, shell, "-lc", inner]), 15)
    if r.returncode != 0:
        raise system.OpError(f"tmux failed: {r.stderr.strip()}")
    where = f"tmux session {tname}"
    if mode == "tmux+terminal" and _has_display():
        _open_terminal(["tmux", "attach", "-t", tname], cwd, title)
        where += " (opened in a terminal)"
    return where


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


# ---------- approval prompts in resumed sessions ----------
# Claude Code asks before risky steps, even in auto mode. A resumed session nobody watches would
# wait forever, so the prompt is read from its tmux pane (Windows: its console window) and answered from
# the app, phone or bot.
_PROMPT_Q = re.compile(r"(Do you want to|Do you trust|Would you like to|Allow .* to|Proceed\?)", re.I)
_PROMPT_OPT = re.compile(r"^\s*[❯>]?\s*1\.\s+\S")
_BOX = re.compile(r"^[\s│┃|╭╮╰╯─━┌┐└┘]+|[\s│┃|╭╮╰╯─━┌┐└┘]+$")


def _screens() -> list[tuple[str, str]]:
    """(name, visible text) of every session we opened."""
    if system.WINDOWS:
        from . import wincon
        return sorted(wincon.screens().items())
    return [(name, system.out(["tmux", "capture-pane", "-p", "-J", "-t", f"={name}:", "-S", "-60"], 5))
            for name in _tmux_sessions()]


def _tmux_sessions() -> list[str]:
    if not shutil.which("tmux"):
        return []
    out = system.out(["tmux", "list-sessions", "-F", "#{session_name}"], 5)
    return [n for n in out.splitlines() if n.startswith("claude-")]


def prompts() -> list[dict]:
    """Approval prompts waiting in the sessions we opened: [{id, label, question, options}]."""
    res = []
    for name, text in _screens():
        lines = [_BOX.sub("", ln) for ln in text.splitlines()]
        lines = [ln for ln in lines if ln.strip()]
        tail = lines[-30:]
        qi = max((i for i, ln in enumerate(tail) if _PROMPT_Q.search(ln)), default=None)
        if qi is None:
            continue
        opts = [ln.strip().lstrip("❯>").strip() for ln in tail[qi + 1:] if re.match(r"^\s*[❯>]?\s*\d\.\s", ln)]
        if not opts or not any(_PROMPT_OPT.match(ln) for ln in tail[qi + 1:]):
            continue
        start = max(0, qi - 8)
        question = "\n".join(ln.strip() for ln in tail[start:qi + 1])
        label = name.removeprefix("claude-").rsplit("-", 1)[0] or name
        res.append({"id": name, "label": label, "question": question[-1200:], "options": opts[:4],
                    "key": hashlib_short(name + question)})
    return res


def answer(tmux_name: str, yes: bool) -> str:
    """Approve (Enter on the highlighted "Yes") or deny (Esc) the prompt in one of our sessions."""
    if not re.fullmatch(r"claude-[A-Za-z0-9_-]+", tmux_name) or \
            not system.WINDOWS and tmux_name not in _tmux_sessions():
        raise system.OpError("No such session waiting for an answer")
    if not any(p["id"] == tmux_name for p in prompts()):
        raise system.OpError("That session is no longer waiting for an answer")
    if system.WINDOWS:
        from . import wincon
        wincon.press(tmux_name, "Enter" if yes else "Escape")
        return "Approved" if yes else "Denied: Claude is told not to do it"
    r = system.run(["tmux", "send-keys", "-t", f"={tmux_name}:", "Enter" if yes else "Escape"], 5)
    if r.returncode != 0:
        raise system.OpError(f"tmux: {r.stderr.strip()}")
    return "Approved" if yes else "Denied: Claude is told not to do it"


def hashlib_short(text: str) -> str:
    import hashlib
    return hashlib.sha1(text.encode()).hexdigest()[:10]
