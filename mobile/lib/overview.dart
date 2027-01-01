// The first screen: is Claude locked and live, what needs you, every check with its repair, stability, activity.
import 'package:flutter/material.dart';

import 'asks.dart';
import 'help.dart';
import 'model.dart';
import 'route.dart';
import 'session.dart';
import 'widgets.dart';

class Overview extends StatelessWidget {
  const Overview(this.m, {super.key, required this.onSessions});
  final ComputerModel m;
  final VoidCallback onSessions;

  @override
  Widget build(BuildContext context) => ListView(
        padding: const EdgeInsets.fromLTRB(14, 8, 14, 32),
        children: [
          _hero(context),
          const SizedBox(height: 14),
          _quick(context),
          ...asks(context, m, onOpen: (a) => SessionScreen.open(context, m, '${a['session']}', label: '${a['label']}')),
          ...prompts(context, m),
          BetterRoute(m),
          _checks(context),
          _network(),
          if (m.hist != null) ..._stability(context, m.hist!),
          if (m.usage != null) _usage(context, m.usage!),
          _activity(context),
        ],
      );

  Widget _hero(BuildContext context) {
    final h = m.health, p = m.proxy, n = m.sessions.length;
    final detail = h['detail'].toString();
    final label = m.connectLabel;
    return StatusHero(
      help: 'status',
      action: label.isEmpty
          ? null
          : HeroButton(label, label == 'Repair' ? Icons.build_rounded : Icons.power_settings_new_rounded,
              m.busy == null ? () => connect(context, m) : null),
      level: m.busy != null ? 'busy' : h['level'].toString(),
      title: m.busy ?? h['title'].toString(),
      detail: detail.isNotEmpty ? detail : m.profile != null ? 'Claude goes through ${m.profile!['name']}' : '',
      chips: [
        if (p != null) p['ok'] == true ? '${(p['ms'] as num?)?.round() ?? '—'} ms' : 'proxy down',
        if ((m.s['link_name'] ?? '') != '') '${m.s['link_name']} only',
        if ((m.exit?['country'] ?? '') != '') 'exit ${m.exit!['country']}',
        '$n session${n == 1 ? '' : 's'}',
      ],
    );
  }

  Widget _quick(BuildContext context) {
    final idle = m.busy == null;
    return Wrap(spacing: 8, runSpacing: 8, children: [
      if (m.anyFrozen)
        FilledButton.icon(
          onPressed: idle ? () => run(context, m, 'thaw', body: {'all': true}, label: 'Unfreezing') : null,
          icon: const Icon(Icons.play_arrow_rounded),
          label: const Text('Unfreeze all'),
        )
      else if (m.sessions.isNotEmpty)
        FilledButton.tonalIcon(
          onPressed: idle ? () => freezeAll(context, m) : null,
          icon: const Icon(Icons.pause_rounded),
          label: const Text('Freeze all'),
        ),
      if (m.stopped.isNotEmpty)
        FilledButton.tonalIcon(
          onPressed: onSessions,
          icon: const Icon(Icons.replay_rounded),
          label: Text('${m.stopped.length} interrupted'),
        ),
      FilledButton.tonalIcon(
        onPressed: idle ? () => pickProfile(context, m) : null,
        icon: const Icon(Icons.swap_horiz_rounded),
        label: const Text('Switch profile'),
      ),
    ]);
  }

  Widget _checks(BuildContext context) {
    final cs = m.checks;
    final good = cs.where((c) => c.level == 'ok').length;
    return Section(
      help: 'checkup',
      title: 'Checkup',
      subtitle: '$good of ${cs.length} good',
      trailing: FilledButton.tonalIcon(
        onPressed: m.busy == null ? () => run(context, m, 'exit', label: 'Checking everything') : null,
        icon: const Icon(Icons.fact_check_rounded),
        label: const Text('Check now'),
      ),
      children: [
        for (final c in cs)
          CheckRow(c,
              onFix: m.busy != null || c.fix == null
                  ? null
                  : () async {
                      if (c.fix!.action == 'restart-throne' &&
                          !await confirm(context, 'Restart Throne?', body: 'Its connections drop for a few seconds.')) {
                        return;
                      }
                      if (context.mounted) run(context, m, c.fix!.action, body: c.fix!.body, label: '${c.title}: ${c.fix!.label}');
                    }),
      ],
    );
  }

