// This phone: where do Claude and Claude Duet on it come out, and how to lock them to one route.
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api.dart';
import 'store.dart';
import 'widgets.dart';

const _system = MethodChannel('claudelock/system');

class PhoneTab extends StatefulWidget {
  const PhoneTab({super.key, this.rules});
  final Map<String, dynamic>? rules; // fresher rules from a computer, if one is reachable
  @override
  State<PhoneTab> createState() => _PhoneTabState();
}

class _PhoneTabState extends State<PhoneTab> {
  PhoneExit? exit;
  String? error;
  bool checking = false;
  Map<String, dynamic>? rules;

  @override
  void initState() {
    super.initState();
    Store.bundledRules().then((r) => setState(() => rules = widget.rules ?? r));
    _check();
  }

  Future<void> _check() async {
    setState(() {
      checking = true;
      error = null;
    });
    try {
      final e = await PhoneExit.check();
      if (mounted) setState(() => exit = e);
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    }
    if (mounted) setState(() => checking = false);
  }

  bool get _bad =>
      exit != null && ((rules?['blocked_countries'] as List?) ?? []).contains(exit!.country.toUpperCase());

  @override
  Widget build(BuildContext context) {
    final domains = ((rules?['domains_suffix'] as List?) ?? []).cast<String>();
    final level = checking ? 'busy' : error != null ? 'bad' : _bad ? 'bad' : exit != null ? 'ok' : 'off';
    return RefreshIndicator(
      onRefresh: _check,
      child: ListView(padding: const EdgeInsets.fromLTRB(14, 8, 14, 32), children: [
        StatusHero(
          level: level,
          title: checking
              ? 'Checking…'
              : error != null
                  ? 'No route'
                  : _bad
                      ? 'Wrong country'
                      : 'Claude route OK',
          detail: error ??
              (exit == null
                  ? ''
                  : _bad
                      ? 'Claude and Duet on this phone come out in ${exit!.country}, a blocked region. '
                          'Switch the profile in Throne.'
                      : 'Claude and Duet on this phone come out in ${exit!.country}'),
          chips: [if (exit != null) ...[exit!.ip, 'Cloudflare ${exit!.colo}']],
        ),
        const SizedBox(height: 14),
        FilledButton.tonalIcon(
            onPressed: checking ? null : _check, icon: const Icon(Icons.refresh_rounded), label: const Text('Check again')),
        Section(
          title: 'Lock this phone',
          subtitle: 'Phones do not let one app control another, so the lock lives in your VPN app',
          children: [
            const ListTile(
              leading: CircleAvatar(child: Text('1')),
              title: Text('In Throne (or sing-box / v2rayNG / Hiddify): add a route rule'),
              subtitle: Text('Domains below → your Claude profile, exactly like "Claude lock (pinned)" on the computer. '
                  'Never "direct" for these.'),
            ),
            ListTile(
              leading: const SizedBox(width: 40),
              title: Text(domains.join('\n'), style: const TextStyle(fontFamily: 'monospace', fontSize: 13)),
              trailing: IconButton(
                tooltip: 'Copy',
                icon: const Icon(Icons.copy_rounded),
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: domains.join('\n')));
                  ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Domains copied')));
                },
              ),
            ),
            if (Platform.isAndroid)
              ListTile(
                leading: const CircleAvatar(child: Text('2')),
                title: const Text('Android kill-switch'),
                subtitle: const Text('VPN settings → Throne ⚙ → turn on "Always-on VPN" and '
                    '"Block connections without VPN". Then nothing leaves the phone when Throne is off.'),
                trailing: const Icon(Icons.open_in_new_rounded),
                onTap: () => _system.invokeMethod('openVpnSettings'),
              )
            else
              const ListTile(
                leading: CircleAvatar(child: Text('2')),
                title: Text('iOS kill-switch'),
                subtitle: Text('In your VPN app turn on "On demand" / "Include all networks" '
                    'so traffic never leaves without it.'),
              ),
            const ListTile(
              leading: CircleAvatar(child: Text('3')),
              title: Text('Check'),
              subtitle: Text('Pull down here: the country above must be the one of your Claude profile.'),
            ),
          ],
        ),
      ]),
    );
  }
}
