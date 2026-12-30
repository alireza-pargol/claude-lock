"""What Claude Code runs for "Control sessions from the phone": its hooks, started inside every session.

    remote_hook.py listen DIR   (SessionStart, Stop, ConfigChange; asyncRewake) waits for a message to this session
    remote_hook.py ask DIR      (PermissionRequest) offers a question or an approval to the phone as well
    remote_hook.py halt DIR     (PreToolUse, PostToolUse) stops the turn when Stop was pressed on the phone

It stands alone: only the standard library and nothing of claudelock, because it starts often and must be quick.
Every problem ends in "no opinion" (exit 0, no output): the session then behaves as if this were not here.
The other side is remote.py; they meet in DIR:

    on                      there while the feature is switched on; without it every hook leaves
    asks/ID.json, .lock     a question that is open right now; the hook holds the lock while it waits
    answers/ID.json         the answer to it
    listen/SID.PID.lock     held by the one listener of a session
    inbox/SID/*.json        messages for a session
    halt/SID.json           stop this session's turn
"""
import json
import os
import re
import secrets
import sys
import time

# people sit in front of these; `claude -p` and SDK programs must never be kept waiting by a listener
PEOPLE = ("cli", "claude-vscode", "claude-desktop")
CLAUDE = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
WINDOWS = os.name == "nt"


def read(path):
    for _ in range(20):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except PermissionError:                        # Windows: somebody is replacing it this moment
            time.sleep(0.02)
        except (OSError, ValueError):
            return None
    return None


def write(path, d):
    tmp = path + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, path)


def drop(*paths):
    for p in paths:
        try:
            os.unlink(p)
        except OSError:
            pass


