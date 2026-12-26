"""Your own Telegram bot for Claude Lock: alerts out, and (optionally) /cl commands in.

The token and the chat IDs live in a private file (0600), never in config.toml. Telegram lets only
one program read a bot's incoming messages, so listening is optional: either Claude Lock listens
(and hands every other message to your own command, so the bot stays yours for anything else), or
your own program listens and calls `claude-lock tg <words>` for the /cl messages."""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import files, system
from .config import CONFIG_DIR, STATE_DIR, Config
from .system import OpError

DEFAULT_ENV = CONFIG_DIR / "telegram.env"
BOT_STATE = STATE_DIR / "bot.json"          # listener heartbeat: {"at", "ok", "error", "bot"}
OFFSET = STATE_DIR / "bot-offset"
SERVICE = "claude-lock-bot.service"
COMMANDS = [("cl", "Claude Lock: status · sessions · resume · freeze · thaw · kill · exit · tokens · learn")]


# ---------- credentials ----------
def creds(cfg: Config) -> tuple[str, list[str]]:
    """(token, chat ids) from the env file (TOKEN=..., CHAT_ID=a,b)."""
    try:
        text = files.read_text(Path(os.path.expanduser(cfg.telegram_env)))
    except OSError:
        return "", []
    env = {}
    for ln in text.splitlines():
        if "=" in ln and not ln.lstrip().startswith("#"):
            k, v = ln.split("=", 1)
            env[k.strip()] = v.strip().strip('"\'')
    chats = [c.strip() for c in env.get("CHAT_ID", "").replace(" ", ",").split(",") if c.strip()]
    return env.get("TOKEN", ""), chats


def save_creds(path: str, token: str, chats: list[str]) -> None:
    p = Path(os.path.expanduser(path))
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"# Claude Lock Telegram bot (keep private)\nTOKEN={token}\nCHAT_ID={','.join(chats)}\n")
    files.replace(tmp, p)
    os.chmod(p, 0o600)


def mask(token: str) -> str:
    return f"{token[:6]}…{token[-4:]}" if len(token) > 12 else ("set" if token else "")


# ---------- Bot API ----------
class TgError(OpError):
    def __init__(self, msg: str, code: int = 0):
        super().__init__(msg)
        self.code = code


def api(token: str, method: str, params: dict | None = None, timeout: float = 15, proxy: str = "") -> dict | list:
    if not token:
        raise TgError("No bot token set")
    data = urllib.parse.urlencode({k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
                                   for k, v in (params or {}).items()}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=data)
    handlers = [urllib.request.ProxyHandler({"https": proxy, "http": proxy} if proxy else {})]
    try:
        with urllib.request.build_opener(*handlers).open(req, timeout=timeout) as r:
            d = json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read())
        except ValueError:
            raise TgError(f"Telegram answered HTTP {e.code}", e.code)
        raise TgError(_why(d.get("error_code", e.code), d.get("description", "")), d.get("error_code", e.code))
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise TgError(f"Cannot reach Telegram: {getattr(e, 'reason', e)}")
    if not d.get("ok"):
        raise TgError(_why(d.get("error_code", 0), d.get("description", "")), d.get("error_code", 0))
    return d["result"]


def _why(code: int, desc: str) -> str:
    if code == 401:
        return "The bot token is wrong (Telegram says unauthorized)"
    if code == 409:
        return ("Another program is already reading this bot's messages. Turn listening off here, "
                "or stop the other program")
    if code == 400 and "chat not found" in desc.lower():
        return "Chat not found: send /start to your bot first, then try again"
    if code == 403:
        return "The bot cannot write to this chat: send /start to it (or unblock it) first"
    return f"Telegram error {code}: {desc}"


def bot_info(cfg: Config, token: str | None = None) -> dict:
    return api(token if token is not None else creds(cfg)[0], "getMe", proxy=cfg.telegram_proxy, timeout=10)


def detect_chats(cfg: Config, token: str) -> list[dict]:
    """Chats that recently wrote to the bot. Peeks only: messages stay unread for whoever listens."""
    res, seen = [], set()
    for u in api(token, "getUpdates", {"timeout": 0, "limit": 100}, proxy=cfg.telegram_proxy, timeout=10):
        m = u.get("message") or u.get("edited_message") or (u.get("callback_query") or {}).get("message") or {}
        ch = m.get("chat") or {}
        if ch.get("id") is None or ch["id"] in seen:
            continue
        seen.add(ch["id"])
        name = ch.get("title") or " ".join(x for x in (ch.get("first_name"), ch.get("last_name")) if x) or ""
        if ch.get("username"):
            name += f" @{ch['username']}"
        res.append({"id": str(ch["id"]), "name": name.strip(), "type": ch.get("type", "")})
    return res


