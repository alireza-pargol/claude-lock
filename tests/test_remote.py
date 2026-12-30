"""Controlling sessions: the real hooks as processes of their own, a pretend Claude, the real phone API.
Everything lives in a folder of its own. Linux and Windows. Run: python tests/test_remote.py"""
import http.client
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

TMP = Path(tempfile.mkdtemp(prefix="claude-lock-remote-"))
os.environ.update(XDG_STATE_HOME=str(TMP / "state"), XDG_CONFIG_HOME=str(TMP / "config"), CLAUDE_CONFIG_DIR=str(TMP / "claude"),
                  CLAUDE_CODE_ENTRYPOINT="claude-vscode")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for x in ("claude/sessions", "claude/projects/-work-shop", "work/shop"):
    (TMP / x).mkdir(parents=True)

from claudelock import api, config, core, feed, remote, sessions, system  # noqa: E402

PY, WORK = sys.executable, str(TMP / "work/shop")
SID = "11111111-2222-4333-8444-555555555555"
failed = []


def ok(cond, what, extra=""):
    print(("  ✓ " if cond else "  ✗ ") + what + ("" if cond else f"   <<< {str(extra)[:500]}"), flush=True)
    if not cond:
        failed.append(what)


def until(f, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end:
        v = f()
        if v:
            return v
        time.sleep(0.05)
    return None


# ---------- a pretend Claude: a process that lives, its note, its transcript ----------
class Claude:
    def __init__(self, sid=SID):
        self.sid = sid
        self.p = subprocess.Popen([PY, "-c", "import time; time.sleep(300)"])
        self.log = TMP / "claude/projects/-work-shop" / f"{sid}.jsonl"
        self.log.touch()
        self.set("idle")

    def set(self, status, **more):
        f = TMP / "claude/sessions" / f"{self.p.pid}.json"
        t = f.with_suffix(".tmp")
        now = int(time.time() * 1000)
        t.write_text(json.dumps({"pid": self.p.pid, "sessionId": self.sid, "cwd": WORK, "entrypoint": "claude-vscode",
                                 "status": status, "updatedAt": now, "statusUpdatedAt": now, "startedAt": now, **more}))
        until(lambda: _replace(t, f))

    def write(self, *entries):
        with self.log.open("a", encoding="utf-8", newline="\n") as f:
            for e in entries:
                f.write(json.dumps({"timestamp": "2026-12-29T20:00:00.000Z", "sessionId": self.sid, "cwd": WORK, **e}, ensure_ascii=False) + "\n")

    def hook(self, what, **data):
        env = data.pop("env", {})
        p = subprocess.Popen([PY, "-I", "-S", str(remote.HOOK), what, str(remote.DIR)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env={**os.environ, **env}, cwd=WORK)
        p.stdin.write(json.dumps({"session_id": self.sid, "transcript_path": str(self.log), "cwd": WORK, **data}).encode())
        p.stdin.close()
        return p

    def end(self):
        self.p.kill()
        self.p.wait()


def _replace(a, b):
    try:
        os.replace(a, b)
        return True
    except PermissionError:
        return False


def done(p, seconds=8.0):
    """(exit code, stdout, stderr) of a hook that ends by itself."""
    try:
        p.wait(seconds)
    except subprocess.TimeoutExpired:
        p.kill()
        return None, "", ""
    return p.returncode, p.stdout.read().decode("utf-8"), p.stderr.read().decode("utf-8")


claudes = []
system.claude_pids = lambda: [c.p.pid for c in claudes if c.p.poll() is None]
sessions.is_frozen = lambda pid: pid in frozen
frozen: set = set()
remote.pane = lambda pid: panes.get(pid)
panes: dict = {}
sessions._screens = lambda: []
c = Claude()
claudes.append(c)

settings = TMP / "settings.json"
MINE = {"type": "command", "command": "my-own-hook"}
BEFORE = {"model": "opus", "hooks": {"Stop": [{"hooks": [MINE]}], "PreToolUse": [{"matcher": "Bash", "hooks": [MINE]}]}, "x": "سلام"}
settings.write_text(json.dumps(BEFORE, ensure_ascii=False), encoding="utf-8")
cfg = config.load()
cfg.claude_settings, cfg.remote_notify_after = str(settings), 1
config.save(cfg)
ctl = core.Controller(cfg)
read = lambda: json.loads(settings.read_text(encoding="utf-8"))  # noqa: E731

print("switching it on and off")
ok(not remote.status(cfg)["on"], "off by default")
ok(done(c.hook("listen"))[0] == 0 and done(c.hook("ask", tool_name="Bash", tool_input={}))[0] == 0, "while it is off every hook leaves at once")
real_on = remote.turn_on
remote.turn_on = lambda p, progress=None, wait=0: real_on(p, wait=0)
msg = ctl.phone_control(True)
d = read()
ok(remote.status(cfg)["ready"] and config.load().remote_sessions, "on: hooks are in place and the setting is saved")
ok(d["model"] == "opus" and d["x"] == "سلام" and d["hooks"]["Stop"][0] == BEFORE["hooks"]["Stop"][0]
   and d["hooks"]["PreToolUse"][0] == BEFORE["hooks"]["PreToolUse"][0], "everything that was there stays", d)
ctl.phone_control(True)
ok(read() == d, "switching it on twice adds nothing twice")
broken = json.loads(json.dumps(d))
broken["hooks"].pop("PermissionRequest")
settings.write_text(json.dumps(broken), encoding="utf-8")
ok(remote.status(cfg) == {"on": True, "ready": False}, "a missing hook is noticed")
settings.write_text("{ not json", encoding="utf-8")
try:
    remote.turn_on(settings)
    ok(False, "settings that cannot be read are refused")
except system.OpError:
    ok(settings.read_text(encoding="utf-8") == "{ not json", "settings that cannot be read are left alone")
settings.write_text(json.dumps({**BEFORE, "disableAllHooks": True}), encoding="utf-8")
try:
    remote.turn_on(settings)
    ok(False, "disabled hooks are refused")
except system.OpError as e:
    ok("disableAllHooks" in str(e), "it says so when all hooks are disabled")
settings.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
for win in (False, True):
    h = remote.hooks(win)
    ok(set(h) == {"SessionStart", "Stop", "ConfigChange", "PermissionRequest", "PreToolUse", "PostToolUse"}
       and all(remote._ours(x) for gs in h.values() for g in gs for x in g["hooks"]), f"hooks are recognized as ours ({'Windows' if win else 'Linux'} form)")
if os.name != "nt":
    cmd = remote.hooks(False)["Stop"][0]["hooks"][0]["command"].replace("remote_hook.py", "gone.py")
    ok(subprocess.run(["sh", "-c", cmd], input=b"{}").returncode == 0, "a deleted app does not leave a hook that blocks")
a = remote.hooks(True)["Stop"][0]["hooks"][0]
ok(subprocess.run([a["command"], *[x.replace("remote_hook.py", "gone.py") for x in a["args"]]], input=b"{}").returncode == 0, "nor on Windows")

print("who is asked")
ok(done(c.hook("listen", env={"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}))[0] == 0, "claude -p is never kept waiting")
bad = subprocess.run([PY, "-I", "-S", str(remote.HOOK), "ask", str(remote.DIR)], input=b"not json", capture_output=True)
ok(bad.returncode == 0 and not bad.stdout and not bad.stderr, "nonsense as input: no opinion, no noise")

print("messages")
srv = api.Server(("127.0.0.1", 0), api.make_handler(ctl, api._Fails()))
api.ensure_cert()
srv.secure(api.CERT, api.KEY)
threading.Thread(target=srv.serve_forever, daemon=True).start()
token = api.pair(cfg, "Test phone")["uri"].split("&t=")[1].split("&")[0]


def call(method, path, body=None, tok=token):
    h = http.client.HTTPSConnection("127.0.0.1", srv.server_address[1], timeout=40, context=ssl._create_unverified_context())
    h.request(method, path, json.dumps(body) if body is not None else None, {"Authorization": f"Bearer {tok}"})
    r = h.getresponse()
    return r.status, json.loads(r.read())


act = lambda name, **b: call("POST", f"/v1/actions/{name}", b)  # noqa: E731
state = lambda sid=SID: call("GET", f"/v1/session?id={sid}")[1]["state"]  # noqa: E731
ok(state()["reach"] == "no", "an idle session without a listener cannot be reached")
code, r = act("session-send", id=SID, text="hello")
ok(code == 409 and "Continue here" in r["message"], "and the phone is told what to do", r)
p = c.hook("listen")
ok(until(lambda: state()["reach"] == "turns"), "a listening session can")
q = c.hook("listen")
ok(done(q)[0] == 0 and p.poll() is None, "one listener per session is enough")
code, r = act("session-send", id=SID, text="  سلام\r\ndo it  ", nonce="n0n0n0n0")
rc, out, err = done(p)
ok(code == 200 and r["message"] == "Sent" and rc == 2 and err.strip().endswith("\n\nسلام\ndo it") and "paired phone" in err, "a message wakes it", (r, rc, err))
ok(act("session-send", id=SID, text="  سلام\r\ndo it  ", nonce="n0n0n0n0")[1]["message"] == "Sent" and not remote._queued(SID), "the same message twice counts once")
c.set("busy")
p = c.hook("listen")
until(lambda: state()["reach"] == "turns")
code, r = act("session-send", id=SID, text="one")
act("session-send", id=SID, text="two")
act("session-send", id=SID, text="three")
time.sleep(1.2)
line = state()["queued"]
ok("In line" in r["message"] and [x["text"] for x in line] == ["one", "two", "three"] and p.poll() is None, "messages wait while Claude works", (r, line))
ok(act("session-unsend", id=SID, message=line[1]["id"])[0] == 200 and act("session-unsend", id=SID, message=line[1]["id"])[0] == 409, "one can be taken back, once")
ok(act("session-unsend", id=SID, message="../../x")[0] == 400, "and only a message")
c.set("waiting", waitingFor="permission prompt")
time.sleep(1.2)
ok(p.poll() is None, "nor into an open question")
c.set("idle")
rc, out, err = done(p)
ok(rc == 2 and "these 2 messages" in err and err.strip().endswith("one\n\nthree"), "then they come together", err)
frozen.add(c.p.pid)
c.set("busy")
ok("frozen" in act("session-send", id=SID, text="later")[1]["message"], "a frozen session gets it when it carries on")
frozen.clear()
shutil.rmtree(remote.INBOX)
for body, code in (({"id": SID, "text": " "}, 409), ({"id": SID, "text": "x" * 20001}, 409), ({"id": SID}, 400), ({"id": "../../etc", "text": "x"}, 409),
                   ({"id": SID, "text": "x", "nonce": "../x"}, 400)):
    got = act("session-send", **body)
    ok(got[0] == code, f"refused: {str(body)[:50]}", got)

print("files with a message")


def put(data, name="a.jpg", key="k0k0k0k0", tok=token, size=None):
    h = http.client.HTTPSConnection("127.0.0.1", srv.server_address[1], timeout=20, context=ssl._create_unverified_context())
    h.request("POST", "/v1/session/file?" + urlencode({"name": name, "key": key}), data,
              {"Authorization": f"Bearer {tok}", "Content-Length": str(len(data) if size is None else size)})
    r = h.getresponse()
    return r.status, json.loads(r.read())


PIC = os.urandom(700_000)
code, r = put(PIC, "عکس من.jpg")
there = remote.FILES / "k0k0k0k0" / "عکس من.jpg"
ok(code == 200 and r["name"] == "عکس من.jpg" and there.read_bytes() == PIC, "a picture arrives byte for byte, larger than any other request", r)
ok(os.name == "nt" or there.stat().st_mode & 0o77 == 0, "only you can read it")
ok(put(PIC, "عکس من.jpg")[0] == 200 and len(list(remote.FILES.rglob("*.*"))) == 1, "sent twice, it is there once")
for name in ("../../../evil.sh", "..\\..\\evil.sh", "/etc/evil.sh"):
    ok(put(b"x", name, "evil" + str(len(name)))[1]["name"] == "evil.sh", f"a name is never a path: {name}")
ok([remote._file_name(x) for x in ("a\n- /etc/passwd", "...", "", "CON.txt", "a:b?.txt", "x" * 300 + ".pdf")] ==
   ["passwd", "file", "file", "_CON.txt", "a_b_.txt", "x" * 120 + ".pdf"], "nor a second line, nor anything Windows cannot store")
ok(put(b"x", key="../../x")[0] == 400 and put(b"")[0] == 409 and put(b"x", tok="wrong")[0] == 401, "refused: a wrong key, nothing at all, a stranger")
ok(put(b"", key="toolarge", size=remote.FILE + 1)[0] == 409 and not (remote.FILES / "toolarge").exists(), "refused before it is read: too large")
h = http.client.HTTPSConnection("127.0.0.1", srv.server_address[1], timeout=20, context=ssl._create_unverified_context())
h.request("POST", "/v1/session/file?name=half.jpg&key=halfhalf", b"x" * 1000, {"Authorization": f"Bearer {token}", "Content-Length": "5000"})
until(lambda: list(remote.FILES.glob("*.part")))
h.close()
ok(until(lambda: not list(remote.FILES.glob("*.part"))) and not (remote.FILES / "halfhalf").exists(), "half a file leaves nothing behind")
c.set("busy")
ok(act("session-send", id=SID, text="", files=["k0k0k0k0"])[0] == 200, "a file needs no words")
line = state()["queued"]
ok(line[0]["text"] == "" and line[0]["files"] == [{"id": "k0k0k0k0", "name": "عکس من.jpg"}], "in line: its name, not its path", line)
act("session-unsend", id=SID, message=line[0]["id"])
act("session-send", id=SID, text="look at this", files=["k0k0k0k0"])
act("session-send", id=SID, text="and then that")
c.set("idle")
rc, out, err = done(c.hook("listen"))
ok(rc == 2 and f"look at this\n\n{feed.ATTACHED}\n- {there}\n\nand then that" in err, "Claude is told where it is", err)
ok(feed._said("Stop hook feedback\n" + err)[1] == "look at this\n\n📎 عکس من.jpg\n\nand then that", "the conversation shows its name", feed._said("hook\n" + err))
ok("AskUserQuestion" in err.split(":\n\n")[0], "and Claude knows how to get an approval that counts")
ok(act("session-send", id=SID, text="x", files=["gone00"])[0] == 409 and act("session-send", id=SID, text="x", files=["../../x"])[0] == 400
   and act("session-send", id=SID, text="x", files="k0k0k0k0")[0] == 400 and act("session-send", id=SID, text="x", files=["k0k0k0k0"] * 11)[0] == 409, "refused: files that are not there, paths, too many")
os.utime(there.parent, (1, 1))
remote.Announcer.tidy({})
ok(not there.exists() and (remote.FILES / "evil16").exists(), "after 30 days it goes, the others stay", list(remote.FILES.iterdir()))

print("questions and approvals")
QS = [{"question": "Which color?", "header": "Color", "options": [{"label": "Red", "description": "r"}, {"label": "Blue", "description": "b"}]},
      {"question": "Which sizes?", "header": "Size", "multiSelect": True, "options": [{"label": "S"}, {"label": "M"}]}]
RULES = [{"type": "addRules", "behavior": "allow", "destination": "localSettings", "rules": [{"toolName": "Bash", "ruleContent": "npm test"}]},
         {"type": "setMode", "mode": "bypassPermissions", "destination": "session"}]


def asked(tool, data, **more):
    c.set("waiting", waitingFor="x")
    p = c.hook("ask", tool_name=tool, tool_input=data, **more)
    return p, until(lambda: next(iter(state()["asks"]), None))


verdict = lambda p: json.loads(done(p)[1])["hookSpecificOutput"]["decision"]  # noqa: E731
p, a = asked("Bash", {"command": "npm test", "description": "Run the tests"}, permission_suggestions=RULES)
ok(a["kind"] == "approval" and a["title"] == "Run the tests" and a["body"] == "npm test", "an approval arrives in words", a)
ok(a["always"] == [{"n": 0, "label": "Always allow Bash(npm test) in this project"}], "with Claude Code's own rule, but never one that ends all questions", a["always"])
s = ctl.phone_status
pr = remote.prompts(cfg)
ok(len(pr) == 1 and pr[0]["id"] == a["id"] and "npm test" in pr[0]["question"] and not pr[0]["long"], "it is in the Approve/Deny list of every UI", pr)
ok(act("session-answer", ask=a["id"], yes=True, always=1)[0] == 400, "a rule that was not offered is refused")
code, r = act("session-answer", ask=a["id"], yes=True, always=0)
ok(r["message"] == "Approved" and verdict(p) == {"behavior": "allow", "updatedPermissions": [RULES[0]]}, "approved, with the rule")
ok(act("session-answer", ask=a["id"], yes=True)[0] == 409, "answered is answered")
p, a = asked("AskUserQuestion", {"questions": QS})
ok(a["kind"] == "question" and a["questions"] == QS and not remote.prompts(cfg), "a question arrives with its choices, and is nothing to approve")
for bad in ({}, {"Which color?": "Red"}, {"Which color?": "Red", "Which sizes?": " "}):
    ok(act("session-answer", ask=a["id"], yes=True, answers=bad)[0] == 409, f"not enough: {bad}")
act("session-answer", ask=a["id"], yes=True, answers={"Which color?": "something else", "Which sizes?": "S, M", "made up": "x"})
v = verdict(p)
ok(v["updatedInput"] == {"questions": QS, "answers": {"Which color?": "something else", "Which sizes?": "S, M"}}, "answered, nothing added", v)
p, a = asked("ExitPlanMode", {"plan": "# Do it", "planFilePath": "/p.md"})
act("session-answer", ask=a["id"], yes=True)
ok(a["kind"] == "plan" and a["body"] == "# Do it" and verdict(p) == {"behavior": "allow", "updatedInput": {"plan": "# Do it", "planFilePath": "/p.md"}}, "a plan is approved")
p, a = asked("Write", {"file_path": "/work/a.txt", "content": "y" * 30000})
ok(a["cut"] and remote.prompts(cfg)[0]["long"], "what cannot be shown completely says so")
act("session-answer", ask=a["id"], yes=False, say="wrong file")
v = verdict(p)
ok(v["behavior"] == "deny" and v["message"].endswith("They said: wrong file") and "interrupt" not in v, "denied with a reason", v)
p, a = asked("Bash", {"command": "rm x"})
ok(act("approve", id=a["id"], yes=False)[1]["message"] == "Denied" and verdict(p)["behavior"] == "deny", "the Deny button of a notification")
p, a = asked("Bash", {"command": "rm x"})
c.set("busy")
rc, out, err = done(p)
ok(rc == 0 and not out and not state()["asks"], "answered at the computer: the question is gone", (rc, out))
c.write({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t9", "name": "Bash", "input": {"command": "rm y"}}]}})
p, a = asked("Bash", {"command": "rm y"})
c.write({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t9", "content": "ok"}]}})
rc, out, err = done(p)
ok(rc == 0 and not out, "also when another question keeps Claude waiting")
p, a = asked("Bash", {"command": "rm x"})
p.kill()
p.wait()
ok(until(lambda: not state()["asks"]), "a hook that was killed leaves no question behind")

print("stop")
c.set("idle")
ok(act("session-stop", id=SID)[0] == 409, "nothing to stop")
c.set("busy")
threading.Timer(1.0, lambda: c.set("idle")).start()
threading.Timer(0.5, lambda: outs.append(done(c.hook("halt", hook_event_name="PreToolUse")))).start()
outs: list = []
code, r = act("session-stop", id=SID)
until(lambda: outs)
v = json.loads(outs[0][1])
ok(r["message"] == "Stopped" and v["continue"] is False and v["hookSpecificOutput"]["permissionDecision"] == "deny", "the next step does not run", (r, v))
ok(not remote.HALT.exists() and done(c.hook("halt", hook_event_name="PreToolUse"))[1] == "", "and the turn after that is free")
p, a = asked("Bash", {"command": "rm x"})
act("session-stop", id=SID)
ok(verdict(p).get("interrupt") is True, "stop while it asks: no, and stop")

print("what the phone is told in the background")
p = c.hook("ask", tool_name="AskUserQuestion", tool_input={"questions": [{"question": "Which\ncolor?", "header": "C", "options": [{"label": "Red"}, {"label": "Blue"}]}]})
an = remote.Announcer(cfg)
until(remote._raw_asks)
time.sleep(1.1)
remote._WATCHED.clear()
an.look()
n = [e for e in core.events(50) if e["kind"] == "prompt"]
ok(len(n) == 1 and n[0]["alert"]["body"] == "Which color?", "the notification says what is asked", n)
act("session-answer", ask=remote._raw_asks()[0]["id"], yes=True, answers={"Which\ncolor?": "Red"})
until(lambda: not remote._raw_asks())
core.EVENTS.write_text("")
c.set("waiting")
p = c.hook("ask", tool_name="Bash", tool_input={"command": "secret-thing"})
an = remote.Announcer(cfg)
remote._WATCHED.clear()
until(remote._raw_asks)
an.look()
n0 = [e for e in core.events(50) if e["kind"] == "prompt"]
time.sleep(1.1)
remote._WATCHED[SID] = time.time()
an.look()
ok(len([e for e in core.events(50) if e["kind"] == "prompt"]) == 0, "not while the phone shows that session")
hang = http.client.HTTPSConnection("127.0.0.1", srv.server_address[1], timeout=20, context=ssl._create_unverified_context())
st = call("GET", f"/v1/session?id={SID}")[1]
hang.request("GET", f"/v1/session/wait?id={SID}&at={st['next']}&sign={st['sign']}&s=20", headers={"Authorization": f"Bearer {token}"})
time.sleep(1)
still = SID in remote._WATCHED
hang.close()
ok(still and until(lambda: SID not in remote._WATCHED), "the phone leaves: the computer knows at once")
an.look()
an.look()
n1 = [e for e in core.events(50) if e["kind"] == "prompt"]
ok(not n0 and len(n1) == 1 and n1[0]["alert"]["session"] == SID, "a question nobody answered, once", n1)
act("approve", id=remote._raw_asks()[0]["id"], yes=True)
done(p)
an.look()
an.look()
n = [e for e in core.events(50) if e["kind"] == "answered"]
ok(len(n) == 1 and not n[0].get("alert"), "answered: the phone wakes once and takes its notification away", n)
c.write({"type": "assistant", "message": {"content": [{"type": "text", "text": "All **done**."}]}})
remote._WROTE[SID] = time.time() - 5
c.set("idle", statusUpdatedAt=int(time.time() * 1000) - 3000)
remote._WATCHED.clear()
an.look()
n = [e for e in core.events(50) if e["kind"] == "done"]
ok(len(n) == 1 and n[0]["alert"]["body"] == "All **done**.", "the answer to what it wrote", n)
c.set("busy")
act("session-send", id=SID, text="keep me")
c2 = Claude()
claudes[:] = [c2]
an.look()
ok(json.loads(next(remote.INBOX.glob("*/*.json")).read_text(encoding="utf-8"))["pid"] == c2.p.pid, "a waiting message follows a resumed session")
claudes[:] = []
an.look()
ok(not list(remote.INBOX.glob("*/*.json")), "and goes with one that will not come back")
c2.end()
claudes[:] = [c]

print("the conversation")
FULL = "line\n" * 2000
c.log.write_text("", encoding="utf-8")
c.write({"type": "user", "message": {"content": "fix it <system-reminder>secret</system-reminder>"}, "origin": {"kind": "human"}},
        {"type": "user", "isMeta": True, "message": {"content": "meta"}},
        {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "Sure."},
                                                      {"type": "tool_use", "id": "t1", "name": "Edit", "input": {"file_path": "/work/shop/a.py", "old_string": "a", "new_string": "b"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": FULL}], "is_error": True}]}},
        {"type": "assistant", "isSidechain": True, "message": {"content": [{"type": "text", "text": "sub"}]}},
        {"type": "user", "message": {"content": "<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n<system-reminder>\nStop hook blocking error from command \"Stop\": "
                                                + __import__("claudelock.remote_hook", fromlist=["x"]).words([{"text": "from\n\nmy phone", "via": "phone"}]) + "\n\n</system-reminder>"}},
        {"type": "user", "message": {"content": "<task-notification>\n<summary>other</summary></task-notification>"}},
        {"type": "user", "message": {"content": "<command-name>/compact</command-name><command-args>short</command-args>"}},
        {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "typed meanwhile", "commandMode": "prompt"}},
        {"type": "user", "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}},
        {"type": "user", "isCompactSummary": True, "message": {"content": "summary"}})
with c.log.open("a", encoding="utf-8") as f:
    f.write("not json\n")
    f.write('{"type":"assistant","message":{"content":[{"type":"text","text":"half')
code, r = call("GET", f"/v1/session?id={SID}")
got = [(i["k"], i.get("via") or i.get("title") or i["text"][:20]) for i in r["items"]]
ok(got == [("user", "you"), ("claude", "Sure."), ("tool", "Edit a.py"), ("result", ("line\n" * 4)), ("user", "phone"), ("user", "command"), ("user", "you"), ("note", "Stopped")], "only what people want to see", got)
ok(r["items"][0]["text"] == "fix it" and r["items"][4]["text"] == "from\n\nmy phone" and r["items"][5]["text"] == "/compact short", "clean texts", r["items"])
ok(r["items"][2]["edits"] == [{"old": "a", "new": "b"}] and r["items"][3]["cut"] and r["items"][3]["bad"], "changes and long results")
x = r["items"][3]
ok(call("GET", f"/v1/session/item?id={SID}&at={x['at']}&n={x['n']}")[1]["text"] == FULL.strip(), "the rest of a long result on request")
ok(call("GET", f"/v1/session/item?id={SID}&at={x['at'] + 3}&n=0")[0] == 409, "only from the start of a line")
t0 = time.time()
threading.Timer(0.8, lambda: c.log.open("a", encoding="utf-8").write(' done"}]}}\n')).start()
_, w = call("GET", f"/v1/session/wait?id={SID}&at={r['next']}&sign={r['sign']}&s=20")
if not w["items"]:
    _, w = call("GET", f"/v1/session/wait?id={SID}&at={r['next']}&sign={w['sign']}&s=20")
ok([i["text"] for i in w["items"]] == ["half done"] and time.time() - t0 < 6, "news arrives at once, never half a line", w["items"])
for i in range(500):
    c.write({"type": "assistant", "message": {"content": [{"type": "text", "text": f"m{i} " + "ü" * 700}]}})
pg, all_, n = feed.page(c.log), [], 0
last = pg
while True:
    all_, n = pg["items"] + all_, n + 1
    if not pg["more"]:
        break
    pg = feed.page(c.log, pg["first"])
ok(all_ == feed.since(c.log, 0)["items"] and len(last["items"]) == feed.PAGE and n > 5, "page by page is the same as in one go", (len(all_), n))
ok(feed.since(c.log, 10 ** 9).get("reset"), "a transcript that was replaced starts over")
ok(call("GET", "/v1/session?id=..%2F..%2Fx")[0] == 400, "only a session, never a path")

print("while it is off, and strangers")
ok(call("GET", f"/v1/session?id={SID}", tok="wrong")[0] == 401, "an unpaired phone sees nothing")
ok(call("POST", "/v1/actions/option", {"remote_sessions": True})[0] == 400 and call("POST", "/v1/actions/phone-control", {"on": True})[0] == 404, "the phone cannot switch it on")
c.set("waiting")
p, hl = c.hook("ask", tool_name="Bash", tool_input={}), c.hook("listen")
until(remote._raw_asks)
ctl.phone_control(False)
ok(done(p)[0] == 0 and done(hl)[0] == 0, "switched off: every waiting hook leaves")
ok(read() == BEFORE, "the settings are as they were", read())
remote.turn_on = lambda p, progress=None, wait=0: real_on(p, wait=1)
t = threading.Thread(target=ctl.phone_control, args=(True,))
t.start()
until(lambda: remote.installed(settings))
Path(settings).write_text(json.dumps({**read(), "theme": "dark"}), encoding="utf-8")       # Claude Code saves a choice
ctl.phone_control(False)
t.join()
ok(read() == {**BEFORE, "theme": "dark"} and not ctl.cfg.remote_sessions and not remote.ON.exists(),
   "on and off in quick succession: off, and nothing else lost", read())
codes = {n: act(n, id=SID, text="x", ask="ask-000000000000", yes=True, folder=WORK, message="1-a")[0] for n in
         ("session-send", "session-unsend", "session-answer", "session-stop", "session-move", "session-open", "session-new")}
ok(put(b"x", key="offoff")[0] == 409 and set(codes.values()) == {409} and call("GET", f"/v1/session?id={SID}")[0] == 409 and call("GET", "/v1/session/start")[0] == 409, "nothing gets through", codes)

c.end()
srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + (f"{len(failed)} FAILED: {failed}" if failed else "all good"))
sys.exit(bool(failed))