  Widget _network() => m.links.isEmpty
      ? const SizedBox()
      : Section(help: 'network', title: 'Network', children: [
          for (final l in m.links)
            StatusRow(
              l['kind'] == 'wifi' ? Icons.wifi_rounded : Icons.settings_ethernet_rounded,
              l['kind'] == 'wifi' ? 'Wi-Fi' : 'LAN',
              l['connected'] == true
                  ? [
                      if ((l['name'] ?? '') != '') l['name'],
                      if (l['signal'] != null) '${l['signal']}%',
                      if ((l['ip'] ?? '') != '') l['ip'],
                      if (l['iface'] == m.s['default_iface']) 'default route',
                      if ((m.s['link_lock'] as Map?)?['iface'] == l['iface']) 'carries Claude',
                    ].join(' · ')
                  : 'Disconnected',
              l['connected'] == true ? 'ok' : 'off',
            ),
        ]);

  static String _percent(num up) => up >= 1 ? '100%' : '${(up * 100).toStringAsFixed(2)}%';
  static String _upLevel(num up) => up >= .99 ? 'ok' : up >= .9 ? 'warn' : 'bad';

  List<Widget> _stability(BuildContext context, Map<String, dynamic> h) {
    final up = h['uptime'] as num?, p95 = h['p95_ms'] as num?;
    final drops = h['drops'] as int? ?? 0;
    final t = Theme.of(context);
    return [
      Padding(
        padding: const EdgeInsets.fromLTRB(4, 22, 4, 8),
        child: Row(children: [
          Expanded(child: Text('Stability · last 24 h', style: t.textTheme.titleMedium!.copyWith(fontWeight: FontWeight.w700))),
          const HelpButton('stability'),
        ]),
      ),
      Row(children: [
        StatTile(up == null ? '—' : _percent(up), 'Uptime', level: up == null ? null : _upLevel(up)),
        const SizedBox(width: 8),
        StatTile(h['median_ms'] == null ? '—' : '${(h['median_ms'] as num).round()} ms', 'Median'),
        const SizedBox(width: 8),
        StatTile(p95 == null ? '—' : '${p95.round()} ms', 'p95',
            level: p95 == null ? null : p95 < 1000 ? 'ok' : p95 < 2500 ? 'warn' : 'bad'),
        const SizedBox(width: 8),
        StatTile('$drops', 'Drops', level: drops == 0 ? 'ok' : drops < 3 ? 'warn' : 'bad'),
      ]),
      const SizedBox(height: 8),
      Card(
        margin: EdgeInsets.zero,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 14, 14, 10),
          child: Column(children: [
            UptimeBars(h['hourly'] as List),
            const SizedBox(height: 6),
            Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
              for (final x in ['24 h ago', '12 h', 'now']) Text(x, style: TextStyle(fontSize: 11, color: t.hintColor)),
            ]),
          ]),
        ),
      ),
      if ((h['profiles'] as List).isNotEmpty)
        Section(help: 'profiles', title: 'Profiles', subtitle: 'How each one did in the last 24 hours', children: [
          for (final p in (h['profiles'] as List).take(6))
            ListTile(
              leading: const Icon(Icons.vpn_lock_rounded),
              title: Text(p['name'].toString()),
              subtitle: Text('${p['checks']} checks${p['ms'] == null ? '' : ' · ${(p['ms'] as num).round()} ms'}'),
              trailing: Pill(_percent(p['up'] as num), color: levelColor(_upLevel(p['up'] as num))),
            ),
        ]),
    ];
  }

  Widget _usage(BuildContext context, Map<String, dynamic> u) {
    final t = Theme.of(context);
    final days = (u['days'] as List).cast<String>(), daily = (u['daily'] as List).cast<num>();
    final projects = (u['projects'] as List).cast<Map>();
    return Section(
      help: 'usage',
      title: 'Token use · last ${days.length} days',
      subtitle: '${tok(u['used'] as num)} new, ${tok(u['cached'] as num)} read from the cache',
      children: [
        Padding(padding: const EdgeInsets.fromLTRB(14, 14, 14, 10), child: DayBars(days, daily)),
        for (final p in projects.take(6))
          ListTile(
            leading: const Icon(Icons.folder_outlined),
            title: Text(p['name'].toString()),
            subtitle: Text('${tok(p['cached'] as num)} more read from the cache'),
            trailing: Text(tok(p['used'] as num),
                style: t.textTheme.titleSmall!.copyWith(fontFeatures: const [FontFeature.tabularFigures()])),
          ),
      ],
    );
  }

  Widget _activity(BuildContext context) => Section(
        help: 'activity',
        title: 'Activity',
        trailing: m.events.length > 8
            ? TextButton(
                onPressed: () => Navigator.push(
                    context,
                    MaterialPageRoute(
                        builder: (_) => Scaffold(
                              appBar: AppBar(title: const Text('Activity')),
                              body: ListView(children: [for (final e in m.events) _event(context, e)]),
                            ))),
                child: const Text('See all'))
            : null,
        children: m.events.isEmpty
            ? [const ListTile(title: Text('Nothing yet'))]
            : [for (final e in m.events.take(8)) _event(context, e)],
      );

  static const _icons = {
    'down': Icons.error_outline_rounded,
    'kill': Icons.stop_circle_outlined,
    'up': Icons.check_circle_outline_rounded,
    'freeze': Icons.pause_circle_outline_rounded,
    'resume': Icons.play_circle_outline_rounded,
    'lock': Icons.lock_outline_rounded,
    'unlock': Icons.lock_open_rounded,
    'phone': Icons.smartphone_rounded,
    'exit': Icons.place_outlined,
    'failover': Icons.swap_horiz_rounded,
    'link': Icons.settings_ethernet_rounded,
    'telegram': Icons.send_rounded,
    'prompt': Icons.help_outline_rounded,
    'answered': Icons.question_answer_outlined,
    'done': Icons.task_alt_rounded,
    'failed': Icons.error_outline_rounded,
    'tokens': Icons.savings_outlined,
    'learn': Icons.school_outlined,
    'report': Icons.event_note_rounded,
  };

  Widget _event(BuildContext context, Map e) => ListTile(
        dense: true,
        leading: Icon(_icons[e['kind']] ?? Icons.info_outline_rounded),
        title: Text(e['msg'].toString()),
        trailing: Text(ago(e['t'] as num?), style: TextStyle(color: Theme.of(context).hintColor)),
      );
}

