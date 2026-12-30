"""See, commit and put back changes from the phone, and ready-made prompts: real git, the real phone API, a pretend
Claude. Everything lives in a folder of its own. Linux and Windows. Run: python tests/test_changes.py"""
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

TMP = Path(os.path.realpath(tempfile.mkdtemp(prefix="claude-lock-changes-")))
os.environ.update(XDG_STATE_HOME=str(TMP / "state"), XDG_CONFIG_HOME=str(TMP / "config"), CLAUDE_CONFIG_DIR=str(TMP / "claude"),
                  GIT_CONFIG_GLOBAL=str(TMP / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for s in (sys.stdout, sys.stderr):
    s.reconfigure(encoding="utf-8")
(TMP / "claude/sessions").mkdir(parents=True)
(TMP / "gitconfig").write_text("[user]\nname = T\nemail = t@example.org\n[init]\ndefaultBranch = main\n")

from claudelock import api, changes, config, core, projects, prompts, remote, sessions, system, tasks  # noqa: E402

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


SHOP, WILD, EMPTY, PLAIN = repo(TMP / "shop"), repo(TMP / "wild"), repo(TMP / "empty", commit=False), TMP / "plain"
PLAIN.mkdir()
(TMP / "claude/.claude.json").write_text(json.dumps({"projects": {str(p): {"hasTrustDialogAccepted": True} for p in (SHOP, EMPTY, PLAIN)}}))
live = []
remote._live = lambda: live
system.claude_pids = lambda: []
cfg = config.load()
cfg.remote_sessions = True
config.save(cfg)
ctl = core.Controller(cfg)
srv = api.Server(("127.0.0.1", 0), api.make_handler(ctl, api._Fails()))
api.ensure_cert()
srv.secure(api.CERT, api.KEY)
threading.Thread(target=srv.serve_forever, daemon=True).start()
token = api.pair(cfg, "Test phone")["uri"].split("&t=")[1].split("&")[0]


def call(method, path, body=None):
    h = http.client.HTTPSConnection("127.0.0.1", srv.server_address[1], timeout=60, context=ssl._create_unverified_context())
    h.request(method, path, json.dumps(body) if body is not None else None, {"Authorization": f"Bearer {token}"})
    r = h.getresponse()
    return r.status, json.loads(r.read())


from urllib.parse import urlencode  # noqa: E402

act = lambda what, /, **b: call("POST", f"/v1/actions/{what}", b)  # noqa: E731
at = {"folder": str(SHOP)}
view = lambda **q: call("GET", "/v1/changes?" + urlencode(q or at))[1]  # noqa: E731
one = lambda path, **q: call("GET", "/v1/change?" + urlencode({**(q or at), "path": path}))[1]  # noqa: E731
by = lambda v: {f["path"]: f for f in v["files"]}  # noqa: E731
lines = lambda d: [ln for h in d["hunks"] for ln in h["lines"]]  # noqa: E731
staged = lambda: git(SHOP, "diff", "--cached", "--name-status").splitlines()  # noqa: E731
put = lambda f, t: (SHOP / f).write_text(t, encoding="utf-8", newline="\n")  # noqa: E731
text = lambda f: (SHOP / f).read_text(encoding="utf-8")  # noqa: E731


def commit(message, *paths, **q):
    n = by(view(**q))
    return act("change-commit", **(q or at), message=message, files={p: n[p]["mark"] for p in paths})


print("seeing")
(SHOP / "sub").mkdir()
for f, t in {"b.txt": "one\ntwo\nthree\n", "gone.txt": "x\n", "keep.txt": "k\n", "sub/deep.txt": "d\n", "secret.env": "s\n", "سبد خرید.txt": "یک\n"}.items():
    put(f, t)
(SHOP / "pic.bin").write_bytes(b"\0\1\2")
git(SHOP, "add", "."), git(SHOP, "commit", "-qm", "Second")
v = view()
ok(v["git"] and v["files"] == [] and v["branch"] == "main" and [c["subject"] for c in v["commits"]] == ["Second", "First one"], "nothing changed: the latest commits", v)
ok(v["commits"][0]["new"] is None, "no remote: not said whether it is pushed")
put("b.txt", "one\nTWO\nthree\nfour\n")
(SHOP / "gone.txt").unlink()
put("new file.txt", "n1\nn2\n")
put("[ab].txt", "odd name\n")
put("سبد خرید.txt", "یک\nدو\n")
(SHOP / "pic.bin").write_bytes(b"\0\1\3")
git(SHOP, "rm", "-q", "--cached", "secret.env")
with (SHOP / ".git/info/exclude").open("a") as f:
    f.write("\nsecret.env\nignored/\n")
(SHOP / "ignored").mkdir()
put("ignored/x", "x")
repo(SHOP / "inner")
before = git(SHOP, "status", "--porcelain")
v, index = view(), (SHOP / ".git/index").read_bytes()
b = by(v)
ok({p: f["kind"] for p, f in b.items()} == {"b.txt": "changed", "gone.txt": "deleted", "new file.txt": "new", "[ab].txt": "new", "سبد خرید.txt": "changed",
                                           "pic.bin": "changed", "secret.env": "deleted", "inner/": "new"}, "every kind of change, nothing ignored", b)
ok((b["b.txt"]["add"], b["b.txt"]["del"]) == (2, 1) and b["new file.txt"]["add"] == 2 and b["pic.bin"]["binary"], "with how much", b)
ok(lines(one("b.txt")) == [" one", "-two", "+TWO", " three", "+four"], "a changed file, line by line", one("b.txt"))
ok(lines(one("new file.txt")) == ["+n1", "+n2"] and lines(one("gone.txt")) == ["-x"] and lines(one("سبد خرید.txt")) == [" یک", "+دو"], "a new one, a deleted one, one with another script")
ok(lines(one("[ab].txt")) == ["+odd name"], "a name with brackets is a name, not a pattern")
ok(one("pic.bin")["binary"] and "stays" in one("secret.env")["note"], "not text; no longer kept by git")
ok(b["inner/"]["fixed"] and act("change-commit", **at, message="x", files={"inner/": ""})[0] == 409, "a git project inside is not swallowed")
ok(git(SHOP, "status", "--porcelain") == before and staged() == ["D\tsecret.env"], "looking changes nothing", staged())
put("long.txt", "".join(f"{i}\n" for i in range(9000)) + "w" * 9000)
d = one("long.txt")
ok(d["cut"] and len(lines(d)) == changes.LINES, "a very long one is cut, and says so")
(SHOP / "long.txt").unlink()
marker = TMP / "ran"
git(SHOP, "config", "diff.external", f"touch {marker.as_posix()}")
git(SHOP, "config", "core.fsmonitor", f"touch {marker.as_posix()};")
one("b.txt"), view()
ok(not marker.exists(), "looking starts no program of the project")
git(SHOP, "config", "--unset", "diff.external"), git(SHOP, "config", "--unset", "core.fsmonitor")
ok(view(folder=str(PLAIN))["git"] is False, "a folder without git says so")
ok(call("GET", "/v1/changes?" + urlencode({"folder": str(WILD)}))[0] == 409 and call("GET", "/v1/changes?" + urlencode({"folder": str(TMP)}))[0] == 409
   and call("GET", "/v1/changes")[0] == 400, "no other folder, and none by accident")
for bad in ("../wild/a.txt", "keep.txt", "/etc/passwd"):
    ok(call("GET", "/v1/change?" + urlencode({**at, "path": bad}))[0] == 409, f"only what is on the list: {bad!r}")

print("committing")
put("keep.txt", "staged by hand\n")
git(SHOP, "add", "keep.txt")
marks = {p: f["mark"] for p, f in by(view()).items()}
put("b.txt", "one\nTWO\nthree\nfour\nfive\n")
code, r = act("change-commit", **at, message="x", files={"b.txt": marks["b.txt"], "gone.txt": marks["gone.txt"]})
ok(code == 409 and "since you looked" in r["message"] and git(SHOP, "log", "-1", "--format=%s") == "Second", "changed since you looked: refused as a whole", r)
code, r = commit("Two, and an old file\n\n# not a comment", "b.txt", "gone.txt", "[ab].txt", "سبد خرید.txt")
ok(code == 200 and "4 files on main" in r["message"], "four files", r)
ok(git(SHOP, "-c", "core.quotepath=false", "show", "--name-status", "--format=%B", "HEAD").split() ==
   "Two, and an old file # not a comment A [ab].txt M b.txt D gone.txt M سبد خرید.txt".split(), "exactly those, with the message as written", git(SHOP, "show", "--name-status", "HEAD"))
ok(sorted(staged()) == ["D\tsecret.env", "M\tkeep.txt"], "what was staged by hand still is, and is not in it", staged())
ok("Claude" not in git(SHOP, "log", "-1", "--format=%an %B") and git(SHOP, "log", "-1", "--format=%an") == "T", "in your name")
code, r = commit("Stop keeping it", "secret.env")
ok(code == 200 and (SHOP / "secret.env").exists() and git(SHOP, "ls-files", "secret.env") == "", "a file taken out of git goes from git only", r)
hook = SHOP / ".git/hooks/pre-commit"
hook.write_text("#!/bin/sh\necho 'lint: no tabs please' >&2\nexit 1\n", newline="\n")
hook.chmod(0o755)
was = git(SHOP, "status", "--porcelain")
code, r = commit("x", "new file.txt")
ok(code == 409 and "no tabs please" in r["message"] and git(SHOP, "status", "--porcelain") == was, "a hook that refuses: its words, and everything as before", r)
hook.unlink()
for body, want in (({"message": " ", "files": {"new file.txt": "x"}}, 409), ({"message": "x", "files": {}}, 409), ({"message": "x"}, 400), ({"message": "x", "files": ["a"]}, 400),
                   ({"message": "x", "files": {"nothing.txt": "x"}}, 409), ({"message": "x", "files": {"../wild/a.txt": "gone"}}, 409)):
    ok(act("change-commit", **at, **body)[0] == want, f"refused: {body}")
put("many.txt", "m\n")
for i in range(290):
    put(f"sub/{'n' * 120}{i}.txt", "x")
n = by(view())
code, r = commit("Many", *[p for p in n if p.startswith("sub/n")])
ok(code == 200 and "290 files" in r["message"], "290 long names at once", r)
(EMPTY / "z.txt").write_text("z")
e = {"folder": str(EMPTY)}
ok(view(**e)["why"]["back"] and view(**e)["files"][0]["kind"] == "new", "a project without a commit")
code, r = commit("The first", "z.txt", **e)
ok(code == 200 and git(EMPTY, "ls-tree", "--name-only", "HEAD") == "z.txt" and by(view(**e)).keys() == {"a.txt"}, "gets its first one", r)

print("a commit from the past")
c = view()["commits"]
code, r = call("GET", "/v1/changes?" + urlencode({**at, "commit": c[2]["id"]}))
ok(code == 200 and r["text"].startswith("Two, and") and {f["path"]: f["kind"] for f in r["files"]}["gone.txt"] == "deleted" and r["by"] == "T", "what was in it", r)
ok(lines(one("b.txt", **at, commit=c[2]["id"]))[-1] == "+five", "file by file")
ok(len(call("GET", "/v1/changes?" + urlencode({**at, "commit": c[-1]["id"]}))[1]["files"]) == 1, "the very first one too")
ok([call("GET", "/v1/changes?" + urlencode({**at, "commit": x}))[0] for x in ("--output=x", "HEAD", "0" * 40)] == [400, 400, 409], "and nothing else is taken for one")
bare = TMP / "bare.git"
subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
git(SHOP, "remote", "add", "origin", str(bare)), git(SHOP, "push", "-q", "-u", "origin", "main")
commit("Not pushed", "many.txt")
ok([x["new"] for x in view()["commits"][:2]] == [True, False], "what is not pushed is marked")

print("putting back, and undoing it")
put("b.txt", "all wrong\n")
git(SHOP, "add", "b.txt")
put("b.txt", "all wrong, twice\n")
m = by(view())["b.txt"]["mark"]
ok(act("change-back", **at, path="b.txt", mark="0" * 12)[0] == 409 and text("b.txt") == "all wrong, twice\n" and not list(changes.KEPT.glob("*")), "not what you looked at: refused, nothing kept")
code, r = act("change-back", **at, path="b.txt", mark=m)
ok(code == 200 and text("b.txt").endswith("five\n") and "b.txt" not in by(view()), "as in the last commit", r)
ok([k["path"] for k in view()["kept"]] == ["b.txt"], "it can be undone")
code, u = act("change-undo", id=r["id"])
ok(code == 200 and text("b.txt") == "all wrong, twice\n" and "all wrong" in git(SHOP, "show", ":b.txt") and "twice" not in git(SHOP, "show", ":b.txt"), "with what was staged", u)
ok(act("change-undo", id=r["id"])[0] == 409 and view()["kept"] == [], "once")
r = act("change-back", **at, path="b.txt", mark=by(view())["b.txt"]["mark"])[1]
put("b.txt", "Claude went on\n")
code, u = act("change-undo", id=r["id"])
ok(code == 409 and text("b.txt") == "Claude went on\n" and "kept at the computer" in u["message"], "changed again since: nothing is overwritten", u)
r = act("change-back", **at, path="new file.txt", mark=by(view())["new file.txt"]["mark"])[1]
ok(not (SHOP / "new file.txt").exists() and "gone" in r["message"], "a new file goes", r)
ok(act("change-undo", id=r["id"])[0] == 200 and text("new file.txt") == "n1\nn2\n" and git(SHOP, "ls-files", "new file.txt") == "", "and comes back, still unknown to git")
(SHOP / "sub/deep.txt").unlink()
r = act("change-back", **at, path="sub/deep.txt", mark=by(view())["sub/deep.txt"]["mark"])[1]
ok(text("sub/deep.txt") == "d\n" and act("change-undo", id=r["id"])[0] == 200 and not (SHOP / "sub/deep.txt").exists(), "a deleted one comes back, and goes again")
if not system.WINDOWS:
    (SHOP / "run.sh").write_text("x")
    (SHOP / "run.sh").chmod(0o755)
    (SHOP / "link").symlink_to("/etc/hostname")
    n = by(view())
    ok(lines(one("link"))[0] == "+/etc/hostname", "a link is shown as a link, not what is behind it")
    ids = [act("change-back", **at, path=p, mark=n[p]["mark"])[1]["id"] for p in ("run.sh", "link")]
    ok(not os.path.lexists(SHOP / "link") and Path("/etc/hostname").exists() and [act("change-undo", id=i)[0] for i in ids] == [200, 200]
       and os.readlink(SHOP / "link") == "/etc/hostname" and os.access(SHOP / "run.sh", os.X_OK), "links and rights survive it")
    (SHOP / "keep.txt").chmod(0o755)
    ok("can be run" in one("keep.txt")["note"], "a changed right is said")
    ok(changes.KEPT.stat().st_mode & 0o77 == 0, "what is kept is yours alone")
    out = TMP / "outside"
    out.mkdir()
    r = act("change-back", **at, path="new file.txt", mark=by(view())["new file.txt"]["mark"])[1]
    d = changes.KEPT / r["id"] / "meta.json"
    d.write_text(json.dumps({**json.loads(d.read_text()), "path": "esc/x"}))
    (SHOP / "esc").symlink_to(out)
    ok(act("change-undo", id=r["id"])[0] == 409 and not list(out.iterdir()), "nothing is written outside the project")
    (SHOP / "esc").unlink()
    (SHOP / "dir").mkdir()
    put("dir/f.txt", "f\n")
    git(SHOP, "add", "dir"), git(SHOP, "commit", "-qm", "Dir")
    shutil.rmtree(SHOP / "dir")
    (out / "f.txt").write_text("not yours")
    (SHOP / "dir").symlink_to(out)
    f = by(view())
    ok(f["dir/f.txt"]["kind"] == "deleted" and act("change-back", **at, path="dir/f.txt", mark=f["dir/f.txt"]["mark"])[0] == 409 and (out / "f.txt").read_text() == "not yours"
       and (SHOP / "dir").is_symlink(), "a folder that became a link: what is behind it is not touched", f)
    code, r = commit("Linked", "dir/f.txt", "dir")
    ok(code == 200 and git(SHOP, "show", "--name-status", "--format=", "HEAD").split() == ["A", "dir", "D", "dir/f.txt"], "and it can be committed", r)
ok(act("change-undo", id="../../x")[0] == 400, "no other id")
git(SHOP, "stash", "-qu"), git(SHOP, "checkout", "-qb", "side"), put("b.txt", "side\n"), git(SHOP, "commit", "-qam", "Side"), git(SHOP, "checkout", "-q", "main")
put("b.txt", "main\n"), git(SHOP, "commit", "-qam", "Main")
subprocess.run(["git", "-C", str(SHOP), "merge", "side"], capture_output=True)
v = view()
ok(by(v)["b.txt"]["kind"] == "conflict" and "merge" in v["why"]["commit"] and "merge" in v["why"]["back"] and act("change-commit", **at, message="x", files={"b.txt": ""})[0] == 409
   and act("change-back", **at, path="b.txt", mark="")[0] == 409, "in the middle of a merge: hands off, and why", v["why"])
git(SHOP, "merge", "--abort")
git(SHOP, "checkout", "-q", "--detach")
ok("No branch" in view()["why"]["commit"], "no branch: no commit that nobody finds again")
git(SHOP, "checkout", "-q", "main")

print("sessions and tasks")
SID = "11111111-2222-3333-4444-555555555555"
p = sessions.PROJECTS_DIR / "x" / f"{SID}.jsonl"
p.parent.mkdir(parents=True)
use = lambda name, **i: json.dumps({"type": "assistant", "cwd": str(SHOP / "sub"), "sessionId": SID, "entrypoint": "cli",  # noqa: E731
                                    "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": name, "input": i}]}})