def hold(path, seconds=1.0):
    """An open file whose lock is ours until this process ends, or None. Retried: the phone API tries the same
    lock for an instant to see whether anybody is there."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    end = time.monotonic() + seconds
    while True:
        try:
            if WINDOWS:
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if time.monotonic() >= end:
                os.close(fd)
                return None
            time.sleep(0.05)


# ---------- the session this hook belongs to ----------
def parents():
    """Our ancestors, nearest first (Linux)."""
    pid, res = os.getpid(), []
    while pid > 1 and len(res) < 12:
        try:
            with open(f"/proc/{pid}/stat") as f:
                pid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
        res.append(pid)
    return res


def note(pid):
    return read(os.path.join(CLAUDE, "sessions", f"{pid}.json")) or {}


def claude_pid(sid):
    """The Claude process that started us."""
    for pid in parents():
        if note(pid).get("sessionId") == sid:
            return pid
    best = (0, None)
    try:
        names = os.listdir(os.path.join(CLAUDE, "sessions"))
    except OSError:
        return None
    for n in names:
        if n.endswith(".json") and n[:-5].isdigit():
            d = note(n[:-5])
            if d.get("sessionId") == sid and (d.get("updatedAt") or 0) >= best[0]:
                best = (d.get("updatedAt") or 0, int(n[:-5]))
    return best[1]


def alive(pid):
    if WINDOWS:
        import ctypes
        k = ctypes.WinDLL("kernel32")
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x1000, False, int(pid))     # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k.CloseHandle(ctypes.c_void_p(h))
        return code.value == 259                       # STILL_ACTIVE
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] not in "ZX"
    except (OSError, IndexError):
        return False


def status(pid, sid):
    """Claude's own word: idle, busy, waiting; "" when it says nothing; None when the session is gone (a killed one
    leaves its note behind)."""
    d = note(pid) if pid and alive(pid) else {}
    return (d.get("status") or "") if d.get("sessionId") == sid else None


# ---------- listen ----------
def take(base, sid, pid):
    """Every message waiting for this process, oldest first."""
    box = os.path.join(base, "inbox", sid)
    try:
        names = sorted(n for n in os.listdir(box) if n.endswith(".json"))
    except OSError:
        return []
    got = []
    for n in names:
        src = os.path.join(box, n)
        d = read(src)
        if not d or d.get("pid") not in (None, pid):
            continue
        try:
            os.replace(src, src + ".taken")            # ours now, whoever else is looking
        except OSError:
            continue
        got.append((src + ".taken", d))
    return got


def words(msgs):
    """How Claude is told. Claude Code shows it as the feedback of a hook, and Claude rightly does not take that for
    the user's approval of a risky step. A question does count: its answer is the user's own (see ask)."""
    where = "on this computer" if all(m.get("via") == "computer" for m in msgs) else "on their own paired phone"
    what = "this message" if len(msgs) == 1 else f"these {len(msgs)} messages"
    how = " (for a step that needs their approval, ask with AskUserQuestion; they can answer it there)"
    return f"The user sent {what} from the Claude Lock app {where}{how}:\n\n" + "\n\n".join(m["text"] for m in msgs)


def listen(base, d):
    sid, pid, end = d["session_id"], None, time.monotonic() + 10
    while not pid and time.monotonic() < end:          # at its start a session has not written its note yet
        pid = claude_pid(sid)
        if not pid:
            time.sleep(0.25)
    if not pid or hold(os.path.join(base, "listen", f"{sid}.{pid}.lock")) is None:
        return 0
    away = 0
    while os.path.exists(os.path.join(base, "on")):
        st = status(pid, sid)
        away = away + 1 if st is None else 0
        if away > 20:                                  # ended, or /clear made it another session
            break
        # only between two turns: in the middle of one Claude would find the message among tool results,
        # where it rightly does not take orders from
        if st in ("idle", ""):
            got = take(base, sid, pid)
            if got:
                sys.stderr.write(words([m for _, m in got]) + "\n")
                sys.stderr.flush()
                drop(*(p for p, _ in got))
                return 2
        time.sleep(0.5)
    return 0


# ---------- ask ----------
class Transcript:
    """Has the tool call we ask about been settled at the computer? Its result then is in the conversation."""

    def __init__(self, path, tool, data):
        self.path, self.tool, self.data, self.ids, self.at = path, tool, data, set(), 0
        try:
            self.at = max(0, os.path.getsize(path) - 400_000)
        except OSError:
            pass

    def settled(self):
        try:
            if os.path.getsize(self.path) <= self.at:
                return False
            with open(self.path, "rb") as f:
                f.seek(self.at)
                new = f.read()
        except OSError:
            return False
        end = new.rfind(b"\n") + 1
        self.at += end
        for ln in new[:end].splitlines():
            if b'"tool_use' not in ln:                 # tool_use, tool_use_id
                continue
            try:
                blocks = (json.loads(ln).get("message") or {}).get("content")
            except (ValueError, AttributeError):
                continue
            for b in blocks if isinstance(blocks, list) else ():
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and b.get("name") == self.tool and self.same(b.get("input")):
                    self.ids.add(b.get("id"))
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in self.ids:
                    self.ids.discard(b.get("tool_use_id"))
                    if not self.ids:
                        return True
        return False

    def same(self, data):
        """Claude Code fills in defaults before it asks, so only what both have must be equal."""
        return isinstance(data, dict) and all(self.data.get(k) == v for k, v in data.items() if k in self.data
                                              and not isinstance(v, (list, dict)))


def decision(d, a):
    """Our answer in the words of the PermissionRequest hook."""
    tool, data, said = d.get("tool_name"), d.get("tool_input") or {}, (a.get("say") or "").strip()
    if a.get("yes"):
        res = {"behavior": "allow"}
        if tool == "AskUserQuestion":
            res["updatedInput"] = {**data, "answers": a.get("answers") or {}}
        elif tool == "ExitPlanMode":                   # without its input Claude Code does not count the answer
            res["updatedInput"] = data
        rules = d.get("permission_suggestions") or []
        n = a.get("always")
        if isinstance(n, int) and 0 <= n < len(rules):  # only what Claude Code itself suggested
            res["updatedPermissions"] = [rules[n]]
        return res
    msg = {"AskUserQuestion": "The user closed this question on their phone without answering it.",
           "ExitPlanMode": "The user read this plan on their phone and did not approve it."}.get(
        tool, "The user denied this on their phone.")
    res = {"behavior": "deny", "message": msg + (f" They said: {said}" if said else "")}
    if a.get("stop"):
        res["interrupt"] = True
    return res


def ask(base, d):
    sid, tool = d["session_id"], d.get("tool_name") or "?"
    aid = "ask-" + secrets.token_hex(6)
    path, reply = os.path.join(base, "asks", aid + ".json"), os.path.join(base, "answers", aid + ".json")
    lock = path[:-5] + ".lock"
    fd = hold(lock)
    pid = claude_pid(sid)
    log = Transcript(d.get("transcript_path") or "", tool, d.get("tool_input") or {})
    write(path, {"id": aid, "session": sid, "pid": pid, "tool": tool, "input": d.get("tool_input") or {},
                 "always": d.get("permission_suggestions") or [], "cwd": d.get("cwd") or "", "at": time.time()})
    seen, calm, t0, n = False, 0, time.monotonic(), 0
    try:
        while os.path.exists(os.path.join(base, "on")):
            a = read(reply)
            if a is not None:
                sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                                                    "decision": decision(d, a)}}))
                sys.stdout.flush()
                break
            st = status(pid, sid)
            if st == "waiting":
                seen, calm = True, 0
            elif st is None or seen or st == "idle" and time.monotonic() - t0 > 5:
                calm += 1
            if calm >= 4:                              # answered at the computer, or the session is gone
                break
            n += 1
            if n % 4 == 0 and log.settled():
                break
            time.sleep(0.25)
    finally:
        drop(path, reply)
        if fd is not None:
            os.close(fd)
        drop(lock)
    return 0


# ---------- halt ----------
def halt(base, d):
    if os.path.exists(os.path.join(base, "halt", d["session_id"] + ".json")):
        why = "The user pressed Stop on their phone"
        res = {"continue": False, "stopReason": why}
        if d.get("hook_event_name") == "PreToolUse":   # and what was already lined up does not run either
            res["hookSpecificOutput"] = {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                         "permissionDecisionReason": why}
        sys.stdout.write(json.dumps(res))
        sys.stdout.flush()
    return 0


def main(argv):
    try:
        what, base = argv
        d = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        if (os.environ.get("CLAUDE_CODE_ENTRYPOINT") not in PEOPLE or not os.path.exists(os.path.join(base, "on"))
                or not re.fullmatch(r"[0-9A-Za-z-]{8,64}", d.get("session_id") or "")):
            return 0
        for s in (sys.stdout, sys.stderr):
            s.reconfigure(encoding="utf-8", errors="replace", newline="\n")
        return {"listen": listen, "ask": ask, "halt": halt}[what](base, d)
    except KeyboardInterrupt:
        return 0
    except Exception:                                  # noqa: BLE001  (never in the way of a session)
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
