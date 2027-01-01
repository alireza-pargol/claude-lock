// This phone: where Claude on it comes out, and a guide to lock it, where every step can be tested.
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api.dart';
import 'help.dart';
import 'model.dart';
import 'phone_checks.dart';
import 'store.dart';
import 'through.dart';
import 'way.dart';
import 'widgets.dart';

class PhoneTab extends StatefulWidget {
  const PhoneTab({super.key, this.checks = const PhoneChecks(), this.computerExit, this.computerIp, this.routeDown = false, this.api, this.name = 'the computer', this.models = const []});
  final PhoneChecks checks;
  final String? computerExit, computerIp; // the country and address Claude leaves from on the paired computer
  final bool routeDown; // Claude's route on that computer is down
  final Api? api; // that computer; null when none is paired
  final String name; // what this phone calls it
  final List<ComputerModel> models; // every paired computer: each can be the way out
  @override
  State<PhoneTab> createState() => _PhoneTabState();
}

class _PhoneTabState extends State<PhoneTab> with WidgetsBindingObserver {
  Map<String, dynamic> rules = const {};
  Exit? main;
  Map<String, Exit> routes = {};
  bool? vpn, carriesAll;
  Leak? leak;
  ThroughState? through;
  int turn = 0;
  final Set<String> running = {};