p.write_text("\n".join([use("Edit", file_path=str(SHOP / "keep.txt")), use("Read", file_path=str(SHOP / "b.txt")), use("Write", file_path=str(TMP / "else.txt")), "{ broken"]) + "\n", encoding="utf-8")
put("keep.txt", "by the session\n"), put("b.txt", "by somebody\n")
v = view(session=SID)
ok({x: f["mine"] for x, f in by(v).items() if x in ("keep.txt", "b.txt")} == {"keep.txt": True, "b.txt": False} and v["folder"] == view()["folder"], "a session: the whole project, and which files it edited", by(v))
ok(not v["working"], "nobody works there")
live.append({"id": SID, "cwd": str(SHOP / "sub"), "status": "busy", "pid": 1, "name": "", "updated": 1})
ok(view()["working"] and view(session=SID)["working"], "somebody does")
live.clear()
ok(call("GET", "/v1/changes?session=../../x")[0] == 400 and call("GET", "/v1/changes?session=99999999-0000")[0] == 409, "no such session")
t = {"id": "task-0123456789", "folder": str(SHOP), "name": "shop", "text": "Fix the cart", "title": "Fix the cart", "own": True, "plan": False, "state": "done", "note": "", "created": 1, "ended": time.time()}
t.update(tasks._copy(t))
remote.ON.parent.mkdir(parents=True, exist_ok=True)
with tasks._edit() as d:
    d["tasks"].append(t)
