# Telegram bot

Your own bot: alerts wherever you are, and `/cl` commands. It stays yours for anything else you build on it.

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. In the app: *Telegram → Bot*, paste the token, **Check**, send `/start` to the bot from
   Telegram, press **Detect** (fills in your chat id), **Save**. Then switch on **Alerts** and, if
   you want, **Answer /cl commands**. TUI: `g`. CLI:

   ```bash
   claude-lock telegram setup --token 123456:ABC…
   claude-lock telegram detect                   # after sending /start to the bot
   claude-lock telegram setup --chat 123456789 --listen
   claude-lock telegram test
   ```

- **Alerts**: drops, freezes, kills, resumes, failovers, exit-country warnings.
- **Commands**: `/cl` (status), `/cl sessions`, `/cl resume [id]`, `/cl dismiss ID` (or `all`), `/cl freeze`, `/cl thaw`,
  `/cl kill`, `/cl exit`, `/cl usage`, `/cl history`, `/cl prompts`, `/cl approve [n]`, `/cl deny [n]`,
  `/cl tokens [on|off|<mode>]`.
  Only your chat ids get answers.
- The token lives in `~/.config/claude-lock/telegram.env` (mode 0600), never in `config.toml`.
  Several chats: `--chat 111,222`. Telegram blocked? `--proxy http://127.0.0.1:2080`.
- **Only one program can read a bot's messages.** With *Answer /cl commands* on, Claude Lock reads
  them and hands every other message to your own command (`--forward ~/bin/handler`, which gets
  `TG_TEXT`, `TG_CHAT`, `TG_ALLOWED`, `TG_UPDATE`). Already have a program reading the bot? Leave
  listening off and let it call `claude-lock tg <words>`, which prints the answer.