  List<String> get domains => ((rules['domains_suffix'] as List?) ?? const []).cast<String>();
  bool _blocked(String? c) => c != null && ((rules['blocked_countries'] as List?) ?? const []).contains(c.toUpperCase());

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    Store.bundledRules().then((r) {
      if (!mounted) return;
      setState(() => rules = r);
      _all();
    });
  }

  @override
  void didUpdateWidget(PhoneTab old) {
    super.didUpdateWidget(old);
    if (old.api != widget.api) through = null; // that was about the other computer
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Back from the VPN app: look again.
  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.resumed) _all();
  }

  /// Phones do not let one app switch another on, but this one can bring it up.
  Future<void> _openVpn() => _step('open', () async {
        final apps = await widget.checks.vpnApps();
        if (apps.isEmpty) return widget.checks.openVpnSettings();
        if (!mounted) return;
        final app = apps.length == 1
            ? apps.single
            : await showModalBottomSheet<VpnApp>(
                context: context,
                showDragHandle: true,
                builder: (c) => SafeArea(
                  child: ListView(shrinkWrap: true, children: [
                    const ListTile(title: Text('Which VPN app?', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700))),
                    for (final a in apps)
                      ListTile(leading: const Icon(Icons.vpn_key_rounded), title: Text(a.name), onTap: () => Navigator.pop(c, a)),
                  ]),
                ),
              );
        if (app != null) await widget.checks.openApp(app.package);
      });

  Future<void> _step(String name, Future<void> Function() f) async {
    if (running.contains(name)) return;
    setState(() => running.add(name));
    try {
      await f();
    } on PlatformException catch (e) {
      if (mounted) say(context, '✗ ${e.message ?? 'That check is not possible on this phone'}');
    } finally {
      if (mounted) setState(() => running.remove(name));
    }
  }

  /// Just switched: the new way needs a moment, and a look from before says nothing about it.
  Future<void> _settle() async {
    while (mounted && (running.contains('main') || running.contains('vpn'))) {
      await Future.delayed(const Duration(milliseconds: 200));
    }
    if (mounted) await _all(tries: 6);
  }

  Future<Exit> _exit(int tries) async {
    var e = await widget.checks.exit('claude.ai');
    for (var n = 1; n < tries && !e.reached && mounted; n++) {
      await Future.delayed(const Duration(milliseconds: 1500));
      e = await widget.checks.exit('claude.ai');
    }
    return e;
  }

  Future<void> _all({int tries = 1}) => Future.wait([
        _step('main', () async => main = await _exit(tries)),
        _step('vpn', () async {
          vpn = await widget.checks.vpnOn();
          carriesAll = await widget.checks.carriesAll();
        }),
      ]);

  Future<void> _routes() => _step('routes', () async {
        final r = await Future.wait(domains.map(widget.checks.exit));
        routes = {for (final (i, d) in domains.indexed) d: r[i]};
        if (routes['claude.ai'] != null) main = routes['claude.ai'];
      });

  Future<void> _leakTest() => _step('leak', () async => leak = await widget.checks.leak());

  (String, String) _route(String d) {
    final e = routes[d];
    if (running.contains('routes')) return ('Checking…', 'busy');
    if (e == null) return ('Not checked yet', 'off');
    if (!e.reached) return ('No answer: ${e.error}', 'off');
    if (e.country == null) return ('Reachable, but it does not tell the country', 'off');
    if (_blocked(e.country)) return ('${e.country} · ${e.ip} · a blocked region', 'bad');
    if (main?.country != null && e.country != main!.country) return ('${e.country} · another route than claude.ai', 'warn');
    return ('${e.country} · ${e.ip}', 'ok');
  }

  static const _leakText = {
    Leak.safe: ('Nothing got out without the VPN: the kill-switch works', 'ok'),
    Leak.leaks: ('This phone still reached the internet without the VPN', 'bad'),
    Leak.vpnOn: ('The VPN is still on: turn it off, then test again', 'warn'),
    Leak.noNetwork: ('No Wi-Fi or mobile data, so the test says nothing', 'warn'),
  };

  Widget _result(String step, (String, String)? r) => running.contains(step)
      ? const ListTile(leading: SizedBox(width: 24), title: Text('Checking…'), trailing: SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2)))
      : r == null
          ? const SizedBox()
          : StatusRow(
              r.$2 == 'ok' ? Icons.check_circle_rounded : r.$2 == 'bad' ? Icons.cancel_rounded : Icons.info_rounded, r.$1, '', r.$2);

  @override
  Widget build(BuildContext context) {
    final e = main, busy = running.contains('main'), bad = _blocked(e?.country);
    final other = widget.computerExit, around = vpn == true && carriesAll == false;
    // Tailscale reaches the computer and the phone goes out by itself: that is a choice, not a fault
    final own = around && through?.reached == true;
    final level = busy || e == null ? 'busy' : own ? 'warn' : !e.reached || bad ? 'bad' : vpn == false || carriesAll == false ? 'warn' : 'ok';
    return RefreshIndicator(
      onRefresh: _all,
      child: ListView(padding: const EdgeInsets.fromLTRB(14, 8, 14, 32), children: [
        StatusHero(
          help: 'phone_route',
          action: (vpn == false || around && !own) && widget.checks.canOpenVpn
              ? HeroButton('Open my VPN app', Icons.power_settings_new_rounded, running.contains('open') ? null : _openVpn)
              : null,
          level: level,
          title: busy || e == null
              ? 'Checking…'
              : own
              ? 'On your plain internet'
              : !e.reached
                  ? 'No route'
                  : bad
                      ? 'Wrong country'
                      : vpn == false
                          ? 'VPN is off'
                          : around
                              ? 'Not through the VPN'
                              : 'Claude route OK',
          detail: busy || e == null
              ? ''
              : own
              ? '${widget.name} is connected: its sessions, tasks and approvals work from here.\n\n'
                  'Only the Claude app on this phone is not behind its route: '
                  '${!e.reached ? 'claude.ai does not answer here' : 'it would leave from ${e.country ?? 'your real address'}${bad ? ', a blocked region' : ''}'}. '
                  'To use it, choose your own VPN or a computer below.'
              : !e.reached
                  ? 'claude.ai cannot be reached from this phone: ${e.error}'
                  : bad
                      ? 'Claude on this phone comes out in ${e.country}, a blocked region. Switch the profile in your VPN app.'
                      : vpn == false
                          ? 'Claude on this phone uses your real address (${e.country ?? '?'}).'
                          : around
                              ? 'The VPN that is on carries only its own network, so Claude uses your real address (${e.country ?? '?'}).'
                              : 'Claude on this phone comes out in ${e.country ?? 'an unknown country'}',
          chips: [
            if (e?.ip != null) e!.ip!,
            if (vpn != null) vpn! ? 'VPN on' : 'VPN off',
            if (e?.country != null && (other ?? '') != '') e!.country == other ? 'same as the computer' : 'computer: $other',
          ],
        ),
        const SizedBox(height: 14),
        FilledButton.tonalIcon(
            onPressed: running.isEmpty ? _all : null, icon: const Icon(Icons.refresh_rounded), label: const Text('Check again')),
        if (widget.models.isNotEmpty && widget.checks.canOpenVpn) WayChooser(models: widget.models, checks: widget.checks, changed: () async {
          if (!mounted) return;
          await _settle();
          if (mounted) setState(() => turn++);
        }),
        if (widget.api != null) ThroughComputer(api: widget.api!, checks: widget.checks, exitIp: widget.computerIp, routeDown: widget.routeDown, turn: turn,
            found: (s) => mounted ? setState(() => through = s) : null, changed: _all),
        const Section(
          help: 'lock_phone',
          title: 'Lock this phone',
          subtitle: 'Phones do not let one app control another, so the lock lives in your VPN app. '
              'Do each step, then press its button.',
          children: [],
        ),
        _Step(
          number: 1,
          title: 'Turn on your VPN app',
          text: 'Throne, sing-box, v2rayNG or Hiddify, with your Claude profile chosen.',
          level: running.contains('vpn') ? 'busy' : vpn == null ? 'off' : vpn! ? 'ok' : 'bad',
          button: 'Check VPN',
          onPressed: running.contains('vpn') ? null : () => _step('vpn', () async => vpn = await widget.checks.vpnOn()),
          extra: vpn == true || !Platform.isAndroid
              ? null
              : TextButton.icon(
                  onPressed: () => openDownload('throne_android'), icon: const Icon(Icons.download_rounded), label: const Text('Get Throne')),
          children: [
            _result('vpn', vpn == null ? null : vpn! ? ('A VPN is on', 'ok') : ('No VPN is on', 'bad')),
          ],
        ),
        _Step(
          number: 2,
          title: 'Send Claude through it',
          text: 'Add a route rule in that app: these domains → your Claude profile, never "direct".',
          level: running.contains('routes')
              ? 'busy'
              : routes.isEmpty
                  ? 'off'
                  : domains.any((d) => _route(d).$2 == 'bad')
                      ? 'bad'
                      : domains.any((d) => _route(d).$2 == 'warn')
                          ? 'warn'
                          : domains.any((d) => _route(d).$2 == 'ok')
                              ? 'ok'
                              : 'bad',
          button: 'Check routes',
          onPressed: running.contains('routes') || domains.isEmpty ? null : _routes,
          extra: TextButton.icon(
            onPressed: () {
              Clipboard.setData(ClipboardData(text: domains.join('\n')));
              say(context, 'Domains copied');
            },
            icon: const Icon(Icons.copy_rounded),
            label: const Text('Copy domains'),
          ),
          children: [
            for (final d in domains)
              StatusRow(Icons.language_rounded, d, _route(d).$1, _route(d).$2),
          ],
        ),
        _Step(
          number: 3,
          title: 'Block everything without the VPN',
          text: Platform.isAndroid
              ? 'In VPN settings, open ⚙ next to your VPN app and turn on "Always-on VPN" and "Block connections without VPN".'
              : 'In your VPN app turn on "On demand" and "Include all networks", if it has them.',
          level: running.contains('leak') ? 'busy' : leak == null ? 'off' : _leakText[leak]!.$2,
          button: 'Test it',
          onPressed: running.contains('leak')
              ? null
              : () async {
                  if (await confirm(context, 'Test the kill-switch',
                      body: '1. Stop the VPN in its own app.\n2. Come back here and press Test.\n\n'
                          'The app then tries to reach the internet; with the kill-switch on, nothing gets through. '
                          'Turn the VPN on again afterwards.',
                      yes: 'Test')) {
                    _leakTest();
                  }
                },
          extra: Platform.isAndroid
              ? TextButton.icon(
                  onPressed: () => _step('open', widget.checks.openVpnSettings),
                  icon: const Icon(Icons.open_in_new_rounded),
                  label: const Text('VPN settings'))
              : null,
          children: [_result('leak', leak == null ? null : _leakText[leak])],
        ),
      ]),
    );
  }
}

