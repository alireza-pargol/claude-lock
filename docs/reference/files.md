# Files it touches

| What | Where |
|---|---|
| Route rule, profile binding | Throne's DB (backed up first) |
| Proxy for Claude Code | `env` in `~/.claude/settings.json` (backed up first) |
| Direct-access block | `/etc/hosts` (between `# BEGIN claude-lock` / `# END claude-lock`) |
| Kill-switch | nftables `table inet claude_lock`, `/etc/claude-lock/killswitch.nft`, `claude-lock-killswitch.service` |
| Route metric (link lock) | the NetworkManager connection; the old value in `~/.local/state/claude-lock/reroute.json` |
| Services (user) | `claude-lock` (watchdog), `claude-lock-api` (phone), `claude-lock-bot` (Telegram) |
| Settings | `~/.config/claude-lock/` (`config.toml`, `telegram.env`, `api/`) |
| State, history, logs | `~/.local/state/claude-lock/` (`events.jsonl`, `history.jsonl`, `ops/` …) |
| Session control | `hooks` in `~/.claude/settings.json` (backed up first); messages and answers on their way in `remote/` in the state folder |
| Token saver | `enabledPlugins`, `pluginConfigs`, `autoCompactWindow` in `~/.claude/settings.json` (backed up first, to `settings.json.before-tokens`); `tokens.json`, `tokens-live.json`, `tokens-own.json` in the state folder |
| Learning | `enabledPlugins`, `pluginConfigs` in `~/.claude/settings.json`; what it learned in `~/.claude/plugins/store/tailor_*.json`; `learn.json`, `learn-live.json`, `learn-own.json` in the state folder |
| Both mods | the `claude-lock` plugin marketplace, if Claude Lock added it (`mods-own.json` in the state folder) |

`claude-lock off` undoes all of the lock (hosts, kill-switch, route metric, Throne rule and binding,
proxy env, watchdog) and unfreezes every session.
