import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:url_launcher/url_launcher.dart';

import 'api.dart';
import 'dashboard.dart';
import 'pair.dart';
import 'phone.dart';
import 'store.dart';

const repo = 'alireza-pargol/claude-lock';

void main() => runApp(const ClaudeLockApp());

class ClaudeLockApp extends StatelessWidget {
  const ClaudeLockApp({super.key});
  @override
  Widget build(BuildContext context) {
    ThemeData theme(Brightness b) => ThemeData(
          useMaterial3: true,
          colorSchemeSeed: const Color(0xFFD97757),
          brightness: b,
          cardTheme: const CardThemeData(elevation: 0),
        );
    return MaterialApp(
      title: 'Claude Lock',
      debugShowCheckedModeBanner: false,
      theme: theme(Brightness.light),
      darkTheme: theme(Brightness.dark),
      home: const Home(),
    );
  }
}

class Home extends StatefulWidget {
  const Home({super.key});
  @override
  State<Home> createState() => _HomeState();
}

class _HomeState extends State<Home> {
  List<Computer> computers = [];
  int current = 0;
  int tab = 0;
  bool loaded = false;
  String version = '';
  Map<String, dynamic>? update; // newer GitHub release, if any

  @override
  void initState() {
    super.initState();
    Store.load().then((l) => setState(() {
          computers = l;
          loaded = true;
        }));
    PackageInfo.fromPlatform().then((p) {
      setState(() => version = p.version);
      _checkUpdate();
    });
  }

  Future<void> _checkUpdate() async {
    final c = HttpClient()..connectionTimeout = const Duration(seconds: 8);
    try {
      final req = await c.getUrl(Uri.parse('https://api.github.com/repos/$repo/releases/latest'));
      req.headers.set('Accept', 'application/vnd.github+json');
      final res = await req.close();
      if (res.statusCode != 200) return;
      final j = jsonDecode(await res.transform(utf8.decoder).join()) as Map<String, dynamic>;
      final tag = (j['tag_name'] as String? ?? '').replaceFirst('v', '');
      if (_newer(tag, version) && mounted) setState(() => update = j);
    } catch (_) {
      // offline or GitHub blocked: try next time
    } finally {
      c.close(force: true);
    }
  }

  static bool _newer(String a, String b) {
    List<int> p(String v) => v.split('+').first.split('.').map((x) => int.tryParse(x) ?? 0).toList();
    final x = p(a), y = p(b);
    for (var i = 0; i < 3; i++) {
      final xi = i < x.length ? x[i] : 0, yi = i < y.length ? y[i] : 0;
      if (xi != yi) return xi > yi;
    }
    return false;
  }

