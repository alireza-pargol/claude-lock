// Everything the desktop app can switch: the lock, what happens on a drop, the Claude Code mods, Telegram, phones.
import 'package:flutter/material.dart';

import 'model.dart';
import 'overview.dart';
import 'route.dart';
import 'widgets.dart';

class ControlScreen extends StatelessWidget {
  const ControlScreen(this.m, {super.key});
  final ComputerModel m;

  static const _saverHelp = {
    'auto': 'picks from your 5-hour and weekly usage',
    'quality': 'compacts late',
    'balanced': 'compacts at a middle size',
    'saver': 'compacts early, saves the most',
    'off': 'installed, but changes nothing',
  };
  static const _learnHelp = {
    'on': 'learns, and uses what it learned',
    'frozen': 'uses what it learned, learns nothing new',
    'off': 'installed, but changes nothing',
  };

  @override
  Widget build(BuildContext context) => ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
        if (!m.complete)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Card(
              margin: EdgeInsets.zero,
              color: Theme.of(context).colorScheme.tertiaryContainer,
              child: const ListTile(
                leading: Icon(Icons.system_update_alt_rounded),
                title: Text('Update Claude Lock on the computer'),
                subtitle: Text('It runs an older version: some settings show here after the update.'),
              ),
            ),
          ),
        _protection(context),
        _profile(context),
        if (m.complete) _drop(context),
        if (m.settings['auto_connect'] != null) _automatic(context),
        if (m.s['tokens'] != null) _tokens(context),
        if (m.s['learn'] != null) _learn(context),
        if (m.complete) _telegram(context),
        if (m.complete) _phones(context),
      ]);

  VoidCallback? _do(VoidCallback f) => m.busy == null ? f : null;

  Widget _protection(BuildContext context) {
    final locked = m.want('lock', m.s['lock'] != 'off');
    final link = m.want<String?>('link', m.linkLock);
    ValueChanged<bool>? linkSwitch(String kind, String name) => m.busy != null || (m.link(kind) == null && link != kind)
        ? null
        : (on) async {
            final other = m.link(kind)?['connected'] != true;
            if (on &&
                !await confirm(context, 'Keep Claude on $name only?',
                    body: 'Throne restarts for a few seconds. The rest of the computer moves to the other connection'
                        '${other ? '. $name is disconnected now, so Claude stays paused until it connects' : ''}. '
                        'If this phone reaches the computer over an address that changes, give it a moment.',
                    yes: 'Lock to $name')) {
              return;
            }
            if (context.mounted) {
              run(context, m, 'link', body: {'kind': on ? kind : null}, label: on ? 'Locking to $name' : 'Unlocking the link', show: {'link': on ? kind : null});
            }
          };
    return Section(help: 'protection', title: 'Protection', children: [
      Toggle(
          Icons.lock_rounded,
          'Claude lock',
          m.s['lock'] == 'partial'
              ? 'Partly on: repair it from the checkup'
              : 'One Throne profile, no direct access, sessions pause when it drops',
          locked,
          m.busy != null
              ? null
              : (on) async {
                  if (!on &&
                      !await confirm(context, 'Turn the lock off?',
                          body: 'Claude can then use any route, also your real address.', yes: 'Turn off', danger: true)) {
                    return;
                  }
                  if (context.mounted) {
                    run(context, m, 'lock', body: {'on': on}, label: on ? 'Turning the lock on' : 'Turning the lock off', show: {'lock': on});
                  }
                }),
      Toggle(Icons.wifi_rounded, 'Wi-Fi only', m.link('wifi') == null ? 'No Wi-Fi card' : 'Claude over Wi-Fi, the rest over the cable',
          link == 'wifi', linkSwitch('wifi', 'Wi-Fi')),
      Toggle(Icons.settings_ethernet_rounded, 'LAN only', m.link('ethernet') == null ? 'No LAN card' : 'Claude over the cable, the rest over Wi-Fi',
          link == 'ethernet', linkSwitch('ethernet', 'LAN')),
      Toggle(
          Icons.shield_rounded,
          m.killLabel,
          'Rejects direct packets to Anthropic, even from apps that ignore the proxy',
          m.want('ks', m.s['killswitch'] == true),
          m.busy != null
              ? null
              : (on) async {
                  if (!on && !await confirm(context, 'Turn the kill-switch off?', yes: 'Turn off', danger: true)) return;
                  if (context.mounted) {
                    run(context, m, 'killswitch', body: {'on': on}, label: on ? 'Adding the kill-switch' : 'Removing the kill-switch', show: {'ks': on});
                  }
                }),
      ListTile(
        leading: const Icon(Icons.info_outline_rounded),
        dense: true,
        title: Text(m.windows
            ? 'When Windows asks for administrator rights, do it on the computer: the phone cannot answer that.'
            : 'When a step needs your sudo password, do it on the computer: the phone never asks for it.'),
      ),
    ]);
  }

  Widget _profile(BuildContext context) {
    final p = m.profile;
    return Section(help: 'profile', title: 'Throne', children: [
      ListTile(
        leading: const Icon(Icons.vpn_lock_rounded),
        title: Text(p?['name']?.toString() ?? 'No profile chosen'),
        subtitle: Text(p == null ? '—' : '${p['type']} · ${p['server']}'),
        trailing: FilledButton.tonal(onPressed: _do(() => pickProfile(context, m)), child: const Text('Change')),
      ),
      ListTile(
        leading: const Icon(Icons.sync_rounded),
        title: const Text('Sync from Throne'),
        subtitle: const Text('Adopt the profile picked in Throne itself'),
        trailing: TextButton(onPressed: _do(() => run(context, m, 'sync', label: 'Syncing from Throne')), child: const Text('Sync')),
      ),
      ListTile(
        leading: const Icon(Icons.restart_alt_rounded),
        title: const Text('Restart Throne'),
        subtitle: const Text('When the proxy hangs'),
        trailing: TextButton(
            onPressed: _do(() async {
              if (await confirm(context, 'Restart Throne?', body: 'Its connections drop for a few seconds.', yes: 'Restart') &&
                  context.mounted) {
                run(context, m, 'restart-throne', label: 'Restarting Throne');
              }
            }),
            child: const Text('Restart')),
      ),
    ]);
  }

  Widget _automatic(BuildContext context) {
    final o = m.settings;
    final report = m.want('daily_report', o['daily_report'] == true);
    final hour = m.want<Object?>('daily_report_hour', o['daily_report_hour']) as int? ?? 21;
    return Section(help: 'automatic', title: 'Automatic', children: [
      Toggle(Icons.power_settings_new_rounded, 'Connect automatically', 'Starts Throne when it is not running, while the lock is on',
          m.want('auto_connect', o['auto_connect'] == true), m.busy == null ? (v) => _option(context, 'auto_connect', v) : null),
      Toggle(Icons.event_note_rounded, 'Daily report', 'Uptime, drops and latency, on the computer and in Telegram', report,
          m.busy == null ? (v) => _option(context, 'daily_report', v) : null),
      if (report)
        Choice<int>(Icons.schedule_rounded, 'Send it at', hour, {for (var h = 0; h < 24; h++) h: '${'$h'.padLeft(2, '0')}:00'},
            m.busy == null ? (v) => _option(context, 'daily_report_hour', v) : null),
    ]);
  }

  void _option(BuildContext context, String key, Object value) =>
      run(context, m, 'option', body: {key: value}, label: 'Saving', show: {key: value});

  Widget _drop(BuildContext context) {
    final o = m.settings;
    final kill = m.want('on_drop', o['on_drop']) == 'kill';
    final backups = (m.want<Object?>('failover_profiles', o['failover_profiles']) as List?) ?? const [];
    final max = m.want<Object?>('freeze_max', o['freeze_max']) as int? ?? 600;
    final after = m.want<Object?>('failover_after', o['failover_after']) as int? ?? 60;
    Map<int, String> minutes(List<int> l, int now) =>
        {for (final s in ({...l, now}.toList()..sort())) s: s % 60 == 0 ? '${s ~/ 60} min' : '$s s'};
    if (backups.isNotEmpty && m.profiles == null) {
      WidgetsBinding.instance.addPostFrameCallback((_) => m.loadProfiles().ignore()); // for their names
    }
    return Section(help: 'drop', title: 'When the route drops', children: [
      Choice<String>(Icons.pause_circle_outline_rounded, 'Action', kill ? 'kill' : 'freeze',
          const {'freeze': 'Freeze, then continue', 'kill': 'Kill, then reopen'}, m.busy == null ? (v) => _option(context, 'on_drop', v) : null),
      if (!kill)
        Choice<int>(Icons.timer_outlined, 'Kill after frozen for', max, minutes(const [300, 600, 1200, 1800, 3600, 7200], max),
            m.busy == null ? (v) => _option(context, 'freeze_max', v) : null),
      Toggle(Icons.replay_rounded, 'Auto-resume', 'Reopen sessions that were killed in the middle of a task',
          m.want('auto_resume', o['auto_resume'] == true), m.busy == null ? (v) => _option(context, 'auto_resume', v) : null),
      if (m.routes) ...[
        Toggle(Icons.auto_awesome_rounded, 'Smart route', 'Measures the profiles all the time, and goes to the healthiest', m.want('smart_route', o['smart_route'] == true),
            m.busy == null ? (v) => _option(context, 'smart_route', v) : null),
        ListTile(
            contentPadding: const EdgeInsets.only(left: 56, right: 16),
            title: const Text('How the profiles do'),
            trailing: const Icon(Icons.chevron_right_rounded),
            onTap: () => RouteScreen.open(context, m)),
      ],
      ListTile(
        leading: const Icon(Icons.alt_route_rounded),
        title: const Text('Backup profiles'),
        subtitle: Text(m.want('smart_route', o['smart_route'] == true)
            ? backups.isEmpty ? 'None: the smart route chooses among all' : 'The smart route chooses among these'
            : backups.isEmpty ? 'None: tried in order when the pinned one stays down' : 'Tried in this order'),
        trailing: IconButton(
          tooltip: 'Add a backup profile',
          icon: const Icon(Icons.add_rounded),
          onPressed: _do(() async {
            final p = await chooseProfile(context, m, 'Add a backup profile', without: backups.toSet());
            if (p != null && context.mounted) _option(context, 'failover_profiles', [...backups, p['id']]);
          }),
        ),
      ),
      if (o['auto_connect'] != null)
        ListTile(
          contentPadding: const EdgeInsets.only(left: 56, right: 16),
          title: const Text('Pick the fastest'),
          subtitle: const Text('From the last test in Throne, same country first'),
          trailing: TextButton(
              onPressed: _do(() => run(context, m, 'backups-auto', label: 'Choosing backup profiles')), child: const Text('Suggest')),
        ),
      for (final (i, id) in backups.indexed)
        ListTile(
          contentPadding: const EdgeInsets.only(left: 56, right: 16),
          title: Text('${i + 1}. ${m.profileName(id)}'),
          trailing: IconButton(
            tooltip: 'Remove',
            icon: const Icon(Icons.close_rounded),
            onPressed: _do(() => _option(context, 'failover_profiles', [...backups]..removeAt(i))),
          ),
        ),
      if (backups.isNotEmpty || o['smart_route'] == true)
        Choice<int>(Icons.hourglass_bottom_rounded, 'Switch after down for', after, minutes(const [30, 60, 120, 300], after),
            m.busy == null ? (v) => _option(context, 'failover_after', v) : null),
    ]);
  }

  String _modOff(Map x) => (x['others'] as List?)?.isNotEmpty == true ? 'Off · ${(x['others'] as List).join(', ')} is on instead' : 'Off';

  Widget _tokens(BuildContext context) {
    final t = m.tokens;
    final on = m.want('tok', t['enabled'] == true);
    final mode = m.want<Object?>('tmode', t['mode']) as String? ?? 'auto';
    final five = t['five_hour'] as num?, week = t['seven_day'] as num?;
    return Section(
      help: 'tokens',
      title: 'Token saver',
      subtitle: 'For Claude Code: loads rare tools on demand, compacts long conversations between tasks',
      children: [
        Toggle(Icons.savings_outlined, 'Token saver', on ? 'On · new sessions load it' : _modOff(t), on,
            m.busy == null ? (v) => run(context, m, 'tokens', body: {'on': v}, label: v ? 'Turning the token saver on' : 'Turning the token saver off', show: {'tok': v}) : null),
        if (on) ...[
          Choice<String>(
              Icons.speed_rounded,
              'Mode',
              mode,
              const {'auto': 'Auto', 'quality': 'Quality', 'balanced': 'Balanced', 'saver': 'Saver', 'off': 'Off'},
              m.busy == null ? (v) => run(context, m, 'tokens', body: {'mode': v}, label: 'Saving', show: {'tmode': v}) : null,
              help: _saverHelp),
          ListTile(
            leading: const Icon(Icons.insights_rounded),
            title: Text((t['requests'] as int? ?? 0) == 0 ? 'No numbers yet' : 'Saving about ${t['saved']}%'),
            subtitle: Text((t['requests'] as int? ?? 0) == 0
                ? 'They show after the first answer in a new session'
                : [
                    'mean context ${tok(t['mean'] as num?)}${(t['baseline'] as int? ?? 0) > 0 ? ' (before ${tok(t['baseline'] as num?)})' : ''}',
                    '${t['compactions']} compactions',
                    if (t['fresh'] == true && five != null) '5-hour ${five.round()}%',
                    if (t['fresh'] == true && week != null) 'weekly ${week.round()}%',
                  ].join(' · ')),
          ),
        ],
      ],
    );
  }

  Widget _learn(BuildContext context) {
    final l = m.learn;
    final on = m.want('learn', l['enabled'] == true);
    final mode = m.want<Object?>('lmode', l['mode']) as String? ?? 'on';
    final rules = ((l['rules'] as List?) ?? const []).cast<Map>();
    final trend = l['trend'] as Map?;
    return Section(
      help: 'learn',
      title: 'Learning',
      subtitle: 'For Claude Code: remembers your corrections and opens each conversation with them',
      children: [
        Toggle(
            Icons.school_outlined,
            'Learning',
            on ? 'On · new sessions load it' : _modOff(l),
            on,
            m.busy != null
                ? null
                : (v) async {
                    if (v &&
                        !await confirm(context, 'Turn learning on?',
                            body: 'After a session, your messages and the end of Claude\'s answers are read by the Haiku model '
                                'on your own account. That uses some tokens.',
                            yes: 'Turn on')) {
                      return;
                    }
                    if (context.mounted) {
                      run(context, m, 'learn', body: {'on': v}, label: v ? 'Turning learning on' : 'Turning learning off', show: {'learn': v});
                    }
                  }),
        if (on) ...[
          Choice<String>(Icons.speed_rounded, 'Mode', mode, const {'on': 'On', 'frozen': 'Frozen', 'off': 'Off'},
              m.busy == null ? (v) => run(context, m, 'learn', body: {'mode': v}, label: 'Saving', show: {'lmode': v}) : null,
              help: _learnHelp),
          ListTile(
            leading: const Icon(Icons.insights_rounded),
            title: Text('${l['in_use'] ?? 0} rule${l['in_use'] == 1 ? '' : 's'} in use${(l['waiting'] as int? ?? 0) > 0 ? ', ${l['waiting']} waiting' : ''}'),
            subtitle: Text(trend != null
                ? 'Corrections per 10 messages: ${trend['first']} → ${trend['lately']}'
                : 'From ${l['sessions'] ?? 0} sessions'),
          ),
          for (final r in rules)
            ListTile(
              contentPadding: const EdgeInsets.only(left: 56, right: 8),
              title: Text(r['text'].toString()),
              subtitle: Text('${r['scope'] ?? 'general'} · ${r['pinned'] == true ? 'set by you' : r['inUse'] == true ? 'in use' : 'waiting for a second sighting'}'),
              trailing: IconButton(
                tooltip: 'Forget this rule',
                icon: const Icon(Icons.close_rounded),
                // an older computer numbers its rules; never risk dropping another one
                onPressed: !m.complete || r['id'] == null ? null : _do(() => run(context, m, 'learn', body: {'forget': '${r['id']}'}, label: 'Forgetting')),
              ),
            ),
          if (rules.isNotEmpty)
            ListTile(
              leading: Icon(Icons.delete_outline_rounded, color: Theme.of(context).colorScheme.error),
              title: const Text('Forget everything'),
              onTap: _do(() async {
                if (await confirm(context, 'Forget everything it learned?',
                        body: 'Every rule goes, also the ones you set. This cannot be undone.', yes: 'Forget', danger: true) &&
                    context.mounted) {
                  run(context, m, 'learn', body: {'reset': true}, label: 'Forgetting');
                }
              }),
            ),
        ],
      ],
    );
  }

  Widget _telegram(BuildContext context) {
    final t = m.telegram;
    final set = t['has_token'] == true;
    final error = '${t['error'] ?? ''}';
    ValueChanged<bool>? flip(String key) => !set || m.busy != null
        ? null
        : (v) => run(context, m, 'telegram', body: {key: v}, label: 'Saving', show: {'tg-$key': v});
    return Section(help: 'telegram', title: 'Telegram', subtitle: 'Your own bot: alerts, and /cl commands from anywhere', children: [
      ListTile(
        leading: const Icon(Icons.send_rounded),
        title: Text(set ? ('${t['bot'] ?? ''}'.isEmpty ? 'Bot is set up' : '@${t['bot']}') : 'Not set up'),
        subtitle: Text(error.isNotEmpty ? error : set ? '${(t['chats'] as List? ?? const []).length} chat(s)' : 'Takes a minute, step by step'),
        trailing: FilledButton.tonal(
          onPressed: _do(() => Navigator.push(context, MaterialPageRoute(builder: (_) => TelegramSetup(m)))),
          child: Text(set ? 'Edit' : 'Set up'),
        ),
      ),
      if (set) ...[
        Toggle(Icons.notifications_active_outlined, 'Alerts', 'Drops, freezes, resumes, exit country', m.want('tg-alerts', t['alerts'] == true), flip('alerts')),
        Toggle(Icons.terminal_rounded, 'Answer /cl commands', 'Leave off if another program reads this bot', m.want('tg-listen', t['listen'] == true), flip('listen')),
        ListTile(
          leading: const Icon(Icons.mark_chat_read_outlined),
          title: const Text('Send a test message'),
          onTap: _do(() => run(context, m, 'telegram-test', label: 'Sending')),
        ),
        ListTile(
          leading: Icon(Icons.delete_outline_rounded, color: Theme.of(context).colorScheme.error),
          title: const Text('Remove the bot'),
          onTap: _do(() async {
            if (await confirm(context, 'Remove the bot?', body: 'Its token is deleted from the computer.', yes: 'Remove', danger: true) && context.mounted) {
              run(context, m, 'telegram-forget', label: 'Removing the bot');
            }
          }),
        ),
      ],
    ]);
  }

  Widget _phones(BuildContext context) => Section(help: 'paired', title: 'Paired phones', children: [
        for (final d in m.devices)
          ListTile(
            leading: const Icon(Icons.smartphone_rounded),
            title: Text('${d['name']}'),
            subtitle: Text((d['last_seen'] as num? ?? 0) == 0 ? 'Not connected yet' : 'Last seen ${ago(d['last_seen'] as num?)}'),
            trailing: d['id'] == m.s['device']
                ? const Pill('this phone')
                : IconButton(
                    tooltip: 'Remove this phone',
                    icon: const Icon(Icons.delete_outline_rounded),
                    onPressed: _do(() async {
                      if (await confirm(context, 'Remove ${d['name']}?', body: 'It can no longer reach this computer.', yes: 'Remove', danger: true) &&
                          context.mounted) {
                        run(context, m, 'unpair', body: {'id': d['id']}, label: 'Removing');
                      }
                    }),
                  ),
          ),
        const ListTile(
          leading: Icon(Icons.qr_code_rounded),
          title: Text('Pair another phone'),
          subtitle: Text('On the computer: Phone → Pair a phone, then scan its code'),
        ),
      ]);
}

