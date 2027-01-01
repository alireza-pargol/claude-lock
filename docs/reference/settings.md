# Settings

`~/.config/claude-lock/config.toml` (`claude-lock config` prints the path). Missing keys use the
defaults; most of them can be changed in the app.

| Key | Default | |
|---|---|---|
| `throne_db`, `throne_dir` | `~/.config/Throne/config/throne.db`, `/opt/Throne` | where Throne lives |
| `route_profile_id` | `0` | Throne route profile that gets the Claude rule (0: the one Throne is using) |
| `profile_id` | | the pinned profile (kept in sync with the rule) |
| `proxy` | `http://127.0.0.1:2080` | Throne's mixed inbound |
| `interval`, `fails_to_kill` | `4`, `2` | seconds between checks, failures before acting |
| `on_drop` | `"freeze"` | or `"kill"` |
| `freeze_max` | `600` | seconds frozen before killing (and later reopening) |
| `ok_to_recover` | `3` | good checks in a row before thawing / reopening |
| `auto_resume` | `true` | reopen sessions killed mid-task |
| `resume_in` | `"auto"` | `gnome-terminal`, `konsole`, `tmux`, `tmux+terminal` … |
| `resume_prompt` | *(continue the task…)* | what Claude is told when reopened |
| `resume_max` | `3` | automatic reopens per session in 30 min |
| `reroute_rest` | `true` | move the default route off Claude's card |
| `auto_reconnect` | `true` | bring the locked card back up when it drops |
| `failover_profiles`, `failover_after` | `[]`, `60` | backup profiles |
| `smart_route` | `false` | measure the profiles all the time, and after a drop go to the healthiest |
| `exit_check_every` | `300` | seconds between exit checks |
| `freeze_on_bad_exit` | `true` | treat a blocked exit country like a drop |
| `auto_connect` | `true` | start Throne when it is not running, while the lock is on |
| `tray` | `true` | the icon beside the clock; closing the window keeps the app there |
| `daily_report`, `daily_report_hour` | `false`, `21` | one summary a day, at this hour |
| `kill_switch` | `true` | load the nftables kill-switch with the lock |
| `api_enabled`, `api_port` | `false`, `8743` | phone access |
| `project_dirs`, `tasks_at_once` | `[]`, `2` | [tasks](../guide/tasks.md): more folders to look for projects in, and how many tasks run at the same time |
| `remote_sessions` | `false` | [control sessions](../guide/remote-sessions.md) from the phone; switch it in the app or with `claude-lock phone control`, which also add the hooks |
| `remote_notify_after` | `10` | seconds a question stays open before the phone gets a notification |
| `telegram`, `telegram_listen`, `telegram_forward`, `telegram_proxy` | | the bot |
| `domains_suffix`, `hosts_names`, `block_ranges`, `blocked_countries` | from `rules.json` | entries you add here are **added** to the shared rules |

The domains, hosts, IP ranges and countries come from
[`claudelock/rules.json`](../../claudelock/rules.json), shared with the phone app: a new domain added
there reaches every install and phone.