  Future<void> _install() async {
    final assets = (update?['assets'] as List? ?? []).cast<Map>();
    final apk = assets.where((a) => (a['name'] as String).endsWith('.apk')).firstOrNull;
    final url = Platform.isAndroid && apk != null ? apk['browser_download_url'] : update?['html_url'];
    if (url != null) await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);
  }

  Future<void> _pair() async {
    final c = await Navigator.push<Computer>(context, MaterialPageRoute(builder: (_) => const PairScreen()));
    if (c == null) return;
    setState(() {
      computers.removeWhere((x) => x.name == c.name && x.hosts.join() == c.hosts.join());
      computers.add(c);
      current = computers.length - 1;
      tab = 0;
    });
    await Store.save(computers);
  }

  Future<void> _remove(Computer c) async {
    await Store.remove(computers, c);
    setState(() => current = 0);
  }

  @override
  Widget build(BuildContext context) {
    final comp = computers.isEmpty ? null : computers[current.clamp(0, computers.length - 1)];
    return Scaffold(
      appBar: AppBar(
        title: tab == 0 && computers.length > 1
            ? DropdownButtonHideUnderline(
                child: DropdownButton<int>(
                  value: current,
                  items: [
                    for (var i = 0; i < computers.length; i++)
                      DropdownMenuItem(value: i, child: Text(computers[i].name)),
                  ],
                  onChanged: (i) => setState(() => current = i ?? 0),
                ),
              )
            : Text(tab == 0 ? (comp?.name ?? 'Claude Lock') : tab == 1 ? 'This phone' : 'About'),
        actions: [
          if (tab == 0)
            IconButton(tooltip: 'Pair a computer', onPressed: _pair, icon: const Icon(Icons.add_link_rounded)),
        ],
      ),
      body: Column(children: [
        if (update != null)
          MaterialBanner(
            content: Text('Claude Lock ${update!['tag_name']} is available'),
            leading: const Icon(Icons.system_update_rounded),
            actions: [
              TextButton(onPressed: () => setState(() => update = null), child: const Text('Later')),
              FilledButton(onPressed: _install, child: const Text('Update')),
            ],
          ),
        Expanded(
          child: !loaded
              ? const Center(child: CircularProgressIndicator())
              : switch (tab) {
                  0 => comp == null
                      ? _Welcome(onPair: _pair)
                      : Dashboard(
                          key: ValueKey(comp.deviceId),
                          computer: comp,
                          onChanged: () => Store.save(computers),
                          onUnpaired: () {},
                        ),
                  1 => const PhoneTab(),
                  _ => _About(
                      version: version,
                      computers: computers,
                      onRemove: _remove,
                      onCheck: () async {
                        await _checkUpdate();
                        if (!context.mounted) return;
                        if (update == null) {
                          ScaffoldMessenger.of(context)
                              .showSnackBar(const SnackBar(content: Text('You have the latest version')));
                        }
                      },
                    ),
                },
        ),
      ]),
      bottomNavigationBar: NavigationBar(
        selectedIndex: tab,
        onDestinationSelected: (i) => setState(() => tab = i),
        destinations: const [
          NavigationDestination(icon: Icon(Icons.computer_rounded), label: 'Computer'),
          NavigationDestination(icon: Icon(Icons.smartphone_rounded), label: 'This phone'),
          NavigationDestination(icon: Icon(Icons.info_outline_rounded), label: 'About'),
        ],
      ),
    );
  }
}

class _Welcome extends StatelessWidget {
  const _Welcome({required this.onPair});
  final VoidCallback onPair;
  @override
  Widget build(BuildContext context) => Center(
        child: Padding(
          padding: const EdgeInsets.all(32),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Icon(Icons.shield_rounded, size: 72, color: Theme.of(context).colorScheme.primary),
            const SizedBox(height: 16),
            Text('Claude Lock', style: Theme.of(context).textTheme.headlineSmall),
            const SizedBox(height: 8),
            const Text('Pair with Claude Lock on your computer to see its sessions, '
                'freeze or resume them, and get its status anywhere.',
                textAlign: TextAlign.center),
            const SizedBox(height: 24),
            FilledButton.icon(onPressed: onPair, icon: const Icon(Icons.qr_code_scanner_rounded),
                label: const Text('Pair with a computer')),
          ]),
        ),
      );
}

class _About extends StatelessWidget {
  const _About({required this.version, required this.computers, required this.onRemove, required this.onCheck});
  final String version;
  final List<Computer> computers;
  final Future<void> Function(Computer) onRemove;
  final VoidCallback onCheck;
  @override
  Widget build(BuildContext context) => ListView(padding: const EdgeInsets.all(14), children: [
        Card(
          child: ListTile(
            leading: const Icon(Icons.shield_rounded),
            title: const Text('Claude Lock'),
            subtitle: Text('Version $version · for Linux and Windows computers'),
            trailing: TextButton(onPressed: onCheck, child: const Text('Check for updates')),
          ),
        ),
        const SizedBox(height: 8),
        Card(
          child: ListTile(
            leading: const Icon(Icons.code_rounded),
            title: const Text('Source and releases'),
            subtitle: const Text('github.com/$repo'),
            onTap: () => launchUrl(Uri.parse('https://github.com/$repo/releases'),
                mode: LaunchMode.externalApplication),
          ),
        ),
        const SizedBox(height: 16),
        const Padding(padding: EdgeInsets.only(left: 4, bottom: 8), child: Text('Paired computers')),
        for (final c in computers)
          Card(
            child: ListTile(
              leading: const Icon(Icons.computer_rounded),
              title: Text(c.name),
              subtitle: Text('${c.hosts.join(', ')} · port ${c.port}'),
              trailing: IconButton(
                tooltip: 'Forget this computer',
                icon: const Icon(Icons.delete_outline_rounded),
                onPressed: () => onRemove(c),
              ),
            ),
          ),
        if (computers.isEmpty) const Card(child: ListTile(title: Text('None yet'))),
      ]);
}