/// The big button: the computer starts Throne, adds what is missing and checks the route.
Future<void> connect(BuildContext context, ComputerModel m) async {
  if (m.profile == null) {
    final p = await chooseProfile(context, m, 'Claude goes through');
    if (p == null || !context.mounted) return;
    if (await run(context, m, 'profile', body: {'id': p['id']}, label: 'Choosing the profile', quiet: true) == null) return;
  }
  if (context.mounted) await run(context, m, 'lock', body: {'on': true}, label: 'Connecting', show: {'lock': true});
}

Future<void> freezeAll(BuildContext context, ComputerModel m) async {
  if (await confirm(context, 'Freeze every Claude session?', body: 'They pause where they are and carry on when you unfreeze them.', yes: 'Freeze') &&
      context.mounted) {
    run(context, m, 'freeze', body: {'all': true}, label: 'Freezing');
  }
}

/// The searchable list of Throne's profiles. Returns the one picked.
Future<Map?> chooseProfile(BuildContext context, ComputerModel m, String title, {Set<Object?> without = const {}}) async {
  final List<Map> all;
  try {
    all = await m.loadProfiles();
  } catch (e) {
    if (context.mounted) say(context, '✗ $e');
    return null;
  }
  if (!context.mounted) return null;
  var q = '';
  return showModalBottomSheet<Map>(
    context: context,
    showDragHandle: true,
    isScrollControlled: true,
    builder: (c) => DraggableScrollableSheet(
      expand: false,
      initialChildSize: .8,
      maxChildSize: .95,
      builder: (c, sc) => StatefulBuilder(builder: (c, set) {
        final l = [
          for (final p in all)
            if (!without.contains(p['id']) && '${p['name']} ${p['group']} ${p['proto']} ${p['server']}'.toLowerCase().contains(q)) p
        ];
        return ListView(controller: sc, padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(c).bottom), children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(20, 0, 20, 12),
            child: Text(title, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
            child: TextField(
              decoration: const InputDecoration(
                  prefixIcon: Icon(Icons.search_rounded), hintText: 'Search profiles', border: OutlineInputBorder()),
              onChanged: (v) => set(() => q = v.trim().toLowerCase()),
            ),
          ),
          for (final p in l)
            ListTile(
              title: Text(p['name'].toString()),
              subtitle: Text([p['group'], p['proto'], p['server'], p['tested']].where((x) => '${x ?? ''}' != '').join(' · ')),
              trailing: p['current'] == true ? const Pill('in use') : null,
              onTap: p['current'] == true ? null : () => Navigator.pop(c, p),
            ),
          if (l.isEmpty) const ListTile(title: Text('Nothing matches')),
        ]);
      }),
    ),
  );
}