/// The bot in three steps, each with its own check.
class TelegramSetup extends StatefulWidget {
  const TelegramSetup(this.m, {super.key});
  final ComputerModel m;
  @override
  State<TelegramSetup> createState() => _TelegramSetupState();
}

class _TelegramSetupState extends State<TelegramSetup> {
  final token = TextEditingController();
  late final chats = TextEditingController(text: ((widget.m.telegram['chats'] as List?) ?? const []).join(', '));
  bool working = false;

  bool get _hasToken => widget.m.telegram['has_token'] == true;

  @override
  void dispose() {
    token.dispose();
    chats.dispose();
    super.dispose();
  }

  Future<void> _detect() async {
    setState(() => working = true);
    final r = await run(context, widget.m, 'telegram-detect',
        body: {if (token.text.trim().isNotEmpty) 'token': token.text.trim()}, label: 'Looking for your chat');
    if (!mounted) return;
    final found = ((r?['chats'] as List?) ?? const []).cast<Map>();
    setState(() {
      working = false;
      if (found.isNotEmpty) {
        final ids = {...chats.text.split(',').map((x) => x.trim()).where((x) => x.isNotEmpty), ...found.map((c) => '${c['id']}')};
        chats.text = ids.join(', ');
      }
    });
    if (found.isNotEmpty) say(context, 'Found: ${found.map((c) => c['name']).join(', ')}. Remove any that is not yours.');
  }