q = {"task": t["id"]}
(Path(t["copy"]) / "a.txt").write_text("from the task\n")
v = view(**q)
ok(v["branch"] == t["branch"] and list(by(v)) == ["a.txt"] and v["commits"] == [] and v["own"] and v["title"] == "Fix the cart", "a task with a copy: only its own work", v)
code, r = commit("Fix the cart", "a.txt", **q)
ok(code == 200 and t["branch"] in r["message"] and [c["subject"] for c in view(**q)["commits"]] == ["Fix the cart"] and view(**q)["commits"][0]["new"] and text("a.txt") == "a\n", "is committed on its branch", r)
ok(".claude" not in str(by(view())), "the project itself does not list the copy")
ok(tasks.view(ctl.cfg)["tasks"][0]["commits"] == 1 and tasks.view(ctl.cfg)["tasks"][0]["loose"] == 0, "and the task knows about it", tasks.view(ctl.cfg)["tasks"][0])

print("prompts")
P = lambda: call("GET", "/v1/prompts")[1]["prompts"]  # noqa: E731
ok(P() == [], "none yet")
a = act("prompt-save", name=" My  review ", text="Review it\r\nplease")[1]
b = act("prompt-save", name="تست", text="تست‌ها را اجرا کن")[1]
ok([(x["name"], x["text"]) for x in P()] == [("My review", "Review it\nplease"), ("تست", "تست‌ها را اجرا کن")], "saved, in order", P())
ok(act("prompt-save", name="my REVIEW", text="x")[0] == 409 and act("prompt-save", name="x", text=" ")[0] == 409 and act("prompt-save", name="x" * 41, text="x")[0] == 409, "a name once; no empty ones")
ok(act("prompt-save", id=a["id"], name="My review", text="Better")[0] == 200 and P()[0]["text"] == "Better" and len(P()) == 2, "in new words")
act("prompt-first", id=b["id"])
ok([x["id"] for x in P()] == [b["id"], a["id"]], "the best one first")
ok(act("prompt-remove", id=a["id"])[0] == 200 and act("prompt-remove", id=a["id"])[0] == 409 and act("prompt-remove", id="../x")[0] == 400, "removed, once")
ts = [threading.Thread(target=lambda i=i: prompts.save(f"n{i}", "x")) for i in range(12)]
[t.start() for t in ts], [t.join() for t in ts]
ok(len(P()) == 13, "twelve at the same moment, none is lost")
prompts.FILE.write_text("{ broken")
ok(P() == [] and act("prompt-save", name="a", text="b")[0] == 409 and prompts.FILE.read_text() == "{ broken", "a broken file is not overwritten")
prompts.FILE.unlink()

ok(call("GET", "/v1/status")[1]["changes"] is True, "the phone sees that this computer can do it")
ctl.cfg.remote_sessions = False
config.save(ctl.cfg)
ok({call("GET", x)[0] for x in ("/v1/changes?folder=x", "/v1/change?folder=x&path=x", "/v1/prompts")} | {act(n, id="x", folder="x", path="x", mark="x", message="x", name="x", text="x", files={})[0]
   for n in ("change-commit", "change-back", "change-undo", "prompt-save", "prompt-remove", "prompt-first")} == {409}, "with session control off, nothing of this works")

srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + (f"{len(failed)} FAILED: {failed}" if failed else "all good"))
sys.exit(bool(failed))
