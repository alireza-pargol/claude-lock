#!/usr/bin/python3
"""sudo askpass for the desktop app: a small password dialog that prints the password."""
import shutil
import subprocess
import sys

prompt = sys.argv[1] if len(sys.argv) > 1 else "Password"

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk
except Exception:
    if shutil.which("zenity"):
        r = subprocess.run(["zenity", "--password", "--title=Claude Lock"], capture_output=True, text=True)
        sys.stdout.write(r.stdout)
        sys.exit(r.returncode)
    sys.exit(1)

result = {"pw": None}


def on_activate(app):
    win = Adw.Window(application=app, title="Claude Lock", default_width=380, resizable=False, modal=True)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                  margin_top=24, margin_bottom=24, margin_start=24, margin_end=24)
    icon = Gtk.Image(icon_name="dialog-password-symbolic", pixel_size=48)
    icon.add_css_class("accent")
    box.append(icon)
    title = Gtk.Label(label="Administrator password")
    title.add_css_class("title-2")
    box.append(title)
    sub = Gtk.Label(label="Claude Lock needs it to change /etc/hosts or restart Throne's core.",
                    wrap=True, justify=Gtk.Justification.CENTER)
    sub.add_css_class("dim-label")
    box.append(sub)
    entry = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="Password")
    box.append(entry)
    btns = Gtk.Box(spacing=10, homogeneous=True)
    cancel = Gtk.Button(label="Cancel")
    ok = Gtk.Button(label="Authenticate")
    ok.add_css_class("suggested-action")
    for b in (cancel, ok):
        b.add_css_class("pill")
        btns.append(b)
    box.append(btns)
    win.set_content(box)

    def submit(*_):
        result["pw"] = entry.get_text()
        win.close()

    entry.connect("activate", submit)
    ok.connect("clicked", submit)
    cancel.connect("clicked", lambda *_: win.close())
    win.present()
    entry.grab_focus()


app = Adw.Application(application_id="io.github.alirezapargol.ClaudeLock.Askpass")
app.connect("activate", on_activate)
app.run([])
if result["pw"] is None:
    sys.exit(1)
print(result["pw"])
