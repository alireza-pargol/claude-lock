// One computer: status, sessions, live checks, stability and activity. Refreshes itself while open.
import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'widgets.dart';

class Dashboard extends StatefulWidget {
  const Dashboard({super.key, required this.computer, required this.onChanged, required this.onUnpaired});
  final Computer computer;
  final VoidCallback onChanged; // lastHost changed: save it
  final VoidCallback onUnpaired;
  @override
  State<Dashboard> createState() => _DashboardState();
}

class _DashboardState extends State<Dashboard> with WidgetsBindingObserver {
  late Api api = Api(widget.computer);
  Map<String, dynamic>? st;
  Map<String, dynamic>? hist;
  List<dynamic> evs = [];
  String? error;
  int failures = 0; // in a row: one missed poll on a shaky network is not worth an alarm
  bool busy = false;
  Timer? timer;
  DateTime lastHist = DateTime(2000);
  String? lastHost;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _refresh();
    timer = Timer.periodic(const Duration(seconds: 4), (_) => _refresh());
  }

  @override
  void didUpdateWidget(Dashboard old) {
    super.didUpdateWidget(old);
    if (old.computer.deviceId != widget.computer.deviceId) {
      api = Api(widget.computer);
      st = null;
      hist = null;
      _refresh();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    // poll only while the app is on screen
    timer?.cancel();
    if (s == AppLifecycleState.resumed) {
      _refresh();
      timer = Timer.periodic(const Duration(seconds: 4), (_) => _refresh());
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    timer?.cancel();
    api.close();
    super.dispose();
  }

  Future<void> _refresh({bool all = false}) async {
    try {
      final s = await api.get('/v1/status');
      List<dynamic>? e;
      Map<String, dynamic>? h;
      if (all || DateTime.now().difference(lastHist).inSeconds > 60) {
        lastHist = DateTime.now();
        h = (await api.get('/v1/history')) as Map<String, dynamic>;
        e = (await api.get('/v1/events?n=30')) as List<dynamic>;
      }
      if (!mounted) return;
      final learned = api.learnAddresses((s as Map<String, dynamic>)['addresses'] as List?);
      setState(() {
        st = s;
        if (h != null) hist = h;
        if (e != null) evs = e;
        error = null;
        failures = 0;
      });
      if (learned || widget.computer.lastHost != lastHost) {
        lastHost = widget.computer.lastHost;
        widget.onChanged();
      }
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() {
        failures++;
        // keep showing the last good data; say so only when it keeps failing
        if (e.unpaired || failures >= 3 || st == null && failures >= 2) error = e.message;
      });
      if (e.unpaired) widget.onUnpaired();
    }
  }

  Future<void> _act(String name, [Map<String, dynamic> body = const {}, String? confirm]) async {
    if (confirm != null) {
      final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          title: Text(confirm),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Yes')),
          ],
        ),
      );
      if (ok != true) return;
    }
    setState(() => busy = true);
    String msg;
    try {
      msg = '✓ ${await api.action(name, body)}';
    } on ApiError catch (e) {
      msg = '✗ ${e.message}';
    }
    if (!mounted) return;
    setState(() => busy = false);
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
    _refresh(all: true);
  }

  @override
  Widget build(BuildContext context) {
    final s = st;
    if (s == null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(32),
          child: error == null
              ? const CircularProgressIndicator()
              : Column(mainAxisSize: MainAxisSize.min, children: [
                  const Icon(Icons.wifi_off_rounded, size: 48),
                  const SizedBox(height: 12),
                  Text(error!, textAlign: TextAlign.center),
                  const SizedBox(height: 12),
                  FilledButton.tonal(onPressed: _refresh, child: const Text('Try again')),
                ]),
        ),
      );
    }
    return RefreshIndicator(
      onRefresh: () => _refresh(all: true),
      child: ListView(
        padding: const EdgeInsets.fromLTRB(14, 8, 14, 32),
        children: [
          if (error != null)
            Card(
              color: Theme.of(context).colorScheme.errorContainer,
              child: ListTile(leading: const Icon(Icons.cloud_off_rounded), title: Text(error!)),
            ),
          if (busy) const LinearProgressIndicator(),
          if (error == null && failures > 0)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Row(children: [
                const SizedBox(width: 12, height: 12, child: CircularProgressIndicator(strokeWidth: 2)),
                const SizedBox(width: 8),
                Text('Reconnecting…', style: TextStyle(color: Theme.of(context).hintColor)),
              ]),
            ),
          _hero(s),
          _actions(s),
          ..._prompts(s),
          ..._sessions(s),
          _live(s),
          if (hist != null) ..._stability(hist!),
          _activity(),
        ],
      ),
    );
  }

  Widget _hero(Map<String, dynamic> s) {
    final h = s['health'] as Map;
    final prof = s['profile'] as Map?;
    final proxy = s['proxy'] as Map?;
    final chips = <String>[
      if (proxy != null) proxy['ok'] == true ? '${(proxy['ms'] as num).round()} ms' : 'proxy down',
      if ((s['link_name'] ?? '') != '') '${s['link_name']} only',
      if ((s['exit'] as Map?)?['country'] != null) 'exit ${(s['exit'] as Map)['country']}',
      '${(s['sessions'] as List).length} session${(s['sessions'] as List).length == 1 ? '' : 's'}',
    ];
    final detail = (h['detail'] as String).isNotEmpty
        ? h['detail'] as String
        : prof != null
            ? 'Claude goes through ${prof['name']}'
            : '';
    return StatusHero(level: h['level'], title: h['title'], detail: detail, chips: chips);
  }

  Widget _actions(Map<String, dynamic> s) {
    final sessions = (s['sessions'] as List).cast<Map>();
    final frozen = sessions.any((x) => x['frozen'] == true);
    final interrupted = (s['interrupted'] as List).length + (s['orphans'] as List).length;
    return Padding(
      padding: const EdgeInsets.only(top: 14),
      child: Wrap(spacing: 8, runSpacing: 8, children: [
        if (frozen)
          FilledButton.icon(
              onPressed: busy ? null : () => _act('thaw', {'all': true}),
              icon: const Icon(Icons.play_arrow_rounded),
              label: const Text('Unfreeze all'))
        else
          FilledButton.tonalIcon(
              onPressed: busy || sessions.isEmpty
                  ? null
                  : () => _act('freeze', {'all': true}, 'Freeze every Claude session?'),
              icon: const Icon(Icons.pause_rounded),
              label: const Text('Freeze all')),
        if (interrupted > 0)
          FilledButton.icon(
              onPressed: busy ? null : () => _act('resume', {'all': true}, 'Resume all $interrupted sessions?'),
              icon: const Icon(Icons.replay_rounded),
              label: Text('Resume all ($interrupted)')),
        FilledButton.tonalIcon(
            onPressed: busy ? null : () => _act('exit'),
            icon: const Icon(Icons.public_rounded),
            label: const Text('Check exit')),
        FilledButton.tonalIcon(
            onPressed: busy ? null : _pickProfile,
            icon: const Icon(Icons.swap_horiz_rounded),
            label: const Text('Profile')),
      ]),
    );
  }

  Future<void> _pickProfile() async {
    List<dynamic> profs;
    try {
      profs = (await api.get('/v1/profiles')) as List;
    } on ApiError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('✗ ${e.message}')));
      return;
    }
    if (!mounted) return;
    final id = await showModalBottomSheet<int>(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      builder: (c) => DraggableScrollableSheet(
        expand: false,
        initialChildSize: .7,
        builder: (c, sc) => ListView(controller: sc, children: [
          const Padding(
            padding: EdgeInsets.fromLTRB(20, 0, 20, 8),
            child: Text('Switch Claude to', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
          ),
          for (final p in profs)
            ListTile(
              title: Text(p['name']),
              subtitle: Text('${p['group']} · ${p['proto']} · ${p['server']}'),
              trailing: p['current'] == true ? const Pill('in use') : null,
              onTap: p['current'] == true ? null : () => Navigator.pop(c, p['id'] as int),
            ),
        ]),
      ),
    );
    if (id != null) _act('profile', {'id': id}, 'Switch profile? Throne restarts for a few seconds.');
  }

  List<Widget> _sessions(Map<String, dynamic> s) {
    final sessions = (s['sessions'] as List).cast<Map>();
    final rest = [
      ...(s['interrupted'] as List).cast<Map>(),
      ...(s['orphans'] as List).cast<Map>().map((o) => {...o, 'why': 'died while working', 'killed': o['updated']}),
    ];
    return [
      Section(
        title: 'Claude sessions',
        subtitle: sessions.isEmpty ? 'None running' : '${sessions.length} running',
        children: sessions.isEmpty
            ? [const ListTile(title: Text('No Claude sessions on this computer right now'))]
            : [for (final x in sessions) _sessionTile(x)],
      ),
      if (rest.isNotEmpty)
        Section(
          title: 'Interrupted',
          subtitle: 'Resume reopens the conversation on the computer and tells Claude to continue',
          children: [
            for (final d in rest)
              ListTile(
                leading: const Icon(Icons.pause_circle_outline_rounded),
                title: Text((d['label'] ?? d['title'] ?? d['id'].toString().substring(0, 8)).toString()),
                subtitle: Text('${d['why'] ?? ''} · ${ago(d['killed'] as num?)}'),
                trailing: FilledButton(
                    onPressed: busy ? null : () => _act('resume', {'id': d['id']}), child: const Text('Resume')),
              ),
          ],
        ),
    ];
  }

  List<Widget> _prompts(Map<String, dynamic> s) {
    final ps = ((s['prompts'] as List?) ?? []).cast<Map>();
    if (ps.isEmpty) return [];
    final t = Theme.of(context);
    return [
      Section(
        title: 'Waiting for your approval',
        subtitle: 'A resumed session asks before a risky step',
        children: [
          for (final p in ps)
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 8),
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                Text(p['label'].toString(), style: t.textTheme.titleSmall!.copyWith(fontWeight: FontWeight.w700)),
                const SizedBox(height: 6),
                Text(p['question'].toString(), style: const TextStyle(fontFamily: 'monospace', fontSize: 12.5)),
                const SizedBox(height: 8),
                Row(mainAxisAlignment: MainAxisAlignment.end, children: [
                  OutlinedButton(
                    onPressed: busy ? null : () => _act('approve', {'id': p['id'], 'yes': false}),
                    child: const Text('Deny'),
                  ),
                  const SizedBox(width: 8),
                  FilledButton(
                    onPressed: busy ? null : () => _act('approve', {'id': p['id'], 'yes': true}),
                    child: const Text('Approve'),
                  ),
                ]),
              ]),
            ),
        ],
      ),
    ];
  }

  Widget _sessionTile(Map x) {
    final frozen = x['frozen'] == true;
    final status = frozen
        ? const Pill('frozen', color: Color(0xFF3584E4))
        : x['status'] == 'busy'
            ? const Pill('working', color: Color(0xFFC88800))
            : x['status'] == 'idle'
                ? const Pill('idle', color: Color(0xFF26A269))
                : const Pill('?');
    return ExpansionTile(
      leading: Icon(x['where'] == 'VS Code' ? Icons.code_rounded : Icons.terminal_rounded),
      title: Text(x['label'] ?? '', maxLines: 1, overflow: TextOverflow.ellipsis),
      subtitle: Text('${(x['cwd'] as String).replaceFirst(RegExp(r'^/home/[^/]+'), '~')} · ${x['where']}',
          maxLines: 1, overflow: TextOverflow.ellipsis),
      trailing: status,
      childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
      expandedCrossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _kv('Model', x['model'] ?? '—'),
        _kv('Context', '${tok(x['context'])} tokens · ${tok(x['tokens_out'])} written'),
        _kv('Started', ago(x['started'] as num?)),
        _kv('PID', '${x['pid']}'),
        if ((x['last_prompt'] ?? '') != '')
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text('› ${x['last_prompt']}',
                style: const TextStyle(fontStyle: FontStyle.italic), maxLines: 4, overflow: TextOverflow.ellipsis),
          ),
        Row(mainAxisAlignment: MainAxisAlignment.end, children: [
          TextButton.icon(
            onPressed: busy ? null : () => _act(frozen ? 'thaw' : 'freeze', {'pid': x['pid']}),
            icon: Icon(frozen ? Icons.play_arrow_rounded : Icons.pause_rounded),
            label: Text(frozen ? 'Unfreeze' : 'Freeze'),
          ),
          TextButton.icon(
            style: TextButton.styleFrom(foregroundColor: Theme.of(context).colorScheme.error),
            onPressed: busy
                ? null
                : () => _act('kill', {'pid': x['pid']}, 'Kill only "${x['label']}"? It stays resumable.'),
            icon: const Icon(Icons.stop_circle_outlined),
            label: const Text('Kill'),
          ),
        ]),
      ],
    );
  }

  Widget _kv(String k, String v) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 2),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SizedBox(width: 80, child: Text(k, style: TextStyle(color: Theme.of(context).hintColor))),
          Expanded(child: Text(v)),
        ]),
      );

  Widget _live(Map<String, dynamic> s) {
    final proxy = s['proxy'] as Map?;
    final ex = s['exit'] as Map?;
    final wd = s['watchdog_view'] as Map?;
    final conns = (s['claude_conns'] as Map?) ?? {};
    final links = (s['links'] as List).cast<Map>();
    final ks = s['killswitch'];
    return Section(title: 'Live', children: [
      StatusRow(
          Icons.swap_vert_rounded,
          'Proxy',
          proxy == null
              ? 'Checking…'
              : proxy['ok'] == true
                  ? 'Live · ${(proxy['ms'] as num).round()} ms'
                  : 'Down · ${proxy['error']}',
          proxy == null ? 'off' : (proxy['ok'] == true ? 'ok' : 'bad')),
      StatusRow(
          Icons.compare_arrows_rounded,
          'Claude traffic',
          (s['direct'] ?? 0) > 0
              ? '${s['direct']} connection(s) bypass the proxy!'
              : conns.isEmpty
                  ? 'No open connections right now'
                  : conns.entries.map((e) => '${e.value} via ${e.key == '' ? 'default route' : e.key}').join(', '),
          (s['direct'] ?? 0) > 0 ? 'bad' : (conns.isEmpty ? 'off' : 'ok')),
      StatusRow(
          Icons.place_rounded,
          'Exit',
          ex?['ip'] == null
              ? 'Not checked yet'
              : '${ex!['country']} · ${ex['ip']} · ${ex['colo']} · ${ago(ex['at'] as num?)}'
                  '${ex['bad'] == true ? ' · BLOCKED REGION' : ''}',
          ex?['ip'] == null ? 'off' : (ex!['bad'] == true ? 'bad' : 'ok')),
      StatusRow(Icons.shield_rounded, 'Kill-switch',
          ks == true ? 'Active' : (ks == false ? 'Not loaded' : 'Cannot tell'), ks == true ? 'ok' : 'warn'),
      for (final l in links)
        StatusRow(
            l['kind'] == 'wifi' ? Icons.wifi_rounded : Icons.settings_ethernet_rounded,
            l['kind'] == 'wifi' ? 'Wi-Fi' : 'LAN',
            l['connected'] == true
                ? [
                    l['name'],
                    if (l['signal'] != null) '${l['signal']}%',
                    l['ip'],
                    if (l['iface'] == s['default_iface']) 'default route',
                    if ((s['link_lock'] as Map?)?['iface'] == l['iface']) 'carries Claude',
                  ].join(' · ')
                : 'Disconnected',
            l['connected'] == true ? 'ok' : 'off'),
      if (wd != null) StatusRow(Icons.security_rounded, 'Watchdog', wd['text'], wd['level']),
    ]);
  }

  List<Widget> _stability(Map<String, dynamic> h) {
    final up = (h['uptime'] as num?)?.toDouble();
    final drops = h['drops'] as int? ?? 0;
    final p95 = h['p95_ms'] as num?;
    return [
      Padding(
        padding: const EdgeInsets.fromLTRB(4, 22, 4, 8),
        child: Text('Stability · last 24 h',
            style: Theme.of(context).textTheme.titleMedium!.copyWith(fontWeight: FontWeight.w700)),
      ),
      Row(children: [
        StatTile(up == null ? '—' : (up >= 1 ? '100%' : '${(up * 100).toStringAsFixed(2)}%'), 'Uptime',
            level: up == null ? null : (up >= .99 ? 'ok' : up >= .9 ? 'warn' : 'bad')),
        const SizedBox(width: 8),
        StatTile(h['median_ms'] == null ? '—' : '${h['median_ms']} ms', 'Median'),
        const SizedBox(width: 8),
        StatTile(p95 == null ? '—' : '$p95 ms', 'p95',
            level: p95 == null ? null : (p95 < 1000 ? 'ok' : p95 < 2500 ? 'warn' : 'bad')),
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
              for (final t in ['24 h ago', '12 h', 'now'])
                Text(t, style: TextStyle(fontSize: 11, color: Theme.of(context).hintColor)),
            ]),
          ]),
        ),
      ),
      if ((h['profiles'] as List).isNotEmpty)
        Section(title: 'Profiles', children: [
          for (final p in (h['profiles'] as List).take(6))
            ListTile(
              leading: const Icon(Icons.vpn_lock_rounded),
              title: Text(p['name'].toString()),
              subtitle: Text('${p['checks']} checks${p['ms'] == null ? '' : ' · ${(p['ms'] as num).round()} ms'}'),
              trailing: Pill(
                  (p['up'] as num) >= 1 ? '100%' : '${((p['up'] as num) * 100).toStringAsFixed(2)}%',
                  color: levelColor((p['up'] as num) >= .99 ? 'ok' : (p['up'] as num) >= .9 ? 'warn' : 'bad')),
            ),
        ]),
    ];
  }

  Widget _activity() {
    const icons = {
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
    };
    return Section(
      title: 'Activity',
      children: evs.isEmpty
          ? [const ListTile(title: Text('Nothing yet'))]
          : [
              for (final e in evs.take(12))
                ListTile(
                  dense: true,
                  leading: Icon(icons[e['kind']] ?? Icons.info_outline_rounded),
                  title: Text(e['msg'].toString()),
                  trailing: Text(ago(e['t'] as num?), style: TextStyle(color: Theme.of(context).hintColor)),
                ),
            ],
    );
  }
}
