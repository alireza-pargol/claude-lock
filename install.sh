#!/usr/bin/env bash
# Install (or update) Claude Lock for this user: desktop app, terminal UI, CLI and watchdog.
#   ./install.sh             install or update
#   ./install.sh --uninstall remove the app (run 'claude-lock off' first to undo the lock itself)
set -euo pipefail

SRC=$(cd "$(dirname "$0")" && pwd)
APP_ID=io.github.alirezapargol.ClaudeLock
VENV=${CLAUDE_LOCK_VENV:-$HOME/.local/share/claude-lock/venv}
BIN=$HOME/.local/bin
APPS=$HOME/.local/share/applications
ICONS=$HOME/.local/share/icons/hicolor/scalable/apps
STATE=${XDG_STATE_HOME:-$HOME/.local/state}/claude-lock
UNIT=$HOME/.config/systemd/user/claude-lock.service

say() { printf '\033[1;38;5;173m›\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

if [ "${1:-}" = "--uninstall" ]; then
  [ -s "$UNIT" ] && systemctl --user is-active --quiet claude-lock.service &&
    die "the lock is still on: run 'claude-lock off' first"
  if [ -x "$VENV/bin/python" ]; then
    "$VENV/bin/python" -I -m claudelock.tokens --forget || true
    "$VENV/bin/python" -I -m claudelock.learn --forget || true
    "$VENV/bin/python" -I -m claudelock.remote --forget || true
  fi
  rm -f "$BIN/claude-lock" "$BIN/claude-lock-sync" "$APPS/$APP_ID.desktop" "$ICONS/$APP_ID.svg" "$UNIT"
  rm -rf "$VENV"
  say "removed (settings kept in ~/.config/claude-lock, history in $STATE)"
  exit 0
fi

# The system Python: GTK's bindings (python3-gi) live in its site-packages, not in uv's own Pythons.
PY=${CLAUDE_LOCK_PYTHON:-$( [ -x /usr/bin/python3 ] && echo /usr/bin/python3 || command -v python3 )}
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || die "Python 3.11 or newer is needed ($PY)"

say "Python environment: $VENV"
mkdir -p "$(dirname "$VENV")" "$BIN" "$APPS" "$ICONS" "$STATE"
want=$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
if [ -f "$VENV/pyvenv.cfg" ] && ! grep -q "^home = $(dirname "$(readlink -f "$PY")")\$" "$VENV/pyvenv.cfg"; then
  say "venv was built on another Python: rebuilding it on $PY ($want)"
  rm -rf "$VENV"
fi
PATH=$PATH:$HOME/.local/bin   # uv's own place; a shell over ssh often does not have it
if command -v uv >/dev/null; then
  [ -x "$VENV/bin/python" ] || uv venv -q --python "$PY" --system-site-packages "$VENV"
  uv pip install -q --python "$VENV/bin/python" -e "$SRC"
else
  [ -x "$VENV/bin/python" ] || "$PY" -m venv --system-site-packages "$VENV"
  "$VENV/bin/pip" install -q -e "$SRC"
fi

# The first version was a bash script; keep it as a reference, then point the commands at the app.
for f in claude-lock claude-lock-sync; do
  if [ -f "$BIN/$f" ] && [ ! -L "$BIN/$f" ] && head -c 200 "$BIN/$f" | grep -q bash &&
     ! grep -q "Claude Lock app" "$BIN/$f"; then
    cp "$BIN/$f" "$STATE/$f.sh.legacy"
    say "old $f script kept as $STATE/$f.sh.legacy"
  fi
done
ln -sfn "$VENV/bin/claude-lock" "$BIN/claude-lock"
rm -f "$BIN/claude-lock-sync"
cat > "$BIN/claude-lock-sync" <<'EOF'
#!/usr/bin/env bash
# Claude Lock app: kept for old habits; same as 'claude-lock sync'.
exec "$HOME/.local/bin/claude-lock" sync "$@"
EOF
chmod +x "$BIN/claude-lock-sync"

say "desktop entry and icon"
install -m644 "$SRC/data/$APP_ID.svg" "$ICONS/$APP_ID.svg"
sed "s|@BIN@|$VENV/bin/claude-lock|g" "$SRC/data/$APP_ID.desktop" > "$APPS/$APP_ID.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database -q "$APPS" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

if ! "$VENV/bin/python" -c 'import gi; gi.require_version("Adw", "1"); from gi.repository import Adw' 2>/dev/null; then
  say "no GTK 4 / libadwaita here: the terminal UI works; for the desktop app install"
  echo "    Debian/Ubuntu: sudo apt install python3-gi python3-gi-cairo gir1.2-adw-1    Fedora: sudo dnf install python3-gobject libadwaita"
elif ! "$VENV/bin/python" -c 'import cairo' 2>/dev/null; then
  say "one optional package is missing; the icon beside the clock needs it:"
  echo "    Debian/Ubuntu: sudo apt install python3-gi-cairo    Fedora: sudo dnf install python3-cairo"
fi

# Point an existing watchdog at the new code. Restart it only while the proxy is live:
# a restart against a dead proxy would freeze every Claude session within seconds.
if [ -f "$UNIT" ]; then
  if [ "$("$VENV/bin/claude-lock" install-service)" = changed ] || ! grep -q "$VENV" "$UNIT"; then
    say "watchdog unit now runs the app"
  fi
  if systemctl --user is-active --quiet claude-lock.service; then
    proxy=$("$VENV/bin/python" -c 'from claudelock import config; print(config.load().proxy)')
    url=$("$VENV/bin/python" -c 'from claudelock import config; print(config.load().check_url)')
    code=$(curl -s -o /dev/null -w '%{http_code}' --noproxy '' --max-time 8 -x "$proxy" "$url" || true)
    if [[ "$code" =~ ^[1-5][0-9][0-9]$ ]]; then
      systemctl --user restart claude-lock.service
      say "watchdog restarted on the new code (proxy live, HTTP $code)"
    else
      say "proxy is not answering right now: watchdog NOT restarted. Run 'systemctl --user restart claude-lock' once it is live."
    fi
  fi
fi

# The phone API and the Telegram bot are long-running too: put them on the new code (they never
# touch the route, so this is safe even while the proxy is down). The desktop window restarts itself.
for u in claude-lock-api.service claude-lock-bot.service; do
  if systemctl --user is-active --quiet "$u"; then
    systemctl --user restart "$u" && say "$u restarted on the new code"
  fi
done

case ":$PATH:" in *":$BIN:"*) ;; *) say "add $BIN to your PATH";; esac
say "done. Open 'Claude Lock' from the app menu, or run: claude-lock (GUI), claude-lock tui, claude-lock status"
