import 'dart:io';
import 'dart:ui' as ui;

import 'package:claude_lock/api.dart';
import 'package:claude_lock/background.dart';
import 'package:claude_lock/control.dart';
import 'package:claude_lock/main.dart';
import 'package:claude_lock/model.dart';
import 'package:claude_lock/overview.dart';
import 'package:claude_lock/phone.dart';
import 'package:claude_lock/through.dart';
import 'package:claude_lock/phone_checks.dart';
import 'package:claude_lock/sessions.dart';
import 'package:claude_lock/widgets.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake.dart';

final _shot = GlobalKey();

/// SHOTS=folder flutter test: also writes every screen as a picture.
final _shots = Platform.environment['SHOTS'];

/// The real fonts, from the Flutter that runs this: the default test font is twice as wide, so the
/// layout would not be the one people see.
Future<void> fonts() async {
  final dir = '${Platform.resolvedExecutable.split('/artifacts/').first}/artifacts/material_fonts';
  Future<ByteData> f(String n) async => ByteData.sublistView(await File('$dir/$n').readAsBytes());
  await (FontLoader('Roboto')..addFont(f('Roboto-Regular.ttf'))..addFont(f('Roboto-Medium.ttf'))..addFont(f('Roboto-Bold.ttf'))).load();
  final mono = File('/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf'); // only for the pictures
  if (_shots != null && mono.existsSync()) {
    await (FontLoader('monospace')..addFont(mono.readAsBytes().then(ByteData.sublistView))).load();
  }
  await (FontLoader('MaterialIcons')..addFont(f('MaterialIcons-Regular.otf'))).load();
}

Future<void> shoot(WidgetTester t, String name) async {
  if (_shots == null) return;
  await t.runAsync(() async {
    final b = _shot.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final img = await b.toImage(pixelRatio: 1);
    final png = await img.toByteData(format: ui.ImageByteFormat.png);
    await File('$_shots/$name.png').writeAsBytes(png!.buffer.asUint8List());
  });
}

Future<void> show(WidgetTester t, Widget w, {double height = 3200, double width = 400, Brightness b = Brightness.light}) async {
  t.view.physicalSize = Size(width, height);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  await t.pumpWidget(RepaintBoundary(
      key: _shot,
      child: MaterialApp(debugShowCheckedModeBanner: false, theme: ClaudeLockApp.theme(b), home: Scaffold(body: w))));
  await t.pumpAndSettle();
}

Future<(ComputerModel, FakeApi)> open([Map<String, dynamic>? s]) async {
  final api = FakeApi(s);
  final m = ComputerModel(computer, api: api);
  await m.refresh(all: true);
  return (m, api);
}

Widget live(ComputerModel m, Widget Function(ComputerModel) f) => ListenableBuilder(listenable: m, builder: (_, __) => f(m));