Future<void> pickProfile(BuildContext context, ComputerModel m) async {
  final p = await chooseProfile(context, m, 'Switch Claude to');
  if (p == null || !context.mounted) return;
  await switchTo(context, m, p);
}

Future<void> switchTo(BuildContext context, ComputerModel m, Map p) async {
  final on = m.s['rule'] == true;
  if (await confirm(context, 'Switch Claude to ${p['name']}?',
          body: on ? 'Throne restarts for a few seconds; the watchdog holds fire meanwhile.' : 'The lock is off, so this only takes effect when you turn it on.',
          yes: 'Switch') &&
      context.mounted) {
    await run(context, m, 'profile', body: {'id': p['id']}, label: 'Switching profile');
  }
}

/// Approval questions of resumed sessions: on the overview and on the sessions screen.
List<Widget> prompts(BuildContext context, ComputerModel m) {
  if (m.prompts.isEmpty) return const [];
  void answer(Map p, bool yes) =>
      run(context, m, 'approve', body: {'id': p['id'], 'yes': yes}, label: yes ? 'Approving' : 'Denying');
  return [
    Section(
      help: 'approvals',
      title: 'Waiting for your approval',
      subtitle: 'A resumed session asks before a risky step',
      children: [
        for (final p in m.prompts)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 8),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Text(p['label'].toString(), style: const TextStyle(fontWeight: FontWeight.w700)),
              const SizedBox(height: 6),
              Text(p['question'].toString(), style: const TextStyle(fontFamily: 'monospace', fontSize: 12.5)),
              const SizedBox(height: 8),
              Row(mainAxisAlignment: MainAxisAlignment.end, children: [
                OutlinedButton(onPressed: m.busy == null ? () => answer(p, false) : null, child: const Text('Deny')),
                const SizedBox(width: 8),
                FilledButton(onPressed: m.busy == null ? () => answer(p, true) : null, child: const Text('Approve')),
              ]),
            ]),
          ),
      ],
    ),
  ];
}
