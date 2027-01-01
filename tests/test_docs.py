"""The guides and the help of the apps: every link leads somewhere, every "?" has its words, nothing is left out.
Needs nothing but Python. Run: python3 tests/test_docs.py [--web]   (--web also asks the download pages)"""
import ast
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
bad: list[str] = []


def ok(cond, what, *why):
    print(f"{'  ✓' if cond else '  ✗'} {what}")
    for w in () if cond else why:
        print(f"      {w}")
    if not cond:
        bad.append(what)


def read(p) -> str:
    return (ROOT / p).read_text(encoding="utf-8")


def prose(text: str) -> str:
    return re.sub(r"^```.*?^```", "", text, flags=re.M | re.S)


def anchors(p: Path) -> set[str]:
    """As GitHub names them."""
    res = set()
    for h in re.findall(r"^#+ (.+)$", prose(p.read_text(encoding="utf-8")), re.M):
        h = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", h)
        res.add(re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-"))
    return res


def leads(target: str, here: Path) -> bool:
    path, _, frag = target.partition("#")
    f = (here.parent / path).resolve() if path else here
    return f.exists() and (not frag or frag in anchors(f))


pages = [ROOT / "README.md", ROOT / "ROADMAP.md", ROOT / "mobile/README.md", *sorted((ROOT / "docs").rglob("*.md"))]
links = [(p, t) for p in pages for t in re.findall(r"\]\(([^)\s]+)\)", prose(p.read_text(encoding="utf-8")))]
dead = [f"{p.relative_to(ROOT)}: {t}" for p, t in links if not t.startswith("http") and not leads(t, p)]
ok(not dead, f"{len(links)} links in {len(pages)} pages lead somewhere", *dead)
index = {(ROOT / "docs" / t.partition("#")[0]).resolve() for p, t in links if p == ROOT / "docs/README.md" and not t.startswith("http")}
lost = [str(p.relative_to(ROOT)) for p in pages if "docs" in p.relative_to(ROOT).parts and p.name != "README.md" and p not in index]
ok(not lost, "every guide is in the list of guides", *lost)
ok(len(read("README.md").splitlines()) <= 120, "the README stays short")

# ---------- help ----------
h = json.loads(read("claudelock/help.json"))
topics = h["topics"]
ok(read("claudelock/help.json") == read("mobile/assets/help.json"), "the phone has the same help (else: scripts/version.sh VERSION)")
dead = [f"{k}: {t['doc']}" for k, t in topics.items() if not leads(t["doc"], ROOT / "docs/README.md")]
ok(not dead, f"{len(topics)} help topics lead to their guide", *dead)
ok(all(t["title"] and t["what"] and all(len(i) == 2 and all(i) for i in t["items"])
       and set(t.get("not_on_phone", [])) <= {i[0] for i in t["items"]} for t in topics.values()), "and say what it is")



def asked(path: str) -> set[str]:
    """The topics a desktop app shows: helped(group, "topic"), Group(…, about="topic"), help_button("topic")."""
    res = set()
    for n in ast.walk(ast.parse(read(path))):
        if isinstance(n, ast.Call):
            name = getattr(n.func, "id", "")
            got = n.args[1:2] if name == "helped" else n.args[:1] if name == "help_button" else [k.value for k in n.keywords if k.arg == "about"]
            res |= {x.value for x in got if isinstance(x, ast.Constant)}
    return res


gtk, qt = asked("claudelock/gui.py"), asked("claudelock/gui_win.py") | asked("claudelock/qt_widgets.py")
dart = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "mobile/lib").glob("*.dart"))
phone = set(re.findall(r"help: '(\w+)'|HelpButton\('(\w+)'", dart))
phone = {a or b for a, b in phone}
ok(gtk == qt, f"Linux and Windows explain the same {len(gtk)} sections", f"only one of them: {sorted(gtk ^ qt)}")
ok(gtk | phone == set(topics), f"every ? has its words, and the phone has {len(phone)} of them",
   f"no words: {sorted((gtk | phone) - set(topics))}", f"never shown: {sorted(set(topics) - gtk - phone)}")

# a section that opens a screen has to have one: these are parts of another section, or say it all in their title
PLAIN = {"Not up to date", "The project", "Ready", "Not trusted yet", "Open here", "Earlier conversations", "Commit", "Put back", "What happened",
         "Its own copy", "Task", "To start from", "New", "About", "2. Say who it talks to"}
bare = []
for p in sorted((ROOT / "mobile/lib").glob("*.dart")):
    t = p.read_text(encoding="utf-8")
    for m in re.finditer(r"(?<![\w.])Section\(\s*((?:help: '\w+',\s*)?)title: ('(?:[^'\\]|\\.)*')?", t):
        name = (m[2] or "").strip("'")
        if not m[1] and name and name not in PLAIN:
            bare.append(f"{p.name}: {name}")
ok(not bare, "no section of the phone app without its ?", *bare)

# ---------- reference ----------
cli = read("claudelock/cli.py")
cmds = [n for n, rest in re.findall(r'sub\.add_parser\("([\w-]+)"(.*)', cli) if "SUPPRESS" not in rest]
ref = read("docs/reference/commands.md")
ok(not (m := [c for c in cmds if not re.search(rf"claude-lock (?:\w+ \| )?{c}\b", ref) and not re.search(rf"\| {c}\b", ref)]),
   f"all {len(cmds)} commands are in the reference", *m)
INTERNAL = {"rule_name", "claude_settings", "check_url", "no_proxy", "service", "exit_check_url", "phone_through", "telegram_env"}
keys = re.findall(r"^    (\w+): (?:str|int|bool|list) =", read("claudelock/config.py"), re.M)
ref = read("docs/reference/settings.md")
ok(not (m := [k for k in keys if k not in INTERNAL and f"`{k}`" not in ref]), f"all {len(keys) - len(INTERNAL)} settings are in the reference", *m)

if "--web" in sys.argv:
    from concurrent.futures import ThreadPoolExecutor

    def ask(u: str) -> str:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return "" if r.status < 400 else f"{u}: {r.status}"
        except OSError as e:
            return f"{u}: {e}"
    web = sorted({t for _p, t in links if t.startswith("http")} | set(h["links"].values()))
    with ThreadPoolExecutor(8) as ex:
        gone = [x for x in ex.map(ask, web) if x]
    ok(not gone, f"{len(web)} web pages answer", *gone)

print("\nall good" if not bad else f"\n{len(bad)} wrong")
sys.exit(bool(bad))
