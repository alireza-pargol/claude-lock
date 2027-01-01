// Going out through the paired computer: the phone's half of the Tailscale setup. Every step is checked, none is assumed.
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import 'api.dart';
import 'phone_checks.dart';
import 'widgets.dart';

const tailscaleApp = 'com.tailscale.ipn';

typedef Through = ({String level, String text, bool done});

/// What one look found out; the texts follow from it.
class ThroughState {
  const ThroughState({this.computer, this.error, this.old = false, this.installed, this.probe, this.carriesAll, this.exit, this.exitIp, this.routeDown = false});
  final Map? computer; // what the computer says about its own half; null when it did not answer
  final String? error;
  final bool old; // a Claude Lock there that does not know this yet
  final bool? installed, carriesAll; // null: this phone cannot tell
  final Probe? probe;
  final Exit? exit;
  final bool routeDown; // the computer says its route to Claude is down
  final String? exitIp; // where the computer itself comes out

  bool get passesOn => computer?['exit'] == true;
  bool get reached => probe?.ms != null;

  /// The first step at the computer that is still open. "phone" is this phone's own half.
  Map? get todo => ((computer?['steps'] as List?) ?? const []).cast<Map>().where((s) => s['done'] != true && s['key'] != 'phone').firstOrNull;

  /// The phone is on its way through the computer, and Throne there takes nothing: other sites use its plain internet.
  bool get unlocked => passesOn && reached && carriesAll == true && (todo?['key'] == 'tun' || routeDown);

  /// Everything goes into Tailscale and nobody answers there: the phone has no internet, and this is the way out.
  bool get stranded => computer == null && !old && carriesAll == true && exit?.reached == false;

  /// Tailscale is on and reaches the computer, but the phone goes out by itself: one button changes that.
  bool get canGo => carriesAll == false && reached && passesOn && todo == null && '${computer?['name'] ?? ''}'.isNotEmpty;

  Through get atComputer => computer == null
      ? (level: old ? 'warn' : 'bad', text: old ? 'Update Claude Lock on the computer first (1.7.0 or later)' : error ?? 'The computer does not answer', done: false)
      : todo == null
          ? (level: 'ok', text: 'Ready', done: true)
          : (level: 'warn', text: 'On the computer, Phone → Tailscale: ${todo!['title']}', done: false);

  Through get app => installed == true || reached
      ? (level: 'ok', text: 'Installed', done: true)
      : (level: installed == null ? 'off' : 'warn', text: 'Install it, and sign in with the same account as on the computer', done: false);

  Through get way => reached
      ? (level: 'ok', text: '${probe!.host} · ${probe!.ms} ms', done: true)
      : (
          level: computer == null || '${computer!['ip'] ?? ''}'.isEmpty ? 'off' : 'warn',
          text: 'Open Tailscale and switch it on. Android runs one VPN at a time, so your other VPN app stops',
          done: false
        );

  Through get route {
    final e = exit, same = e?.ip != null && e!.ip == exitIp;
    if (!reached) return (level: 'off', text: 'Comes after the steps above', done: false);
    if (carriesAll == false || (carriesAll == null && !same)) {
      return (level: 'warn', text: 'In Tailscale: Exit node → this computer', done: false);
    }
    if (e == null || !e.reached) {
      final name = (e?.error ?? '').toLowerCase();
      return name.contains('no address') || name.contains('nodename') || name.contains('lookup')
          ? (level: 'bad', text: 'Claude\'s names are not found. In Tailscale\'s console, DNS: add Cloudflare with "Use with exit node"', done: false)
          : (level: 'bad', text: 'claude.ai does not answer: ${e?.error ?? 'not checked'}. Is Throne on the computer connected?', done: false);
    }
    if (!same && exitIp != null) {
      return (level: 'warn', text: 'Claude leaves from ${e.ip ?? 'another address'}, the computer from $exitIp. Is this computer the exit node?', done: false);
    }
    return (level: 'ok', text: 'Claude leaves from ${[e.country, e.ip].nonNulls.join(' · ')}, like on the computer', done: true);
  }
}

/// Through that computer, or with the phone's own internet (""). Tailscale does it.
Future<bool> switchWay(BuildContext context, PhoneChecks checks, String node) async {
  final done = await checks.exitNode(node);
  if (!done && context.mounted) say(context, '✗ Tailscale did not switch. Open it and choose Exit node → ${node.isEmpty ? 'None' : node}');
  return done;
}

class ThroughComputer extends StatefulWidget {
  const ThroughComputer({super.key, required this.api, required this.checks, this.exitIp, this.routeDown = false, this.turn = 0, this.found, this.changed, this.launch = _launch});
  final Api api;
  final PhoneChecks checks;
  final String? exitIp;
  final bool routeDown;
  final int turn; // another number: look again
  final ValueChanged<ThroughState>? found;
  final VoidCallback? changed; // the phone goes another way now
  final Future<void> Function(Uri) launch;
  static Future<void> _launch(Uri u) => launchUrl(u, mode: LaunchMode.externalApplication);
  @override
  State<ThroughComputer> createState() => _ThroughComputerState();
}