  Future<void> _save() async {
    setState(() => working = true);
    final r = await run(context, widget.m, 'telegram', label: 'Saving the bot', body: {
      if (token.text.trim().isNotEmpty) 'token': token.text.trim(),
      'chats': [for (final c in chats.text.split(',')) if (c.trim().isNotEmpty) c.trim()],
      if (!_hasToken) 'alerts': true,
    });
    if (!mounted) return;
    setState(() => working = false);
    if (r != null) Navigator.pop(context);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Telegram bot')),
        body: ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
          if (working) const LinearProgressIndicator(),
          Section(help: 'telegram', title: '1. Make a bot', children: [
            const ListTile(title: Text('In Telegram, open @BotFather, send /newbot and copy the token it gives you.')),
            Padding(
              padding: const EdgeInsets.all(16),
              child: TextField(
                controller: token,
                obscureText: true,
                autocorrect: false,
                enableSuggestions: false,
                decoration: InputDecoration(
                    labelText: 'Bot token', hintText: _hasToken ? 'Leave empty to keep the current one' : null, border: const OutlineInputBorder()),
              ),
            ),
          ]),
          Section(title: '2. Say who it talks to', children: [
            ListTile(
              title: const Text('Send /start to your bot, then find your chat.'),
              trailing: FilledButton.tonal(onPressed: working ? null : _detect, child: const Text('Find')),
            ),
            Padding(
              padding: const EdgeInsets.all(16),
              child: TextField(
                controller: chats,
                autocorrect: false,
                decoration: const InputDecoration(
                    labelText: 'Chat IDs',
                    helperMaxLines: 2,
                    helperText: 'Separate with commas. These chats can control the lock.',
                    border: OutlineInputBorder()),
              ),
            ),
          ]),
          const SizedBox(height: 20),
          FilledButton.icon(
              onPressed: working ? null : _save, icon: const Icon(Icons.check_rounded), label: const Text('3. Check and save')),
        ]),
      );
}
