// The smart route: how every profile did, whether its server answers, and which one is best now.
import 'package:flutter/material.dart';

import 'api.dart';
import 'asks.dart';
import 'model.dart';
import 'overview.dart';
import 'widgets.dart';

/// A better profile than the one in use, while that one keeps dropping.
class BetterRoute extends StatelessWidget {
  const BetterRoute(this.m, {super.key});
  final ComputerModel m;
  @override
  Widget build(BuildContext context) {
    final x = m.better;
    if (x == null) return const SizedBox();
    return Section(help: 'smart_route', title: 'A better route', children: [
      ListTile(
        leading: Icon(Icons.alt_route_rounded, color: levelColor('warn')),
        title: Text('${x['name']}'),
        subtitle: Text('${x['text']}\n${m.profile?['name'] ?? 'The one in use'} dropped ${x['drops']} times within an hour'),
        trailing: FilledButton(onPressed: m.busy == null ? () => switchTo(context, m, x) : null, child: const Text('Switch')),
        onTap: () => RouteScreen.open(context, m),
      ),
    ]);
  }
}

class RouteScreen extends StatefulWidget {
  const RouteScreen(this.m, {super.key});
  final ComputerModel m;

  static Future<void> open(BuildContext context, ComputerModel m) => Navigator.push(context, MaterialPageRoute(builder: (_) => RouteScreen(m)));

  @override
  State<RouteScreen> createState() => _RouteScreenState();
}

class _RouteScreenState extends State<RouteScreen> {
  late final Api api = widget.m.api.fork();
  Map? d;
  String? error;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    api.close();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final r = await api.get('/v1/routes', timeout: const Duration(seconds: 40)) as Map;
      if (mounted) {
        setState(() {
          d = r;
          error = null;
        });
      }
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    }
  }

  Future<void> _measure() async {
    setState(() => busy = true);
    await attempt(context, () => api.action('routes-measure'));
    await _load();
    if (mounted) setState(() => busy = false);
  }

  Widget _row(Map x) {
    final up = x['up'] as num?, minutes = x['minutes'] as int? ?? 0, hours = minutes ~/ 60, answers = x['answers'];
    return ListTile(
      leading: Icon(answers == true ? Icons.cloud_done_outlined : answers == false ? Icons.cloud_off_rounded : Icons.cloud_queue_rounded,
          color: levelColor(answers == true ? 'ok' : answers == false ? 'bad' : 'off')),
      title: Text('${x['name']}', maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: Text([
        if (minutes == 0) 'not used yet' else 'used ${hours > 0 ? '$hours h' : '$minutes min'}',
        if (x['ms'] != null) '${x['ms']} ms',
        if ('${x['country'] ?? ''}'.isNotEmpty) '${x['country']}',
        if ('${x['why'] ?? ''}'.isNotEmpty) '${x['why']}' else if (answers == true) 'its server answers',
      ].join(' · ')),
      trailing: Row(mainAxisSize: MainAxisSize.min, children: [
        if (up != null) Pill('${(up * 100).toStringAsFixed(up >= .9995 ? 0 : 1)}%', color: levelColor(up >= .99 ? 'ok' : up >= .9 ? 'warn' : 'bad')),
        if (x['current'] == true) const Padding(padding: EdgeInsetsDirectional.only(start: 6), child: Pill('in use')),
      ]),
      onTap: x['current'] == true || widget.m.busy != null
          ? null
          : () async {
              await switchTo(context, widget.m, x);
              if (mounted) _load();
            },
    );
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: widget.m,
        builder: (context, _) {
          final d = this.d, m = widget.m, l = ((d?['profiles'] as List?) ?? const []).cast<Map>();
          return Scaffold(
            appBar: AppBar(title: const Text('Smart route')),
            body: RefreshIndicator(
              onRefresh: _load,
              child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
                if (busy || m.busy != null) const LinearProgressIndicator(minHeight: 2),
                SmartSwitch(m),
                BetterRoute(m),
                if (error != null) Section(title: 'Not up to date', children: [ListTile(title: Text(error!), trailing: TextButton(onPressed: _load, child: const Text('Try again')))]),
                if (d == null && error == null) const Padding(padding: EdgeInsets.all(40), child: Center(child: CircularProgressIndicator())),
                if (d != null)
                  Section(
                    help: 'smart_route',
                    title: 'Best first',
                    subtitle: (d['at'] as num? ?? 0) == 0 ? 'The servers were not asked yet' : 'Servers asked ${ago(d['at'] as num?)}',
                    trailing: TextButton(onPressed: busy || m.busy != null ? null : _measure, child: const Text('Measure now')),
                    children: [for (final x in l) _row(x), if (l.isEmpty) const ListTile(title: Text('Nothing is known yet. Test your profiles in Throne once'))],
                  ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(6, 14, 6, 0),
                  child: Text(
                      'The percentage is what Claude had while it used the profile in the last two weeks. A server that answers is a good sign, no proof; '
                      'Hysteria, TUIC and WireGuard cannot be asked without using them.',
                      style: Theme.of(context).textTheme.bodySmall!.copyWith(color: Theme.of(context).hintColor)),
                ),
              ]),
            ),
          );
        },
      );
}

/// Measure all the time, and after a drop go to the healthiest.
class SmartSwitch extends StatelessWidget {
  const SmartSwitch(this.m, {super.key});
  final ComputerModel m;
  @override
  Widget build(BuildContext context) {
    final on = m.want('smart_route', m.settings['smart_route'] == true), own = (m.settings['failover_profiles'] as List?)?.isNotEmpty == true;
    return Section(help: 'drop', title: 'After a drop', children: [
      Toggle(Icons.auto_awesome_rounded, 'Smart route', own ? 'Goes to the healthiest of your backup profiles' : 'Goes to the healthiest profile, and suggests a better one', on,
          m.busy == null ? (v) => run(context, m, 'option', body: {'smart_route': v}, label: 'Saving', show: {'smart_route': v}) : null),
    ]);
  }
}
