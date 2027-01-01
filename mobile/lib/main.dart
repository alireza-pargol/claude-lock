import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:url_launcher/url_launcher.dart';

import 'api.dart';
import 'background.dart';
import 'control.dart';
import 'fleet.dart';
import 'guard.dart';
import 'help.dart';
import 'model.dart';
import 'overview.dart';
import 'pair.dart';
import 'phone.dart';
import 'session.dart';
import 'sessions.dart';
import 'store.dart';
import 'widgets.dart';

const repo = 'alireza-pargol/claude-lock';

void main() => runApp(const ClaudeLockApp());

class ClaudeLockApp extends StatelessWidget {
  const ClaudeLockApp({super.key});

  static ThemeData theme(Brightness b) => ThemeData(
        useMaterial3: true,
        colorSchemeSeed: const Color(0xFFD97757),
        brightness: b,
        cardTheme: const CardThemeData(elevation: 0),
      );

  @override
  Widget build(BuildContext context) {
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

class _HomeState extends State<Home> with WidgetsBindingObserver {
  List<Computer> computers = [];
  int current = 0;
  int tab = 0;
  bool loaded = false;
  String version = '';
  Map<String, dynamic>? update; // newer GitHub release, if any
  List<ComputerModel> models = []; // one for each of them, in the same order
  ComputerModel? get model => models.isEmpty ? null : models[current]; // the computer on screen

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    Store.load().then((l) {
      if (!mounted) return;
      computers = l;
      loaded = true;
      _open(0);
      _fromNotification();
    });
    PackageInfo.fromPlatform().then((p) {
      setState(() => version = p.version);
      _checkUpdate();
    });
  }

  void _open(int i) {
    final old = models;
    models = [for (final c in computers) old.where((m) => m.computer == c).firstOrNull ?? ComputerModel(c, onSaved: _save)];
    current = computers.isEmpty ? 0 : i.clamp(0, computers.length - 1);
    for (final (n, m) in models.indexed) {
      m
        ..front = n == current
        ..several = models.length > 1
        ..start();
    }
    // after the screens let go of them
    WidgetsBinding.instance.addPostFrameCallback((_) => old.where((m) => !models.contains(m)).forEach((m) => m.dispose()));
    _handOver();
    setState(() {});
  }

  Future<void> _save() async {
    await Store.save(computers);
    _handOver();
  }

  /// The widget, the Quick Settings button and the background watch work without this app running.
  void _handOver() => const Background().computers(computers, model?.computer).ignore();

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    for (final m in models) {
      s == AppLifecycleState.resumed ? m.start() : m.stop(); // poll only while the app is on screen
    }
    if (s == AppLifecycleState.paused) _left = DateTime.now();
    if (s != AppLifecycleState.resumed) return;
    // a glance at another app is nothing; the fingerprint dialog itself also takes the app off the screen
    if (_left != null && DateTime.now().difference(_left!) > const Duration(minutes: 1)) Guard.instance.lock();
    _left = null;
    _fromNotification();
  }

  DateTime? _left;

  /// A tap on "… has a question" opens that session, one on "No internet" the way out of this phone.
  Future<void> _fromNotification() async {
    if (!loaded) return;
    final t = await const Background().tapped();
    if (t == null || !mounted) return;
    final i = computers.indexWhere((c) => c.deviceId == t['computer']);
    if (i < 0) return;
    if (i != current) _open(i);
    final id = t['session'] ?? '';
    setState(() => tab = id == ':phone' ? 3 : 1); // see THIS_PHONE in Status.kt
    Navigator.popUntil(context, (r) => r.isFirst);
    if (id == ':phone') return;
    if (id.isNotEmpty) await SessionScreen.open(context, model!, id);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    for (final m in models) {
      m.dispose();
    }
    super.dispose();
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
    // the same computer paired again: its certificate says so, whatever its name or address is now
    for (final old in computers.where((x) => x.fingerprint == c.fingerprint).toList()) {
      c.name = old.name; // you may have given it one
      await Store.remove(computers, old);
    }
    computers.add(c);
    await Store.save(computers);
    tab = 0;
    _open(computers.length - 1);
  }

  Future<void> _remove(Computer c) async {
    if (!await confirm(context, 'Forget ${c.name}?',
        body: 'This phone is removed there too, if it can be reached now.', yes: 'Forget', danger: true)) {
      return;
    }
    final api = Api(c);
    try {
      await api.action('unpair', {'id': c.deviceId}).timeout(const Duration(seconds: 8));
    } catch (_) {
      // away from it: "Paired phones" on the computer still lists this one
    }
    api.close();
    await Store.remove(computers, c);
    if (mounted) _open(0);
  }

  Future<void> _rename(Computer c) async {
    final name = await showDialog<String>(context: context, builder: (_) => _Name(c.name));
    if (name == null || name.isEmpty || !mounted) return;
    setState(() => c.name = name);
    await _save();
  }

