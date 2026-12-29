"""The token saver and the learning mod on Linux: the real `claude plugin` commands against an empty
Claude Code configuration, the uninstaller's clean-up, where claude is looked for, the terminal app
and the GTK window. Your own settings are never touched and no window action is really run.

Run: python tests/test_mods.py          every part, side by side
     python tests/test_mods.py tui      one part: tokens, learn, find, tui, gtk
Parts that need something this computer lacks (claude, GTK, Xvfb) say so and are skipped."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARTS = ("tokens", "learn", "find", "tui", "gtk")
SKIP = 77
TMP: list = []


def leave(code):
    """Out at once, from inside a main loop too, with the temporary folder gone."""
    for d in TMP:
        shutil.rmtree(d, ignore_errors=True)
    os._exit(code)


def ok(cond, what):
    print(("  ✓ " if cond else "  ✗ ") + what, flush=True)
    if not cond:
        leave(1)


def skip(why):
    print(f"  - skipped: {why}", flush=True)
    leave(SKIP)


def run_all() -> int:
    procs = {}
    for part in PARTS:
        cmd = [sys.executable, "-u", __file__, part]
        env = dict(os.environ)
        if part == "gtk" and shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a", *cmd]
            # its own display, no session bus: nothing appears on, or talks to, the real desktop
            env.update(GDK_BACKEND="x11", GSK_RENDERER="cairo", GDK_DEBUG="no-portals", GTK_A11Y="none",
                       GIO_USE_VFS="local", GSETTINGS_BACKEND="memory", DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent")
        procs[part] = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    bad = []
    for part, p in procs.items():
        try:
            text = p.communicate(timeout=90)[0]
        except subprocess.TimeoutExpired:
            p.kill()
            text = p.communicate()[0] + "\n  ✗ timed out"
        print(f"== {part}\n{text.rstrip()}")
        if p.returncode not in (0, SKIP):
            bad.append(part)
    print(f"\nFAILED: {', '.join(bad)}" if bad else "\nall good")
    return bool(bad)


def isolate() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="claude-lock-mods-"))
    TMP.append(tmp)
    (tmp / "claude").mkdir()
    os.environ.update(CLAUDE_CONFIG_DIR=str(tmp / "claude"), XDG_STATE_HOME=str(tmp / "state"),
                      XDG_CONFIG_HOME=str(tmp / "config"), XDG_CACHE_HOME=str(tmp / "cache"))
    sys.path.insert(0, str(ROOT))
    from claudelock import config
    config.STATE_DIR.mkdir(parents=True)
    return tmp


def lifecycle(name: str, tmp: Path) -> None:
    from claudelock import learn, modkit, tokens
    mod, drop = {"tokens": (tokens, tokens.forget), "learn": (learn, learn.cleanup)}[name]
    if not modkit.find_claude():
        skip("no Claude Code with mod support here")
    s = tmp / "claude/settings.json"
    before = {"model": "opus", "env": {"FOO": "سلام"}}
    s.write_text(json.dumps(before, ensure_ascii=False), encoding="utf-8")

    def now():
        return json.loads(s.read_text(encoding="utf-8"))

    def kept():
        return {k: v for k, v in now().items() if v} == before      # empty plugin tables may stay
    mod.turn_on(s)
    ok(mod.status(s)["enabled"] and now()["env"] == before["env"], "on: installed and enabled, other settings kept")
    ok(now()["pluginConfigs"][mod.ID]["options"]["stateDir"] == str(tmp / "state/claude-lock"), "pointed at the state folder")
    mod.turn_off(s)
    ok(not mod.status(s)["enabled"] and "autoCompactWindow" not in now(), "off: disabled, its settings undone")
    mod.turn_on(s)
    mod.turn_off(s, remove=True)
    ok(kept(), "remove: settings.json is as it was before")
    ok(modkit.MARKET not in modkit.claude("plugin", "marketplace", "list"), "its marketplace is gone")
    mod.turn_on(s)
    ok("removed" in drop(s) and kept(), "uninstalling the app takes it out")


def find(tmp: Path) -> None:
    from claudelock import modkit
    home = tmp / "home"
    for v in ("v9.1.0", "v22.3.0"):
        f = home / f".nvm/versions/node/{v}/bin/claude"
        f.parent.mkdir(parents=True)
        f.write_text("#!/bin/sh\n")
        f.chmod(0o755)
    os.environ.update(HOME=str(home), PATH="/nonexistent")
    got = [c for c in modkit.candidates() if c.startswith(str(home))]
    ok([Path(c).parts[-3] for c in got] == ["v22.3.0", "v9.1.0"], "an nvm install is found off the PATH, the newest first")


def sample(tmp: Path) -> None:
    """Both mods on, with numbers as the mods write them, and a rule full of markup."""
    from claudelock import config, learn, tokens
    s = tmp / "claude/settings.json"
    s.write_text(json.dumps({"enabledPlugins": {tokens.ID: True, learn.ID: True}}))
    real = config.load

    def load(*a, **k):
        c = real(*a, **k)
        c.claude_settings = str(s)
        c.auto_connect = c.tray = False              # the rest of the status is this computer's own: leave it alone
        return c
    config.load = load
    now = int(time.time() * 1000)
    tokens.TOKENS.write_text(json.dumps({"mode": "auto", "baseline": 180_000}))
    tokens.LIVE.write_text(json.dumps({
        "updatedAt": now, "profile": "balanced", "context": 90_000, "trigger": 250_000, "savedPercent": 37,
        "limits": [{"kind": "five_hour", "percentUsed": 41}],
        "totals": {"requests": 60, "contextSum": 5_400_000, "compactions": 3}}))
    learn.LIVE.write_text(json.dumps({
        "updatedAt": now, "sessions": 9, "trend": {"first": 2.5, "lately": 0.8},
        "rules": [{"id": "a", "text": "Use <tabs> & [b]short[/b] answers", "inUse": True, "strength": 3}]}))


def tui(tmp: Path) -> None:
    sample(tmp)
    from claudelock import tui as ui
    acts = []

    async def go():
        app = ui.ClaudeLockTUI()
        app.run_op = lambda fn, *a, **k: acts.append(fn.__name__)
        async with app.run_test(size=(130, 60)) as p:
            for _ in range(100):
                await p.pause(0.2)
                if app.snap:
                    break
            await p.pause(0.5)
            ok(not acts, "opening it starts nothing")
            ok("saving ~37%" in str(app.query_one("#t-tok").render()), "the token saver row shows the numbers")
            ok("2.5 → 0.8" in str(app.query_one("#t-learn").render()), "the learning row shows the trend")
            for k in "oOnN":
                await p.press(k)
            await p.pause(0.3)
            ok(acts == ["tokens_off", "tokens_mode", "learn_off", "learn_mode"], "o O n N start the right actions")
    asyncio.run(go())


def gtk(tmp: Path) -> None:
    if not shutil.which("xvfb-run"):
        skip("no xvfb-run")
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gio, GLib
    except (ImportError, ValueError):
        skip("no GTK 4 / libadwaita")
    sample(tmp)
    from claudelock import gui
    acts = []
    gui.Window.act = lambda self, fn, *a, **k: acts.append((fn.__name__, *a))

    def check(w):
        if not w.snap or w.updating:
            return True
        try:
            ok(w.sw_tok.get_active() and w.sw_learn.get_active() and not acts, "both switches show on, and starting it runs nothing")
            ok("saving ~37%" in w.r_tok.get_subtitle(), "the usage row shows the numbers")
            text = w.r_learn.get_subtitle()             # as set, or as drawn: libadwaita versions differ
            ok("Use <tabs> & [b]" in text or "Use &lt;tabs&gt; &amp; [b]" in text, "a learned rule with markup in it is shown as text")
            w.sw_tok.set_active(False)
            w.sw_learn.set_active(False)
            w.row_tmode.set_selected(3)
            w.row_lmode.set_selected(1)
            ok(acts == [("tokens_off",), ("learn_off",), ("tokens_mode", "saver"), ("learn_mode", "frozen")],
               "switches and modes start the right actions")
            w.confirm_learn_reset()
            ok(len(acts) == 4, "forgetting everything asks first")
        except Exception as e:                          # GLib would only print it and go on
            ok(False, repr(e))
        leave(0)

    def up(app):
        w = gui.Window(app)
        w.present()
        GLib.timeout_add(300, check, w)
        GLib.timeout_add_seconds(40, lambda: ok(False, "the window never got its status"))
    app = Adw.Application(application_id="io.github.alirezapargol.ClaudeLockTest", flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", up)
    app.run([])
    ok(False, "the window did not open")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(run_all())
    part = sys.argv[1]
    where = isolate()
    try:
        lifecycle(part, where) if part in ("tokens", "learn") else {"find": find, "tui": tui, "gtk": gtk}[part](where)
    finally:
        shutil.rmtree(where, ignore_errors=True)