def send(cfg: Config, text: str, token: str | None = None, chats: list[str] | None = None) -> int:
    """Send text to every chat; returns how many got it. Raises only when none did."""
    tok, ids = creds(cfg)
    tok = token or tok
    ids = chats or ids
    if not tok or not ids:
        raise TgError("Set the bot token and at least one chat ID first")
    ok, err = 0, None
    for c in ids:
        try:
            api(tok, "sendMessage", {"chat_id": c, "text": text[:4000], "disable_web_page_preview": "true"},
                proxy=cfg.telegram_proxy)
            ok += 1
        except TgError as e:
            err = e
    if not ok and err:
        raise err
    return ok


def send_detached(cfg: Config, text: str) -> None:
    """Fire and forget from the watchdog: a slow Telegram must never delay a freeze."""
    import threading

    def go():
        try:
            send(cfg, text)
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()


# ---------- listener (claude-lock bot) ----------
def heartbeat() -> dict:
    try:
        return json.loads(files.read_text(BOT_STATE))
    except (OSError, ValueError):
        return {}


def _beat(**kw) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        files.write_text(BOT_STATE, json.dumps({"at": time.time(), **kw}))
    except OSError:
        pass


def _forward(cfg: Config, u: dict, msg: dict, allowed: bool) -> None:
    if not cfg.telegram_forward.strip():
        return
    env = dict(os.environ, TG_UPDATE=json.dumps(u, ensure_ascii=False), TG_TEXT=msg.get("text", ""),
               TG_CHAT=str((msg.get("chat") or {}).get("id", "")), TG_ALLOWED="1" if allowed else "0")
    try:
        cmd, shell = cfg.telegram_forward, True
        if system.WINDOWS:      # not cmd.exe: it pastes %TG_TEXT% into the command, so a stranger's message could run
            cmd, shell = system.powershell(cmd), False                       # $env:TG_TEXT stays plain text
        subprocess.Popen(cmd, shell=shell, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def listen(cfg: Config, answer) -> None:
    """Long-poll the bot. /cl … from an allowed chat → answer(words) is sent back; anything else is
    handed to telegram_forward. Never exits on errors (backs off instead)."""
    token, chats = creds(cfg)
    if not token:
        print("[claude-lock bot] no token: nothing to do", flush=True)
        _beat(ok=False, error="No bot token set")
        while True:
            time.sleep(3600)
    try:
        me = bot_info(cfg)["username"]
    except TgError as e:
        me = ""
        print(f"[claude-lock bot] getMe failed: {e}", flush=True)
    print(f"[claude-lock bot] listening as @{me} for chats {chats}", flush=True)
    try:
        off = int(OFFSET.read_text())
    except (OSError, ValueError):
        off = 0
    backoff = 5
    while True:
        try:
            ups = api(token, "getUpdates", {"timeout": 50, "offset": off + 1,
                                            "allowed_updates": ["message", "callback_query"]},
                      timeout=65, proxy=cfg.telegram_proxy)
            _beat(ok=True, bot=me)
            backoff = 5
        except TgError as e:
            _beat(ok=False, error=str(e), bot=me, conflict=e.code == 409)
            print(f"[claude-lock bot] {e}", flush=True)
            time.sleep(60 if e.code == 409 else backoff)
            backoff = min(backoff * 2, 300)
            continue
        for u in ups:
            off = max(off, u["update_id"])
            files.write_text(OFFSET, str(off))
            cq = u.get("callback_query")
            msg = u.get("message") or (cq or {}).get("message") or {}
            chat = str((msg.get("chat") or {}).get("id", ""))
            allowed = chat in chats
            text = (cq.get("data", "") if cq else msg.get("text", "")).strip()
            first = text.split(" ", 1)[0].split("@", 1)[0].lower() if text else ""
            if allowed and first in ("/cl", "/start"):
                words = text.split()[1:] if first == "/cl" else ["help"]
                try:
                    reply = answer(words)
                except Exception as e:          # an answer must never kill the listener
                    reply = f"✗ {e}"
                try:
                    if cq:
                        api(token, "answerCallbackQuery", {"callback_query_id": cq["id"]}, proxy=cfg.telegram_proxy)
                    api(token, "sendMessage", {"chat_id": chat, "text": reply[:4000]}, proxy=cfg.telegram_proxy)
                except TgError as e:
                    print(f"[claude-lock bot] reply failed: {e}", flush=True)
            else:
                _forward(cfg, u, msg, allowed)