  void _fleet() => Navigator.push(
      context,
      MaterialPageRoute(
          builder: (_) => FleetScreen(models, onOpen: (m) {
                Navigator.pop(context);
                tab = 1;
                _open(models.indexOf(m));
              })));

  Widget _computer(Widget Function(ComputerModel) screen) {
    final m = model;
    if (m == null) return _Welcome(onPair: _pair);
    return ListenableBuilder(
      listenable: m,
      builder: (context, _) => m.st == null
          ? _Offline(m, onPair: _pair)
          : Column(children: [
              if (m.busy != null) const LinearProgressIndicator(minHeight: 3),
              if (m.error != null)
                MaterialBanner(
                  backgroundColor: Theme.of(context).colorScheme.errorContainer,
                  leading: const Icon(Icons.cloud_off_rounded),
                  content: Text(m.error!),
                  actions: [
                    m.unpaired
                        ? TextButton(onPressed: _pair, child: const Text('Pair again'))
                        : TextButton(onPressed: () => _connection(m), child: const Text('Check')),
                  ],
                ),
              Expanded(child: RefreshIndicator(onRefresh: () => m.refresh(all: true), child: screen(m))),
            ]),
    );
  }

  void _connection(ComputerModel m) => Navigator.push(
      context,
      MaterialPageRoute(
          builder: (_) => Scaffold(
                appBar: AppBar(title: const Text('Connection')),
                body: ListView(padding: const EdgeInsets.all(14), children: [ConnectionCheck(m.api)]),
              )));

  int get _waiting => (model?.prompts.length ?? 0) + (model?.asks.length ?? 0);

  static const _titles = ['Claude Lock', 'Sessions', 'Control', 'This phone', 'More'];

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(
          title: tab < 3 && computers.length > 1
              ? DropdownButtonHideUnderline(
                  child: ListenableBuilder(
                    listenable: Listenable.merge(models),
                    builder: (context, _) => DropdownButton<int>(
                      value: current,
                      isExpanded: true,
                      items: [
                        for (final (i, m) in models.indexed) DropdownMenuItem(value: i, child: ComputerName(m)),
                      ],
                      onChanged: (i) => _open(i ?? 0),
                    ),
                  ),
                )
              : Text(tab == 0 ? model?.computer.name ?? _titles[0] : _titles[tab]),
          actions: [
            if (models.length > 1)
              ListenableBuilder(
                listenable: Listenable.merge(models),
                builder: (context, _) => IconButton(
                  tooltip: 'All computers',
                  onPressed: _fleet,
                  icon: Badge(isLabelVisible: needsYou(models) > 0, label: Text('${needsYou(models)}'), child: const Icon(Icons.devices_rounded)),
                ),
              ),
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
                    0 => _computer((m) => Overview(m, onSessions: () => setState(() => tab = 1))),
                    1 => _computer(SessionsScreen.new),
                    2 => _computer(ControlScreen.new),
                    3 => PhoneTab(
                        api: model?.api, models: models, name: model?.computer.name ?? 'the computer', computerExit: model?.exit?['country'] as String?, computerIp: model?.exit?['ip'] as String?,
                        routeDown: model?.health['level'] == 'bad'),
                    _ => _More(
                        version: version,
                        computers: computers,
                        model: model,
                        onPair: _pair,
                        onRemove: _remove,
                        onRename: _rename,
                        onConnection: model == null ? null : () => _connection(model!),
                        onCheck: () async {
                          await _checkUpdate();
                          if (context.mounted && update == null) say(context, 'No newer version found');
                        },
                      ),
                  },
          ),
        ]),
        bottomNavigationBar: ListenableBuilder(
          listenable: model ?? ValueNotifier(0),
          builder: (context, _) => NavigationBar(
            selectedIndex: tab,
            onDestinationSelected: (i) => setState(() => tab = i),
            destinations: [
              const NavigationDestination(icon: Icon(Icons.shield_rounded), label: 'Overview'),
              NavigationDestination(
                  icon: Badge(
                      isLabelVisible: _waiting > 0,
                      label: Text('$_waiting'),
                      child: const Icon(Icons.terminal_rounded)),
                  label: 'Sessions'),
              const NavigationDestination(icon: Icon(Icons.tune_rounded), label: 'Control'),
              const NavigationDestination(icon: Icon(Icons.smartphone_rounded), label: 'This phone'),
              const NavigationDestination(icon: Icon(Icons.more_horiz_rounded), label: 'More'),
            ],
          ),
        ),
      );
}

/// What this phone calls a computer. Nothing changes on the computer itself.
class _Name extends StatefulWidget {
  const _Name(this.now);
  final String now;
  @override
  State<_Name> createState() => _NameState();
}

