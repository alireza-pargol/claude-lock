// What Android does while the app is closed: alerts, the widget and the Quick Settings button.
// The work itself is in Kotlin (WatchService.kt); this hands it the paired computers and switches it.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api.dart';
import 'widgets.dart';

class Background {
  const Background();
  static const _native = MethodChannel('claudelock/background');

  bool get supported => Platform.isAndroid;

  /// [first] is the computer the widget and the button show.
  Future<void> computers(List<Computer> all, Computer? first) async {
    if (!supported) return;
    final l = [if (first != null) first, ...all.where((c) => c != first)];
    await _native.invokeMethod('computers', jsonEncode([for (final c in l) {...c.toJson(), 'token': c.token}]));
  }

  /// watching, notifications, battery (may run unrestricted), widget and tile (can be added from here).
  Future<Map<String, bool>> state() async => await _native.invokeMapMethod<String, bool>('state') ?? const {};
  Future<Map<String, bool>> watch(bool on) async => await _native.invokeMapMethod<String, bool>('watch', on) ?? const {};

  /// The notification that opened the app: {computer, session}, once.
  Future<Map<String, String>?> tapped() async {
    if (!supported) return null;
    try {
      return await _native.invokeMapMethod<String, String>('tapped');
    } on MissingPluginException {
      return null;
    }
  }

  /// Opens Android's own screen or question: notifications, battery, widget, tile.
  Future<void> open(String what) => _native.invokeMethod(what);
}

class BackgroundSection extends StatefulWidget {
  const BackgroundSection({super.key, this.background = const Background()});
  final Background background;
  @override
  State<BackgroundSection> createState() => _BackgroundSectionState();
}

class _BackgroundSectionState extends State<BackgroundSection> with WidgetsBindingObserver {
  Map<String, bool>? st;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _look();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Back from one of Android's screens.
  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.resumed) _look();
  }

  Future<void> _look() async {
    final s = await widget.background.state();
    if (mounted) setState(() => st = s);
  }

  Future<void> _watch(bool on) async {
    final s = await widget.background.watch(on);
    if (!mounted) return;
    setState(() => st = s);
    if (on && s['watching'] != true) say(context, '✗ Android blocks notifications from this app: allow them first');
  }

  @override
  Widget build(BuildContext context) {
    final s = st;
    if (s == null) return const SizedBox();
    final on = s['watching'] == true;
    Widget row(IconData icon, String title, String sub, String label, String what) => ListTile(
          leading: Icon(icon),
          title: Text(title),
          subtitle: Text(sub),
          trailing: FilledButton.tonal(onPressed: () => widget.background.open(what), child: Text(label)),
        );
    return Section(help: 'background', title: 'While the app is closed', children: [
      Toggle(Icons.notifications_active_rounded, 'Watch in the background',
          'A notification when the route drops or comes back, when a session waits for you, and when what you asked for is done', on, _watch),
      if (s['notifications'] == false)
        row(Icons.notifications_off_rounded, 'Notifications are off', 'Android does not let this app show any', 'Allow', 'notifications'),
      if (on && s['battery'] == false)
        row(Icons.battery_alert_rounded, 'Battery saving may delay them', 'Let the app run unrestricted to hear at once', 'Allow', 'battery'),
      if (s['widget'] == true)
        row(Icons.widgets_rounded, 'Home screen widget', 'The state of the lock, and Connect', 'Add', 'widget'),
      if (s['tile'] == true)
        row(Icons.toggle_on_rounded, 'Quick Settings button', 'The same, one swipe away', 'Add', 'tile')
      else
        const ListTile(
            leading: Icon(Icons.toggle_on_rounded),
            title: Text('Quick Settings button'),
            subtitle: Text('Swipe down twice, tap the pencil and drag Claude Lock up')),
    ]);
  }
}