class _Step extends StatelessWidget {
  const _Step({
    required this.number,
    required this.title,
    required this.text,
    required this.level,
    required this.button,
    required this.onPressed,
    this.extra,
    this.children = const [],
  });
  final int number;
  final String title, text, level, button;
  final VoidCallback? onPressed;
  final Widget? extra;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final c = levelColor(level), t = Theme.of(context);
    final done = level == 'ok';
    return Card(
      margin: const EdgeInsets.only(top: 10),
      child: Padding(
        padding: const EdgeInsets.only(top: 6, bottom: 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          ListTile(
            leading: CircleAvatar(
              backgroundColor: level == 'off' ? t.colorScheme.surfaceContainerHighest : c.withValues(alpha: .18),
              foregroundColor: level == 'off' ? t.colorScheme.onSurface : c,
              child: done ? const Icon(Icons.check_rounded) : Text('$number'),
            ),
            title: Text(title, style: const TextStyle(fontWeight: FontWeight.w700)),
            subtitle: Text(text),
          ),
          ...children,
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 4),
            child: Wrap(alignment: WrapAlignment.end, spacing: 8, children: [
              if (extra != null) extra!,
              FilledButton.tonal(onPressed: onPressed, child: Text(button)),
            ]),
          ),
        ]),
      ),
    );
  }
}