class _NameState extends State<_Name> {
  late final text = TextEditingController(text: widget.now);

  @override
  void dispose() {
    text.dispose();
    super.dispose();
  }

  void _done() => Navigator.pop(context, text.text.trim());

  @override
  Widget build(BuildContext context) => AlertDialog(
        title: const Text('Name on this phone'),
        content: TextField(controller: text, autofocus: true, maxLength: 30, onSubmitted: (_) => _done()),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
          FilledButton(onPressed: _done, child: const Text('Save')),
        ],
      );
}

class _Offline extends StatelessWidget {
  const _Offline(this.m, {required this.onPair});
  final ComputerModel m;
  final VoidCallback onPair;
  @override
  Widget build(BuildContext context) => m.error == null
      ? const Center(child: CircularProgressIndicator())
      : ListView(padding: const EdgeInsets.fromLTRB(14, 8, 14, 32), children: [
          StatusHero(level: 'off', title: m.unpaired ? 'Not paired' : 'Not connected', detail: m.error!),
          const SizedBox(height: 14),
          Wrap(spacing: 8, children: [
            FilledButton.icon(
                onPressed: m.refresh, icon: const Icon(Icons.refresh_rounded), label: const Text('Try again')),
            if (m.unpaired)
              FilledButton.tonalIcon(
                  onPressed: onPair, icon: const Icon(Icons.qr_code_scanner_rounded), label: const Text('Pair again')),
          ]),
          ConnectionCheck(m.api),
        ]);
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
                'switch the lock and its settings, and get its status anywhere.',
                textAlign: TextAlign.center),
            const SizedBox(height: 24),
            FilledButton.icon(onPressed: onPair, icon: const Icon(Icons.qr_code_scanner_rounded),
                label: const Text('Pair with a computer')),
            const SizedBox(height: 8),
            TextButton.icon(onPressed: openGuide, icon: const Icon(Icons.menu_book_rounded), label: const Text('How to set it up')),
          ]),
        ),
      );
}

class _More extends StatelessWidget {
  const _More({
    required this.version,
    required this.computers,
    required this.model,
    required this.onPair,
    required this.onRemove,
    required this.onRename,
    required this.onConnection,
    required this.onCheck,
  });
  final String version;
  final List<Computer> computers;
  final ComputerModel? model;
  final VoidCallback onPair, onCheck;
  final Future<void> Function(Computer) onRemove, onRename;
  final VoidCallback? onConnection;

  @override
  Widget build(BuildContext context) => ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
        Section(
          help: 'computers',
          title: 'Computers',
          trailing: FilledButton.tonalIcon(
              onPressed: onPair, icon: const Icon(Icons.qr_code_scanner_rounded), label: const Text('Pair')),
          children: [
            for (final c in computers)
              ListTile(
                leading: const Icon(Icons.computer_rounded),
                title: Text(c.name),
                subtitle: Text([
                  c.lastHost ?? c.hosts.first,
                  if (model?.computer == c && model?.s['version'] != null)
                    '${model!.windows ? 'Windows' : 'Linux'} · version ${model!.s['version']}',
                ].join(' · ')),
                trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                  IconButton(tooltip: 'Rename', icon: const Icon(Icons.edit_outlined), onPressed: () => onRename(c)),
                  IconButton(
                    tooltip: 'Forget this computer',
                    icon: const Icon(Icons.delete_outline_rounded),
                    onPressed: () => onRemove(c),
                  ),
                ]),
              ),
            if (computers.isEmpty) const ListTile(title: Text('None yet')),
            if (onConnection != null)
              ListTile(
                leading: const Icon(Icons.network_check_rounded),
                title: const Text('Check the connection'),
                subtitle: const Text('Tries every address of the computer'),
                trailing: const Icon(Icons.chevron_right_rounded),
                onTap: onConnection,
              ),
          ],
        ),
        if (model?.controls ?? false) const GuardSection(),
        if (computers.isNotEmpty && const Background().supported) const BackgroundSection(),
        Section(title: 'About', children: [
          ListTile(
            leading: const Icon(Icons.shield_rounded),
            title: const Text('Claude Lock'),
            subtitle: Text('Version $version'),
            trailing: TextButton(onPressed: onCheck, child: const Text('Check for updates')),
          ),
          ListTile(
            leading: const Icon(Icons.menu_book_rounded),
            title: const Text('Guide'),
            subtitle: const Text('Quick start, how everything works, and what to do when it does not'),
            onTap: () => openGuide('README.md'),
          ),
          ListTile(
            leading: const Icon(Icons.code_rounded),
            title: const Text('Source and releases'),
            subtitle: const Text('github.com/$repo'),
            onTap: () =>
                launchUrl(Uri.parse('https://github.com/$repo/releases'), mode: LaunchMode.externalApplication),
          ),
        ]),
      ]);
}
