// Which way this phone goes out: its own VPN app, one of the computers, or neither. One tap changes it.
// Android runs one VPN at a time, so the phone's VPN app and Tailscale take turns.
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'model.dart';
import 'phone_checks.dart';
import 'through.dart';
import 'widgets.dart';

const throneApp = 'com.nb4a.throne';
const _own = ':vpn', _plain = ':plain';

class WayChooser extends StatefulWidget {
  const WayChooser({super.key, required this.models, required this.checks, this.changed});
  final List<ComputerModel> models;
  final PhoneChecks checks;
  final Future<void> Function()? changed; // the phone goes another way now
  @override
  State<WayChooser> createState() => _WayChooserState();
}

class _WayChooserState extends State<WayChooser> with WidgetsBindingObserver {
  static const _key = 'own-vpn';
  Way? now;
  String? busy; // the row that was tapped
  VpnApp? app; // the phone's own VPN app, once chosen

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    SharedPreferences.getInstance().then((p) {
      final l = p.getStringList(_key);
      if (mounted && l?.length == 2) setState(() => app = VpnApp(l![0], l[1]));
    });
    _look();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Back from a VPN app.
  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.resumed) _look();
  }

  Future<void> _look() async {
    final w = await widget.checks.way();
    if (mounted) setState(() => now = w);
  }

  String get _current {
    final w = now;
    if (w == null || !w.vpn) return '';
    if (!w.tailscale) return _own;
    if (!w.all) return _plain;
    final able = widget.models.where((m) => m.computer.node.isNotEmpty);
    return (able.where((m) => m.computer.node == w.via).firstOrNull ?? (able.length == 1 ? able.first : null))?.computer.deviceId ?? '';
  }

  Future<void> _go(String row, Future<void> Function() f) async {
    if (busy != null) return;
    setState(() => busy = row);
    try {
      await f();
      await _look();
      await widget.changed?.call();
    } finally {
      if (mounted) setState(() => busy = null);
    }
  }

  Future<VpnApp?> _pick() async {
    final all = (await widget.checks.vpnApps()).where((a) => a.package != tailscaleApp).toList();
    // the one that can be switched on from here comes first
    all.sort((a, b) => (a.package == throneApp ? 0 : 1).compareTo(b.package == throneApp ? 0 : 1));
    if (!mounted) return null;
    if (all.isEmpty) {
      say(context, 'No other VPN app is on this phone');
      return null;
    }
    final a = all.length == 1
        ? all.single
        : await showModalBottomSheet<VpnApp>(
            context: context,
            showDragHandle: true,
            builder: (c) => SafeArea(
              child: ListView(shrinkWrap: true, children: [
                const ListTile(
                    title: Text('Your VPN app', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
                    subtitle: Text('Throne is switched on from here. Any other app opens, and you connect there.')),
                for (final a in all) ListTile(leading: const Icon(Icons.vpn_key_rounded), title: Text(a.name), onTap: () => Navigator.pop(c, a)),
              ]),
            ),
          );
    if (a == null) return null;
    await (await SharedPreferences.getInstance()).setStringList(_key, [a.name, a.package]);
    if (mounted) setState(() => app = a);
    return a;
  }

  Future<void> _ownVpn() async {
    final a = app ?? await _pick();
    if (a == null) return;
    await _go(_own, () async {
      final r = await widget.checks.ownVpn(a.package);
      if (!mounted) return;
      say(context, switch (r) {
        'on' => '✓ Through ${a.name}',
        'opened' => 'Connect in ${a.name}, then come back',
        _ => '✗ ${a.name} did not switch on. Open it and connect there',
      });
    });
  }

  Future<void> _node(String row, String node, String done) => _go(row, () async {
        if (await switchWay(context, widget.checks, node) && mounted) say(context, '✓ $done');
      });

  Widget _row(String id, IconData icon, String title, String text, VoidCallback? go, {Widget? more}) {
    final on = _current == id;
    return ListTile(
      key: ValueKey('way-$id'),
      enabled: go != null || on,
      selected: on,
      leading: Icon(icon),
      title: Text(title),
      subtitle: Text(text),
      trailing: Row(mainAxisSize: MainAxisSize.min, children: [
        if (more != null) more,
        busy == id
            ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
            : Icon(on ? Icons.check_circle_rounded : Icons.radio_button_unchecked_rounded, color: on ? levelColor('ok') : null),
      ]),
      onTap: busy != null || on ? null : go,
    );
  }

  @override
  Widget build(BuildContext context) => now == null
      ? const SizedBox()
      : ListenableBuilder(
          listenable: Listenable.merge(widget.models),
          builder: (context, _) => Section(
            help: 'way',
            title: 'This phone goes out through',
            subtitle: 'Tap to change. Android runs one VPN at a time, so they take turns.',
            children: [
              _row(_own, Icons.vpn_key_rounded, app == null ? 'My own VPN' : 'My own VPN · ${app!.name}',
                  'Claude on this phone uses it. Tailscale is off meanwhile: away from home your computers are not reached', _ownVpn,
                  more: app == null ? null : IconButton(tooltip: 'Another VPN app', icon: const Icon(Icons.edit_outlined), onPressed: busy == null ? _pick : null)),
              for (final m in widget.models)
                _row(m.computer.deviceId, Icons.computer_rounded, m.computer.name, _about(m),
                    m.computer.node.isEmpty ? null : () => _node(m.computer.deviceId, m.computer.node, 'Through ${m.computer.name}')),
              _row(_plain, Icons.public_rounded, 'No VPN', 'The phone\'s plain internet. Your computers stay connected everywhere, Claude on this phone is not protected',
                  () => _node(_plain, '', 'On your plain internet. Your computers stay connected')),
            ],
          ),
        );

  String _about(ComputerModel m) {
    if (m.computer.node.isNotEmpty) {
      final c = '${m.exit?['country'] ?? ''}';
      return 'Claude on this phone uses its route${c.isEmpty ? '' : ' ($c)'}, and your computers stay connected everywhere';
    }
    final step = m.openStep;
    return step == null ? 'Cannot be chosen yet: it has not said that it lets this phone out' : 'At that computer, Phone → Tailscale: $step';
  }
}
