"""Projects and tasks from the phone: real git, the real phone API, a pretend Claude. Everything lives in a folder of
its own. Linux and Windows. Run: python tests/test_tasks.py"""
import atexit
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

TMP = Path(os.path.realpath(tempfile.mkdtemp(prefix="claude-lock-tasks-")))
os.environ.update(XDG_STATE_HOME=str(TMP / "state"), XDG_CONFIG_HOME=str(TMP / "config"), CLAUDE_CONFIG_DIR=str(TMP / "claude"),
                  GIT_CONFIG_GLOBAL=str(TMP / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for s in (sys.stdout, sys.stderr):
    s.reconfigure(encoding="utf-8")
(TMP / "claude/sessions").mkdir(parents=True)
(TMP / "gitconfig").write_text("[user]\nname = T\nemail = t@example.org\n[init]\ndefaultBranch = main\n")

from claudelock import api, config, core, projects, remote, sessions, system, tasks, testruns  # noqa: E402

failed = []


def ok(cond, what, extra=""):
    print(("  ✓ " if cond else "  ✗ ") + what + ("" if cond else f"   <<< {str(extra)[:700]}"), flush=True)
    if not cond:
        failed.append(what)


def git(where, *a):
    r = subprocess.run(["git", "-C", str(where), *a], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def repo(path, commit=True):
    path.mkdir(parents=True)
    git(path, "init", "-q")
    (path / "a.txt").write_text("a\n")
    if commit:
        git(path, "add", "."), git(path, "commit", "-qm", "First one")
    return path


# ---------- folders ----------
CODE = TMP / "code"
SHOP, WILD = repo(CODE / "shop"), repo(CODE / "wild")
(SHOP / "web").mkdir()
(SHOP / "web/package.json").write_text("{}")
PLAIN = CODE / "group" / "plain"
PLAIN.mkdir(parents=True)
(PLAIN / "pyproject.toml").write_text("")
(CODE / "node_modules/x").mkdir(parents=True)
(CODE / "node_modules/x/package.json").write_text("{}")
(CODE / "notes").mkdir()
FAR = TMP / "far" / "app"
FAR.mkdir(parents=True)
(FAR / "go.mod").write_text("")
EMPTY = repo(TMP / "empty", commit=False)
(TMP / "claude/.claude.json").write_text(json.dumps({"projects": {str(p): {"hasTrustDialogAccepted": True} for p in (CODE, SHOP, EMPTY)}}))

# ---------- a pretend Claude ----------
procs, launched, frozen, refuse = {}, [], set(), []
atexit.register(lambda: [p.kill() for p in procs.values()])      # also when a test breaks off
system.claude_pids = lambda: [p.pid for p in procs.values() if p.poll() is None]
sessions.is_frozen = lambda pid: pid in frozen
sessions._screens = lambda: []
remote.pane = lambda pid: None
remote._here = lambda cfg: cfg
sessions._signal = lambda pid, what: [p.kill() for p in procs.values() if p.pid == pid and what in ("term", "kill")]


def note(sid, status, ago=10.0):
    at = int((time.time() - ago) * 1000)
    f = TMP / "claude/sessions" / f"{procs[sid].pid}.json"
    t = f.with_suffix(".tmp")
    t.write_text(json.dumps({"pid": procs[sid].pid, "sessionId": sid, "cwd": cwds[sid], "status": status, "updatedAt": at, "statusUpdatedAt": at, "startedAt": at}))
    os.replace(t, f)


def says(sid, kind, text, **more):
    d = sessions.PROJECTS_DIR / "x"
    d.mkdir(parents=True, exist_ok=True)
    m = {"role": kind, "content": [{"type": "text", "text": text}], **({"stop_reason": "end_turn", "id": "m1"} if kind == "assistant" else {})}
    with (d / f"{sid}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"type": kind, "timestamp": "2026-12-30T10:00:00.000Z", "sessionId": sid, "message": m, **more}) + "\n")


cwds = {}


def launch(sid, args, cwd, cfg, label, title):
    if refuse:
        raise system.OpError(refuse[0])
    launched.append((sid, args, cwd))
    cwds[sid] = cwd
    procs[sid] = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], cwd=str(TMP))
    note(sid, "busy")
    says(sid, "user", args[-1])
    return "somewhere"


sessions._launch = launch
up = {"says": ""}
tasks.route = lambda cfg: up["says"]
cfg = config.load()
cfg.remote_sessions = True
cfg.project_dirs = [str(TMP / "far"), str(TMP / "gone")]
config.save(cfg)
ctl = core.Controller(cfg)
srv = api.Server(("127.0.0.1", 0), api.make_handler(ctl, api._Fails()))
api.ensure_cert()
srv.secure(api.CERT, api.KEY)
threading.Thread(target=srv.serve_forever, daemon=True).start()
token = api.pair(cfg, "Test phone")["uri"].split("&t=")[1].split("&")[0]


def call(method, path, body=None):
    h = http.client.HTTPSConnection("127.0.0.1", srv.server_address[1], timeout=40, context=ssl._create_unverified_context())
    h.request(method, path, json.dumps(body) if body is not None else None, {"Authorization": f"Bearer {token}"})
    r = h.getresponse()
    return r.status, json.loads(r.read())


act = lambda name, **b: call("POST", f"/v1/actions/{name}", b)  # noqa: E731
view = lambda: call("GET", "/v1/tasks")[1]  # noqa: E731
task = lambda tid: next((t for t in view()["tasks"] if t["id"] == tid), None)  # noqa: E731
look = lambda: tasks.look(ctl.cfg)  # noqa: E731
alerts = lambda: [e["alert"]["title"] for e in core.events(50) if e.get("alert")]  # noqa: E731
from urllib.parse import quote  # noqa: E402

print("projects")
code, r = call("GET", "/v1/projects")
by = {p["path"]: p for p in r["projects"]}
ok(set(by) == {str(p) for p in (CODE, SHOP, WILD, PLAIN, FAR, EMPTY)}, "found: trusted folders and projects below them, nothing from node_modules or inside a project", list(by))
ok(by[str(SHOP)]["branch"] == "main" and by[str(SHOP)]["git"], "with its branch", by[str(SHOP)])
ok({p for p in by if by[p]["trusted"]} == {str(p) for p in (CODE, SHOP, PLAIN, EMPTY)}, "a repository of its own and a searched folder are not trusted by themselves", by)
(SHOP / "b.txt").write_text("new")
code, r = call("GET", f"/v1/project?path={quote(str(SHOP))}")
ok(code == 200 and r["work"]["branch"] == "main" and r["work"]["changed"] == 2 and r["work"]["commit"] == "First one", "one project: branch, changes, last commit", r)
ok(call("GET", f"/v1/project?path={quote(str(WILD))}")[0] == 409 and call("GET", f"/v1/project?path={quote(str(TMP))}")[0] == 409, "not an untrusted one, and no other folder")
marker = TMP / "ran"
git(WILD, "config", "core.fsmonitor", f"touch {marker.as_posix()};")
projects.work(str(WILD))
ok(not marker.exists(), "asking git about a project starts no program of the project")
ok("already" in projects.add_dir(str(TMP / "far"), cfg) and projects.add_dir(str(TMP / "claude"), cfg) and str(TMP / "claude") in config.load().project_dirs, "a folder is added at the computer")
projects.remove_dir(str(TMP / "claude"), cfg)
ok(str(TMP / "claude") not in config.load().project_dirs, "and removed")

print("giving a task")
remote.ON.parent.mkdir(parents=True, exist_ok=True)
remote.ON.touch()
for body, want in (({"folder": str(SHOP), "text": " "}, 409), ({"folder": str(WILD), "text": "x"}, 409), ({"folder": str(TMP), "text": "x"}, 409), ({"text": "x"}, 400),
                   ({"folder": str(EMPTY), "text": "x", "own": True}, 409), ({"folder": str(PLAIN), "text": "x", "own": True}, 409), ({"folder": str(SHOP), "text": "x", "nonce": "../"}, 400)):
    ok(act("task-new", **body)[0] == want, f"refused: {str(body)[-60:]}")
up["says"] = "Waits until the route is back"
code, a = act("task-new", folder=str(SHOP), text="Fix the cart\nand the tests", nonce="abcdef01")
ok(code == 200 and "route" in a["message"], "without a route it waits, and says so", a)
ok(act("task-new", folder=str(SHOP), text="Fix the cart\nand the tests", nonce="abcdef01")[1]["id"] == a["id"] and len(view()["tasks"]) == 1, "the same task twice counts once")
look()
ok(not launched, "nothing starts without a route")
up["says"] = ""
look()
A = task(a["id"])
ok(A["now"] == "running" and launched[0][1][-1] == "Fix the cart\nand the tests" and launched[0][2] == str(SHOP), "with it, it starts by itself in its folder", (A, launched))
ok(call("GET", "/v1/status")[1]["tasks"] == {"running": 1, "waiting": 0, "paused": False, "review": 0}, "the status counts it")

print("in line")
b = act("task-new", folder=str(SHOP), text="-- second in the same folder")[1]
c = act("task-new", folder=str(PLAIN), text="Plan it", plan=True)[1]
e = act("task-new", folder=str(SHOP), text="With a copy: ../../etc & ünïcode", own=True)[1]
look()
ok("works in this folder" in task(b["id"])["why"] or "running" in task(b["id"])["why"], "one task at a time in a folder", task(b["id"]))
ok(task(c["id"])["now"] == "running" and launched[1][1][:4][2:] == ["--permission-mode", "plan"], "another folder does not wait for it; plan first", launched[1:])
ok(task(e["id"])["why"] == "In line: 2 running", "no more than allowed at once", task(e["id"]))
ok(act("option", tasks_at_once=9)[0] == 400, "nobody asks for nine")
ctl.cfg.tasks_at_once = 3
look()
E = task(e["id"])
copy = Path(launched[2][2])
ok(E["now"] == "running" and E["branch"].startswith("task/with-a-copy") and copy.parent == SHOP / ".claude/worktrees" and (copy / "a.txt").exists(), "a task with a copy does not wait for the folder", (E, copy))
ok(git(SHOP, "status", "--porcelain").splitlines() == ["?? b.txt", "?? web/"], "and the project does not see the copy as a change", git(SHOP, "status", "--porcelain"))
ok("--append-system-prompt" in launched[2][1] and launched[2][1][-1].startswith("With a copy"), "Claude is told about its branch")

print("following")
sidA = A["session"]
note(sidA, "waiting")
ok(task(a["id"])["now"] == "asks" and view()["tasks"][0]["id"] == a["id"], "a question puts it first")
frozen.add(procs[sidA].pid)
ok(task(a["id"])["now"] == "frozen", "frozen is said")
frozen.clear()
note(sidA, "idle")
look()
ok(task(a["id"])["now"] == "running", "idle without an answer yet is not done")
says(sidA, "assistant", "The cart is fixed.")
note(sidA, "idle", 1)
look()
ok(task(a["id"])["now"] == "running", "nor in the first moment")
note(sidA, "idle")
look()
A = task(a["id"])
ok(A["now"] == "done" and "cart is fixed" in A["note"] and alerts()[0] == "shop: task done", "done, with what Claude said, and the phone hears it once", (A, alerts()))
look()
ok(task(b["id"])["now"] == "running" and launched[3][1][-2:] == ["--", "-- second in the same folder"], "then the next one in that folder starts", launched[3:])
sidB = task(b["id"])["session"]
says(sidB, "assistant", "API Error: overloaded", isApiErrorMessage=True)
note(sidB, "idle")
look()
ok(task(b["id"])["now"] == "failed" and "overloaded" in task(b["id"])["note"] and alerts()[0] == "shop: task failed", "an error is no result", task(b["id"]))
sidC = task(c["id"])["session"]
sessions._save(sessions.INTERRUPTED, [{"id": sidC, "auto": True, "killed": time.time(), "cwd": "", "label": ""}])
procs[sidC].kill(), procs[sidC].wait()
look()
time.sleep(0.1)
ok(task(c["id"])["now"] == "running", "ended by the watchdog: it comes back with the route")
sessions._save(sessions.INTERRUPTED, [])
look()
with tasks._edit() as d:
    tasks._one(d, c["id"]).update(gone=time.time() - 60, seen=True)
look()
ok(task(c["id"])["now"] == "failed" and "closed" in task(c["id"])["note"], "closed by hand: it says so", task(c["id"]))
code, r = act("task-again", id=c["id"])
ok(code == 200 and task(r["id"])["plan"] and task(r["id"])["text"] == "Plan it", "once more, the same way")
refuse.append("The claude command was not found")
look()
ok(task(r["id"])["now"] == "failed" and "not found" in task(r["id"])["note"], "what cannot start says why", task(r["id"]))
refuse.clear()

print("a copy is never lost")
sidE = E["session"]
(copy / "new.txt").write_text("work")
says(sidE, "assistant", "Written, not committed.")
note(sidE, "idle")
look()
ok(task(e["id"])["loose"] == 1 and task(e["id"])["commits"] == 0, "it says what is not committed", task(e["id"]))
code, r = act("task-clear", id=e["id"])
ok(code == 409 and "not committed" in r["message"] and (copy / "new.txt").exists() and procs[sidE].poll() is None, "removing it is refused, and nothing was closed", r)
git(copy, "add", "."), git(copy, "commit", "-qm", "Work")
code, r = act("task-clear", id=e["id"])
ok(code == 200 and E["branch"] in r["message"] and not copy.exists() and git(SHOP, "log", "-1", "--format=%s", E["branch"]) == "Work", "committed: the copy goes, the branch stays", r)
ok(procs[sidE].wait(5) is not None and task(e["id"]) is None, "its session is closed")
code, r = act("task-new", folder=str(SHOP / "web"), text="x", own=True)
ok(code == 409, "a folder inside a project is not on the list")
f = act("task-new", folder=str(SHOP), text="سلام", own=True)[1]
look()
F = task(f["id"])
ok(F["branch"].startswith("task/task-") and F["now"] == "running", "a title without Latin letters makes a branch as well", F)
ok(act("task-clear", id=f["id"])[0] == 409, "a running one cannot be removed")

print("stopping")
g = act("task-new", folder=str(PLAIN), text="g")[1]
h = act("task-new", folder=str(PLAIN), text="h")[1]
ok([t["title"] for t in view()["tasks"] if t["now"] == "waiting"] == ["g", "h"] and act("task-first", id=h["id"])[0] == 200
   and [t["title"] for t in view()["tasks"] if t["now"] == "waiting"] == ["h", "g"], "one can be moved to the front")
stopped = []
remote.stop = lambda sid: stopped.append(sid) or "Stopped"
code, r = act("tasks-stop")
ok(code == 200 and stopped == [F["session"]] and view()["paused"] and task(f["id"])["now"] == "stopped", "stop all: what runs stops, the line is paused", r)
look()
ok(task(h["id"])["now"] == "waiting" and "paused" in task(h["id"])["why"], "and nothing new starts", task(h["id"]))
ok(act("task-cancel", id=g["id"])[0] == 200 and act("task-cancel", id=g["id"])[0] == 409, "a waiting one is taken out, once")
act("tasks-pause", on=False)
look()
ok(task(h["id"])["now"] == "running", "the line goes on")
note(F["session"], "idle")
code, r = act("task-clear", id=f["id"])
ok(code == 200 and git(SHOP, "branch", "--list", F["branch"]) == "", "a copy without any work leaves no branch behind", r)
for bad in ("../x", "task-0000000000", 5):
    ok(act("task-cancel", id=bad)[0] in (400, 409), f"no such task: {bad}")

print("what the tests said")
T = TMP / "runs.jsonl"


def runs(*steps):
    """("run", command, error, output) and ("edit",)"""
    l = []
    for i, x in enumerate(steps):
        use = {"type": "tool_use", "id": f"u{i}", "name": "Bash" if x[0] == "run" else "Edit", "input": {"command": x[1]} if x[0] == "run" else {"file_path": "a"}}
        l.append({"type": "assistant", "message": {"content": [use]}})
        if x[0] == "run" and len(x) > 2:
            l.append({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": f"u{i}", "is_error": x[2], "content": x[3]}]}})
    T.write_text("".join(json.dumps(x) + "\n" for x in l), encoding="utf-8")
    return testruns.last(T)


yes = ["pytest -q", "cd web && npm test", "python -m pytest tests", "python tests/test_x.py", "CI=1 npx jest", "flutter test --no-pub -j 3", "./gradlew :app:testDebugUnitTest --offline",
       "cargo test", "go test ./...", "timeout 60 .venv/bin/pytest", "uv run pytest", "make test", "dotnet test", "python manage.py test", "pnpm run test:unit"]
no = ["git commit -m 'pytest passes'", "pip install pytest", "grep -r pytest .", "cat tests/test_x.py", "ls tests", "echo \"npm test\"", "cat <<'E' > x\npytest\nE", "git log --grep=test", "npm run testimonials"]
ok(all(map(testruns.is_test, yes)), "these run tests", [c for c in yes if not testruns.is_test(c)])
ok(not any(map(testruns.is_test, no)), "these do not", [c for c in no if testruns.is_test(c)])
ok(runs(("run", "ls", False, "x")) is None, "no run is no result")
r = runs(("run", "pytest -q", True, "1 failed"), ("edit",), ("run", "pytest -q", False, "3 passed"))
ok(r == {"state": "ok", "command": "pytest -q", "output": "3 passed", "stale": False}, "the last one counts", r)
ok(runs(("run", "pytest", False, "ok"), ("edit",))["stale"], "and it says when files were edited after it")
ok(runs(("run", "pytest 2>&1", True, "1 failed"))["state"] == "failed", "failed")
ok({runs(("run", c, False, "FAILED"))["state"] for c in ("pytest | tail -5", "pytest; echo done", "pytest || true", "pytest &")} == {"unclear"}, "a command that hides how they ended is not called passed")

print("judging a task")
get = lambda tid: call("GET", f"/v1/review?id={tid}")  # noqa: E731


def finished(text, files, own=True, folder=SHOP, commit=True):
    """A task that wrote these files, and is done."""
    tid = act("task-new", folder=str(folder), text=text, own=own)[1]["id"]
    look()
    t = task(tid)
    where = Path(launched[-1][2])
    for name, words in files.items():
        (where / name).write_text(words)
    if commit and files:
        git(where, "add", "."), git(where, "commit", "-qm", f"Did: {text}")
    says(t["session"], "assistant", "Finished.")
    note(t["session"], "idle")
    look()
    return tid, where


def judged(tid, name="task-accept", **more):
    d = get(tid)[1]
    return act(name, id=tid, **{"head": d.get("head", ""), "into": d.get("into", ""), **more})


git(SHOP, "add", "."), git(SHOP, "commit", "-qm", "All of it")
tid, where = finished("Add a page", {"page.txt": "one\ntwo\n"})
n = call("GET", "/v1/status")[1]
ok(n["review"] is True and n["tasks"]["review"] >= 1 and task(tid)["review"] == "open", "a finished task waits for you", n["tasks"])
code, d = get(tid)
ok(code == 200 and d["into"] == "main" and d["why"] == "" and [(f["path"], f["add"]) for f in d["files"]["list"]] == [("page.txt", 2)] and len(d["commits"]) == 1, "what it did, and where it would go", d)
code, f = call("GET", f"/v1/change?task={tid}&commit=all&path=page.txt")
ok(code == 200 and f["hunks"][0]["lines"] == ["+one", "+two"], "file by file, over all its commits", f)
ok(act("task-accept", id=tid, head="0" * 40, into="main")[0] == 409 and judged(tid, into="other")[0] == 409, "only what was looked at is merged")
(SHOP / "mine.txt").write_text("not committed")
before = git(SHOP, "rev-parse", "HEAD")
code, r = judged(tid)
ok(code == 200 and (SHOP / "page.txt").exists() and git(SHOP, "log", "-1", "--format=%s") == "Add a page" and git(SHOP, "show", "-s", "--format=%an", "HEAD") == "T", "accepted: merged, in your name", r)
ok((SHOP / "mine.txt").read_text() == "not committed" and task(tid)["review"] == "accepted" and task(tid)["into"] == "main", "your own open work is not touched", task(tid))
ok(judged(tid)[0] == 409 and get(tid)[1]["undo"] == "" and len(get(tid)[1]["files"]["list"]) == 1, "once; and it still shows what it was", get(tid))
code, r = act("task-reopen", id=tid)
ok(code == 200 and git(SHOP, "rev-parse", "HEAD") == before and not (SHOP / "page.txt").exists() and (SHOP / "mine.txt").exists() and task(tid)["review"] == "open", "taken back completely", r)
judged(tid)
(SHOP / "later.txt").write_text("x")
git(SHOP, "add", "later.txt"), git(SHOP, "commit", "-qm", "Later")
code, r = act("task-reopen", id=tid)
ok(code == 409 and "git revert" in r["message"] and (SHOP / "page.txt").exists(), "not any more once something was committed on top", r)
branch = task(tid)["branch"]
ok(act("task-clear", id=tid)[0] == 200 and git(SHOP, "branch", "--list", branch) == "", "removing an accepted one leaves no branch behind")

tid, where = finished("Change a", {"a.txt": "theirs\n"})
(SHOP / "a.txt").write_text("mine\n")
code, r = judged(tid)
ok(code == 409 and "not committed" in r["message"] and "a.txt" in r["message"] and (SHOP / "a.txt").read_text() == "mine\n" and not (SHOP / ".git/MERGE_HEAD").exists(), "the same file is open in the project: refused, nothing changed", r)
git(SHOP, "commit", "-qam", "Mine")
before = git(SHOP, "rev-parse", "HEAD")
code, d = get(tid)
ok("a.txt" in d["why"] and "Send it back" in d["why"] and judged(tid)[0] == 409 and git(SHOP, "rev-parse", "HEAD") == before and (SHOP / "a.txt").read_text() == "mine\n", "a conflict is known before, and no file is touched", d["why"])

code, r = act("task-back", id=tid, text=" ")
ok(code == 409, "back without a word is no use")
sent = []
real_send, remote.send = remote.send, lambda sid, text, nonce="", **k: (sent.append(text), note(sid, "idle", 30))[0]
code, r = act("task-back", id=tid, text="Bring it together with main", nonce="back0001")
ok(code == 200 and sent == ["Bring it together with main"] and task(tid)["now"] == "running" and task(tid)["review"] == "" and task(tid)["rounds"] == 1, "sent back: the same session goes on", (r, task(tid)))
ok(act("task-back", id=tid, text="Bring it together with main", nonce="back0001")[0] == 200 and len(sent) == 1, "the same words twice count once")
look()
ok(task(tid)["now"] == "running", "the answer from before is no answer to this")
git(where, "merge", "-q", "-X", "ours", "-m", "Together", "main")
says(task(tid)["session"], "user", sent[0]), says(task(tid)["session"], "assistant", "Together now.")
note(task(tid)["session"], "idle")
look()
ok(task(tid)["now"] == "done" and "Together now" in task(tid)["note"] and task(tid)["review"] == "open", "done again, with the new answer", task(tid))
d = get(tid)[1]
ok(d["why"] == "" and [f["path"] for f in d["files"]["list"]] == ["a.txt"], "what came from the project meanwhile is not shown as its work", d)
ok(judged(tid)[0] == 200 and (SHOP / "a.txt").read_text() == "theirs\n", "and now it fits")

sid = task(tid)["session"]
procs[sid].kill(), procs[sid].wait()
code, r = act("task-back", id=tid, text="-- and one more")
ok(code == 200 and launched[-1][0] == sid and launched[-1][1][:2] == ["--resume", sid] and "--append-system-prompt" in launched[-1][1] and launched[-1][1][-2:] == ["--", "-- and one more"]
   and launched[-1][2] == str(where), "a closed session is opened again, in its copy", launched[-1])
says(sid, "assistant", "More.")
note(sid, "idle")
look()
refuse.append("The claude command was not found")
procs[sid].kill(), procs[sid].wait()
ok(act("task-back", id=tid, text="again")[0] == 409 and task(tid)["now"] == "done" and "More" in task(tid)["note"], "when that fails it is as it was", task(tid))
refuse.clear()
up["says"] = "Waits until the route is back"
ok(act("task-back", id=tid, text="again")[0] == 409, "nothing goes out without a route")
up["says"] = ""

tid, where = finished("Not good", {"bad.txt": "x"}, commit=False)
code, d = get(tid)
ok("not committed" in d["why"] and judged(tid)[0] == 409, "work that is not committed is not forgotten in a merge", d["why"])
git(where, "add", "."), git(where, "commit", "-qm", "Now")
code, r = act("task-reject", id=tid)
ok(code == 200 and task(tid)["review"] == "rejected" and (where / "bad.txt").exists() and task(tid)["branch"] in r["message"], "rejected: its work stays where it is", r)
ok(act("task-reopen", id=tid)[0] == 200 and task(tid)["review"] == "open", "and it can be looked at again")
hook = SHOP / ".git/hooks/commit-msg"
hook.write_text("#!/bin/sh\necho 'No such ticket' >&2\nexit 1\n")
hook.chmod(0o755)
before = git(SHOP, "rev-parse", "HEAD")
code, r = judged(tid)
ok(code == 409 and "No such ticket" in r["message"] and git(SHOP, "rev-parse", "HEAD") == before and not (SHOP / ".git/MERGE_HEAD").exists() and not (SHOP / "bad.txt").exists(), "a hook that says no: the project is as it was", r)
hook.unlink()
git(SHOP, "merge", "-q", "--no-edit", task(tid)["branch"])
ok("already" in judged(tid)[1]["message"], "merged by hand before: that is enough")

tid, _ = finished("In place", {}, own=False, folder=CODE)
d = get(tid)[1]
ok(d["own"] is False and d["files"] is None and act("task-accept", id=tid)[0] == 200 and task(tid)["review"] == "accepted", "a task without a copy is accepted by ticking it off", d)
remote.send = real_send

print("many hands")
ts = [threading.Thread(target=lambda i=i: tasks.add(str(PLAIN), f"n{i}", ctl.cfg)) for i in range(12)]
[t.start() for t in ts], [t.join() for t in ts]
ok(sum(t["title"].startswith("n") for t in view()["tasks"]) == 12, "twelve at the same moment, none is lost")
tasks.FILE.write_text("{ broken")
ok(view()["tasks"] == [], "a broken file is an empty line, not a crash")
ctl.cfg.remote_sessions = False
config.save(ctl.cfg)
ok({call("GET", p)[0] for p in ("/v1/projects", "/v1/project?path=x", "/v1/tasks", "/v1/review?id=x")} | {act(n, id="x", folder="x", text="x", on=True)[0] for n in
   ("task-new", "task-cancel", "task-first", "task-again", "task-clear", "task-accept", "task-reject", "task-reopen", "task-back", "tasks-pause", "tasks-stop")} == {409}, "with session control off, nothing of this works")

for p in procs.values():
    p.kill()
srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + (f"{len(failed)} FAILED: {failed}" if failed else "all good"))
sys.exit(bool(failed))