Finder row(String title) => find.ancestor(of: find.text(title), matching: find.byType(ListTile)).first;
Finder toggle(String title) => find.descendant(of: find.ancestor(of: find.text(title), matching: find.byType(SwitchListTile)), matching: find.byType(Switch));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(fonts);

  setUp(rootBundle.clear); // an answer cached by one test never arrives in the next

  testWidgets('overview: all good, an approval is answered', (t) async {
    final (m, api) = await open();
    await show(t, live(m, (m) => Overview(m, onSessions: () {})));
    expect(find.text('Locked & live'), findsOneWidget);
    expect(find.text('8 of 8 good'), findsOneWidget);
    await shoot(t, 'overview');
    expect(find.text('12.7M new, 244.5M read from the cache'), findsOneWidget);
    await t.tap(find.text('Mon'));
    await t.pumpAndSettle();
    expect(find.text('5.2M'), findsOneWidget, reason: 'a tap on a day shows its number');
    await t.tap(find.text('Approve'));
    await t.pumpAndSettle();
    expect(api.done.single.$1, 'approve');
    expect(api.done.single.$2, {'id': 'p1', 'yes': true});
  });

  testWidgets('overview: what is broken comes with its repair', (t) async {
    final s = status()
      ..remove('connect') // an older computer: its lock action does not start Throne
      ..['lock'] = 'partial'
      ..['hosts'] = false
      ..['killswitch'] = false
      ..['throne_running'] = false
      ..['health'] = {'level': 'warn', 'title': 'Partly locked', 'detail': 'Missing: hosts block.'};
    final (m, api) = await open(s);
    await show(t, live(m, (m) => Overview(m, onSessions: () {})), b: Brightness.dark);
    expect(find.text('Missing: hosts block'), findsOneWidget);
    expect(find.textContaining('Token use'), findsNothing, reason: 'an older computer does not count them');
    await shoot(t, 'overview-broken');
    await t.tap(find.text('Repair'));
    await t.pumpAndSettle();
    await t.tap(find.descendant(of: row('Kernel kill-switch'), matching: find.text('Turn on')));
    await t.pumpAndSettle();
    await t.tap(find.text('Start')); // asks first
    await t.pumpAndSettle();
    await t.tap(find.text('Cancel'));
    await t.pumpAndSettle();
    expect([for (final d in api.done) '${d.$1} ${d.$2}'], ['lock {on: true}', 'killswitch {on: true}']);
  });

  testWidgets('overview: one button connects, whatever is missing', (t) async {
    final s = status()
      ..['connect'] = 'Connect'
      ..['throne_running'] = false
      ..['proxy'] = {'ok': false, 'ms': null, 'error': 'proxy refused'}
      ..['health'] = {'level': 'bad', 'title': 'Not connected', 'detail': 'Throne is not running. Connect starts it.'};
    final (m, api) = await open(s);
    await show(t, live(m, (m) => Overview(m, onSessions: () {})));
    await shoot(t, 'overview-connect');
    await t.tap(find.widgetWithText(HeroButton, 'Connect'));
    await t.pumpAndSettle();
    await t.tap(find.text('Start')); // nothing runs, so nothing to ask about
    await t.pumpAndSettle();
    expect([for (final d in api.done) '${d.$1} ${d.$2}'], ['lock {on: true}', 'lock {on: true}']);
  });

  testWidgets('overview: the first start picks a profile, then connects', (t) async {
    final s = status()
      ..['connect'] = 'Choose a profile'
      ..['lock'] = 'off'
      ..['profile'] = null;
    final (m, api) = await open(s);
    await show(t, live(m, (m) => Overview(m, onSessions: () {})));
    await t.tap(find.widgetWithText(HeroButton, 'Choose a profile'));
    await t.pumpAndSettle();
    await t.tap(find.text('Oslo'));
    await t.pumpAndSettle();
    expect([for (final d in api.done) '${d.$1} ${d.$2}'], ['profile {id: 4}', 'lock {on: true}']);
  });

  testWidgets('overview: the button also works with an older computer, and hides when all is well', (t) async {
    final (m, _) = await open(status()..remove('connect'));
    expect(m.connectLabel, '');
    m.st!['lock'] = 'off';
    expect(m.connectLabel, 'Connect');
  });

  testWidgets('while the app is closed: watching, and what Android still needs for it', (t) async {
    final b = FakeBackground();
    await show(t, ListView(padding: const EdgeInsets.all(14), children: [BackgroundSection(background: b)]), height: 700);
    expect(find.text('Battery saving may delay them'), findsNothing, reason: 'only matters while it watches');
    b.refuse = true;
    await t.tap(find.text('Watch in the background'));
    await t.pumpAndSettle();
    expect(find.textContaining('Android blocks notifications'), findsOneWidget);
    expect(t.widget<SwitchListTile>(find.byType(SwitchListTile)).value, false);
    expect(find.text('Notifications are off'), findsOneWidget);
    b.refuse = false;
    await t.tap(find.text('Watch in the background'));
    await t.pumpAndSettle();
    expect(t.widget<SwitchListTile>(find.byType(SwitchListTile)).value, true);
    await shoot(t, 'background');
    for (final what in ['Battery saving may delay them', 'Home screen widget', 'Quick Settings button']) {
      await t.tap(find.descendant(of: row(what), matching: find.byType(FilledButton)));
    }
    expect(b.opened, ['battery', 'widget', 'tile']);
  });

  testWidgets('this phone: VPN off, one button opens the VPN app', (t) async {
    FakeChecks.opened.clear();
    await show(t, const PhoneTab(checks: FakeChecks(vpn: false, apps: [VpnApp('v2rayNG', 'a.b'), VpnApp('Hiddify', 'c.d')])), height: 1500);
    await shoot(t, 'phone-vpn-off');
    await t.tap(find.text('Open my VPN app'));
    await t.pumpAndSettle();
    await t.tap(find.text('Hiddify'));
    await t.pumpAndSettle();
    await show(t, const PhoneTab(key: ValueKey(2), checks: FakeChecks(vpn: false)), height: 1500);
    await t.tap(find.text('Open my VPN app'));
    await t.pumpAndSettle();
    expect(FakeChecks.opened, ['c.d', 'settings']);
    await show(t, const PhoneTab(key: ValueKey(3), checks: FakeChecks()), height: 1500);
    expect(find.text('Open my VPN app'), findsNothing);
  });

  testWidgets('this phone: through the computer, step by step', (t) async {
    const app = [VpnApp('Tailscale', tailscaleApp)];
    Map tail({String? missing, bool exit = true, String name = 'desk'}) => {
          'installed': true, 'state': 'on', 'ip': '100.64.0.2', 'name': name, 'exit': exit, 'offered': true, 'ready': missing == null, 'busy': '',
          'steps': [
            for (final k in ['install', 'login', if (exit) ...['allow', 'tun'], 'phone']) {'key': k, 'title': 'Step $k', 'done': k != missing, 'text': ''},
          ],
        };
    var n = 0;
    Future<void> look(Map? says, FakeChecks c, {String exitIp = '203.0.113.9', ApiError? fails, bool down = false}) {
      final api = FakeApi()..tailscale = says..fails = fails;
      return show(t, PhoneTab(key: ValueKey(n++), api: api, name: 'desk', checks: c, computerIp: exitIp, routeDown: down), height: 2400);
    }

    await look(null, const FakeChecks());
    expect(find.textContaining('Update Claude Lock on the computer first'), findsOneWidget);
    await look(tail(missing: 'allow'), const FakeChecks(all: false, apps: app));
    expect(find.textContaining('Phone → Tailscale: Step allow'), findsOneWidget);
    expect(find.textContaining('Exit node → this computer'), findsOneWidget);
    expect(find.text('On your own internet'), findsOneWidget, reason: 'reached, so nothing is broken');
    expect(find.text('Go through desk'), findsNothing, reason: 'a step at the computer is still open');
    await shoot(t, 'phone-through-open');
    await look(tail(), const FakeChecks(all: true, apps: app));
    expect(find.textContaining('like on the computer'), findsOneWidget);
    expect(find.text('Claude route OK'), findsOneWidget);
    await shoot(t, 'phone-through-ready');
    FakeChecks.opened.clear();
    await t.tap(find.text('Open Tailscale'));
    await t.pumpAndSettle();
    expect(FakeChecks.opened, [tailscaleApp]);
    await t.tap(find.text('Use my own internet'));
    await t.pumpAndSettle();
    expect(FakeChecks.opened.last, 'exit:');
    expect(find.textContaining('The computer is still connected'), findsOneWidget);
    await look(tail(), const FakeChecks(all: false, apps: app));
    await t.tap(find.text('Go through the computer'));
    await t.pumpAndSettle();
    expect(FakeChecks.opened.last, 'exit:desk');
    // that was wished for: no alarm, and it says what works and what does not
    await look(tail(), const FakeChecks(all: false, apps: app, country: 'IR'));
    expect(find.text('Wrong country'), findsNothing);
    expect(find.textContaining('desk is connected'), findsOneWidget);
    expect(find.textContaining('it would leave from IR, a blocked region'), findsOneWidget);
    await shoot(t, 'phone-own-internet');
    await t.tap(find.text('Go through desk'));
    await t.pumpAndSettle();
    expect(FakeChecks.opened.last, 'exit:desk');
    await look(null, const FakeChecks(all: false, apps: app, country: 'IR'), fails: ApiError('No answer'));
    expect(find.text('Wrong country'), findsOneWidget, reason: 'the computer is not reached either');
    await look(tail(name: 'stuck'), const FakeChecks(all: false, apps: app));
    await t.tap(find.text('Go through the computer'));
    await t.pumpAndSettle();
    expect(find.textContaining('Tailscale did not switch'), findsOneWidget);
    await t.pumpAndSettle(const Duration(seconds: 5));
    await look(tail(name: ''), const FakeChecks(all: false, apps: app));
    expect(find.text('Go through the computer'), findsNothing);
    for (final (says, down) in [(tail(missing: 'tun'), false), (tail(), true)]) {
      await look(says, const FakeChecks(all: true, apps: app, error: 'Connection refused'), down: down);
      expect(find.textContaining('does not take this phone along'), findsOneWidget);
    }
    await shoot(t, 'phone-through-unlocked');
    await look(tail(), const FakeChecks(all: true, apps: app), exitIp: '198.51.100.1');
    expect(find.textContaining('Is this computer the exit node?'), findsOneWidget);
    await look(tail(), const FakeChecks(all: true, apps: app, error: 'No address associated with hostname'));
    expect(find.textContaining('add Cloudflare'), findsOneWidget);
    await look(tail(exit: false), const FakeChecks(all: false, apps: app));
    expect(find.text('Only reaching it, for now'), findsOneWidget);
    await look(null, const FakeChecks(all: true, apps: app, error: 'No answer in time'), fails: ApiError('No answer'));
    expect(find.textContaining('The computer is gone'), findsOneWidget);
    expect(find.text('Use my own internet'), findsOneWidget);
    await shoot(t, 'phone-through-gone');
  });

  testWidgets('sessions: one or all, never by accident', (t) async {
    final (m, api) = await open();
    await show(t, live(m, SessionsScreen.new), height: 1000);
    await t.tap(find.text('Kill all'));
    await t.pumpAndSettle();
    await t.tap(find.text('Cancel'));
    await t.pumpAndSettle();
    expect(api.done, isEmpty);
    await t.tap(find.text('Fix the checkout'));
    await t.pumpAndSettle();
    await shoot(t, 'sessions');
    await t.tap(find.text('Freeze'));
    await t.pumpAndSettle();
    await t.tap(find.text('Resume'));
    await t.pumpAndSettle();
    expect([for (final d in api.done) '${d.$1} ${d.$2}'], ['freeze {pid: 11}', 'resume {id: s9}']);
  });

  testWidgets('control: every switch asks the computer for the right thing', (t) async {
    final (m, api) = await open();
    await show(t, live(m, ControlScreen.new));
    await shoot(t, 'control');
    Future<void> flip(String title, [String? yes]) async {
      await t.tap(toggle(title));
      await t.pumpAndSettle();
      if (yes != null) {
        await t.tap(find.text(yes));
        await t.pumpAndSettle();
      }
    }

    Future<void> choose(String title, String option) async {
      await t.tap(find.text(title).last);
      await t.pumpAndSettle();
      await t.tap(find.text(option).last);
      await t.pumpAndSettle();
    }

    await flip('Claude lock', 'Turn off');
    await flip('Wi-Fi only', 'Lock to Wi-Fi');
    await flip('Kernel kill-switch', 'Turn off');
    await flip('Auto-resume');
    await flip('Connect automatically');
    await choose('Send it at', '07:00');
    await t.tap(find.text('Suggest'));
    await t.pumpAndSettle();
    await choose('Action', 'Kill, then reopen');
    await choose('Kill after frozen for', '30 min');
    await t.tap(find.byTooltip('Add a backup profile'));
    await t.pumpAndSettle();
    await t.enterText(find.byType(TextField), 'osl');
    await t.pumpAndSettle();
    await t.tap(find.text('Oslo'));
    await t.pumpAndSettle();
    await t.tap(find.byTooltip('Remove').first);
    await t.pumpAndSettle();
    await t.tap(toggle('Token saver').first);
    await t.pumpAndSettle();
    await t.tap(find.byTooltip('Forget this rule').last);
    await t.pumpAndSettle();
    await flip('Answer /cl commands');
    await t.tap(find.byTooltip('Remove this phone'));
    await t.pumpAndSettle();
    await t.tap(find.text('Remove'));
    await t.pumpAndSettle();
    expect([for (final d in api.done) '${d.$1} ${d.$2}'], [
      'lock {on: false}',
      'link {kind: wifi}',
      'killswitch {on: false}',
      'option {auto_resume: false}',
      'option {auto_connect: false}',
      'option {daily_report_hour: 7}',
      'backups-auto {}',
      'option {on_drop: kill}',
      'option {freeze_max: 1800}',
      'option {failover_profiles: [3, 4]}',
      'option {failover_profiles: []}',
      'tokens {on: false}',
      'learn {forget: r2}',
      'telegram {listen: true}',
      'unpair {id: dev2}',
    ]);
  });

  testWidgets('control: learning says what it reads before it is turned on', (t) async {
    final s = status();
    (s['learn'] as Map)['enabled'] = false;
    final (m, api) = await open(s);
    await show(t, live(m, ControlScreen.new));
    await t.tap(toggle('Learning').first);
    await t.pumpAndSettle();
    expect(find.textContaining('Haiku'), findsOneWidget);
    expect(api.done, isEmpty);
    await t.tap(find.text('Turn on').last);
    await t.pumpAndSettle();
    expect(api.done.single.$2, {'on': true});
  });

  testWidgets('control: a refusal is shown and the switch goes back', (t) async {
    final (m, api) = await open();
    await show(t, live(m, ControlScreen.new));
    api.fails = ApiError('This needs your sudo password on the computer');
    await t.tap(toggle('Auto-resume'));
    await t.pumpAndSettle();
    expect(find.textContaining('sudo password on the computer'), findsOneWidget);
    expect(t.widget<Switch>(toggle('Auto-resume')).value, isTrue);
    expect(m.busy, isNull);
  });

  testWidgets('control: an older computer still works, and says to update it', (t) async {
    final s = status()..removeWhere((k, _) => const ['settings', 'version', 'platform', 'ks_label', 'tokens', 'learn', 'device'].contains(k));
    final (m, _) = await open(s);
    await show(t, live(m, ControlScreen.new), height: 1400);
    expect(find.text('Update Claude Lock on the computer'), findsOneWidget);
    expect(find.text('Claude lock'), findsOneWidget);
    expect(find.text('Telegram'), findsNothing);
  });

  testWidgets('telegram: find the chat, save', (t) async {
    final (m, api) = await open();
    await show(t, TelegramSetup(m), height: 800);
    await t.enterText(find.byType(TextField).first, '1:abc');
    await t.tap(find.text('Find'));
    await t.pumpAndSettle();
    expect(find.text('42, 77'), findsOneWidget);
    await shoot(t, 'telegram');
    await t.tap(find.text('3. Check and save'));
    await t.pumpAndSettle();
    expect(api.done.last.$2, {'token': '1:abc', 'chats': ['42', '77']});
  });

  testWidgets('this phone: each step of the guide has its check', (t) async {
    await show(t, const PhoneTab(checks: FakeChecks(), computerExit: 'DE'), height: 1500);
    expect(find.text('Claude route OK'), findsOneWidget);
    expect(find.text('same as the computer'), findsOneWidget);
    await t.tap(find.text('Check VPN'));
    await t.tap(find.text('Check routes'));
    await t.pumpAndSettle();
    expect(find.text('DE · 203.0.113.9'), findsNWidgets(4));
    expect(find.text('No answer: No answer in time'), findsOneWidget);
    await t.tap(find.text('Test it'));
    await t.pumpAndSettle();
    await t.tap(find.text('Test'));
    await t.pumpAndSettle();
    expect(find.textContaining('the kill-switch works'), findsOneWidget);
    await shoot(t, 'phone');
  });

  testWidgets('this phone: a leak and a blocked country are not called fine', (t) async {
    await show(t, const PhoneTab(checks: FakeChecks(country: 'IR', result: Leak.leaks)), height: 1500);
    expect(find.text('Wrong country'), findsOneWidget);
    await t.tap(find.text('Test it'));
    await t.pumpAndSettle();
    await t.tap(find.text('Test'));
    await t.pumpAndSettle();
    expect(find.textContaining('still reached the internet'), findsOneWidget);
    await show(t, const PhoneTab(key: ValueKey(2), checks: FakeChecks(vpn: false)), height: 1500);
    expect(find.text('VPN is off'), findsOneWidget);
  });

  testWidgets('connection check names the address that answers', (t) async {
    await show(t, ConnectionCheck(FakeApi()), height: 500);
    await t.tap(find.text('Check'));
    await t.pumpAndSettle();
    expect(find.text('No answer'), findsOneWidget);
    expect(find.text('Answers · 31 ms'), findsOneWidget);
    await shoot(t, 'connection');
  });

  testWidgets('the app opens without a computer, and every tab works', (t) async {
    SharedPreferences.setMockInitialValues({});
    FlutterSecureStorage.setMockInitialValues({});
    PackageInfo.setMockInitialValues(appName: 'Claude Lock', packageName: 'x', version: '1.3.0', buildNumber: '1', buildSignature: '');
    t.view.physicalSize = const Size(400, 900);
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    await t.pumpWidget(const ClaudeLockApp());
    await t.pumpAndSettle();
    expect(find.text('Pair with a computer'), findsOneWidget);
    for (final tab in ['Sessions', 'Control']) {
      await t.tap(find.text(tab));
      await t.pumpAndSettle();
      expect(find.text('Pair with a computer'), findsOneWidget);
    }
    await t.tap(find.text('More'));
    await t.pumpAndSettle();
    expect(find.text('Version 1.3.0'), findsOneWidget);
    expect(find.text('None yet'), findsOneWidget);
  });

  testWidgets('narrow phone with large text: nothing overflows', (t) async {
    final (m, _) = await open();
    for (final w in [live(m, (m) => Overview(m, onSessions: () {})), live(m, SessionsScreen.new), live(m, ControlScreen.new), const PhoneTab(checks: FakeChecks())]) {
      t.platformDispatcher.textScaleFactorTestValue = 2;
      await show(t, w, width: 320, height: 9000);
      expect(t.takeException(), isNull, reason: '$w');
    }
    t.platformDispatcher.clearTextScaleFactorTestValue();
  });
}