class _ThroughComputerState extends State<ThroughComputer> with WidgetsBindingObserver {
  ThroughState? s;
  bool busy = false;
  int _round = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _look();
  }

  @override
  void didUpdateWidget(ThroughComputer old) {
    super.didUpdateWidget(old);
    if (old.api != widget.api) {
      s = null;
      _look();
    } else if (old.turn != widget.turn) {
      _look();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Back from Tailscale: look again.
  @override
  void didChangeAppLifecycleState(AppLifecycleState l) {
    if (l == AppLifecycleState.resumed) _look();
  }

  Future<void> _look() async {
    final round = ++_round;
    setState(() => busy = true);
    Map? computer;
    String? error;
    var old = false;
    final own = Future.wait<Object?>([widget.checks.hasApp(tailscaleApp), widget.checks.carriesAll(), widget.checks.exit('claude.ai')]);
    try {
      computer = await widget.api.get('/v1/tailscale') as Map;
    } on ApiError catch (e) {
      old = e.code == 404;
      error = e.message;
    }
    final ip = '${computer?['ip'] ?? ''}';
    final probe = ip.isEmpty ? null : await widget.api.probe(ip);
    final o = await own;
    if (!mounted || round != _round) return;
    setState(() {
      busy = false;
      s = ThroughState(
          computer: computer, error: error, old: old, probe: probe, exitIp: widget.exitIp, routeDown: widget.routeDown,
          installed: o[0] as bool?, carriesAll: o[1] as bool?, exit: o[2] as Exit?);
    });
    widget.found?.call(s!);
  }

  Future<void> _go(String node) async {
    setState(() => busy = true);
    final done = await switchWay(context, widget.checks, node);
    if (!mounted) return;
    widget.changed?.call();
    await _look();
    if (mounted && done && node.isEmpty && s?.reached == true) say(context, '✓ On your own internet. The computer is still connected');
  }

  Future<void> _app() async {
    try {
      if (s?.installed == true) return await widget.checks.openApp(tailscaleApp);
      await widget.launch(Uri.parse('https://tailscale.com/download'));
    } catch (_) {
      if (mounted) say(context, '✗ Tailscale cannot be opened from here');
    }
  }

  Widget _row(String title, Through t) => ListTile(
        leading: Icon(t.done ? Icons.check_circle_rounded : Icons.radio_button_unchecked_rounded, color: levelColor(t.level)),
        title: Text(title),
        subtitle: Text(t.text),
      );

  @override
  Widget build(BuildContext context) {
    final s = this.s;
    return Section(
      title: 'Go out through the computer',
      subtitle: 'With Tailscale the phone reaches the computer from anywhere, and can use its locked route.',
      children: [
        if (s == null)
          const ListTile(title: Text('Checking…'))
        else ...[
          if (s.stranded)
            const ListTile(
              leading: Icon(Icons.warning_amber_rounded),
              title: Text('The computer is gone, and this phone goes out through it'),
              subtitle: Text('To be online without it: use your own internet with the button below (in Tailscale: Exit node → None), '
                  'or switch on your own VPN app.'),
            )
          else if (s.unlocked)
            const ListTile(
              leading: Icon(Icons.info_outline_rounded),
              title: Text('Throne on the computer does not take this phone along'),
              subtitle: Text('Claude stays blocked here until it does. Other sites use the computer\'s plain internet, '
                  'so a site that is blocked there does not open here either.'),
            ),
          _row('The computer is set up', s.atComputer),
          _row('Tailscale is on this phone', s.app),
          _row('The computer is reached through it', s.way),
          if (s.passesOn)
            _row('Claude leaves through the computer', s.route)
          else if (s.computer != null)
            const ListTile(
              leading: Icon(Icons.info_outline_rounded),
              title: Text('Only reaching it, for now'),
              subtitle: Text('This computer does not pass its route on yet. With Claude Lock 1.10.0 or later it can; '
                  'until then keep your own VPN app for Claude here.'),
            ),
        ],
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 4, 16, 10),
          child: Align(alignment: Alignment.centerRight, child: Wrap(alignment: WrapAlignment.end, spacing: 8, children: [
            TextButton(onPressed: busy ? null : _look, child: Text(busy ? 'Checking…' : 'Check')),
            if (s != null && widget.checks.canOpenVpn && s.installed == true)
              if (s.carriesAll == true && (s.stranded || s.passesOn && s.reached))
                TextButton(onPressed: busy ? null : () => _go(''), child: const Text('Use my own internet'))
              else if (s.canGo)
                TextButton(onPressed: busy ? null : () => _go('${s.computer!['name']}'), child: const Text('Go through the computer')),
            FilledButton.tonal(onPressed: _app, child: Text(s?.installed == true ? 'Open Tailscale' : 'Get Tailscale')),
          ])),
        ),
      ],
    );
  }
}
