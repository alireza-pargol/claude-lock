// The way out of this phone: its own VPN app, one of several computers, or neither.
import 'package:claude_lock/api.dart';
import 'package:claude_lock/model.dart';
import 'package:claude_lock/phone.dart';
import 'package:claude_lock/phone_checks.dart';
import 'package:claude_lock/through.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake.dart';
import 'fleet_test.dart' show named;
import 'screens_test.dart' show fonts, shoot, show;

Future<ComputerModel> start(String name, {String node = '', String? missing}) async {
  final c = named('id-$name', name);
  final api = FakeApi(null, c)
    ..tailscale = {
      'exit': true, 'offered': true, 'name': node, 'ip': '100.64.0.2',
      'steps': [for (final k in ['allow', 'phone']) {'key': k, 'title': 'Step $k', 'done': k != missing && k != 'phone'}],
    };
  final m = ComputerModel(c, api: api);
  await m.refresh();
  return m;
}

Finder way(String id) => find.byKey(ValueKey('way-$id'));
bool chosen(WidgetTester t, String id) => t.widget<ListTile>(way(id)).selected;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(fonts);
  setUp(() {
    rootBundle.clear();
    SharedPreferences.setMockInitialValues({});
    FakeChecks.opened.clear();
  });

  const apps = [VpnApp('Tailscale', tailscaleApp), VpnApp('Throne', 'throne'), VpnApp('Other', 'other')];
  Way goes({bool vpn = true, bool tailscale = true, bool all = true, String via = ''}) => (vpn: vpn, tailscale: tailscale, all: all, via: via);

  testWidgets('own VPN, a computer, none: each with one tap', (t) async {
    final desk = await start('desk', node: 'desk-node'), lap = await start('laptop', node: 'lap-node'), old = await start('old', node: 'old-node', missing: 'allow');
    expect(old.computer.node, '', reason: 'not allowed yet');
    Widget tab(Way w, [int k = 0]) => PhoneTab(
        key: ValueKey(k), api: desk.api, name: 'desk', models: [desk, lap, old], checks: FakeChecks(all: w.all, apps: apps, goes: w));
    await show(t, tab(goes(via: 'lap-node')), height: 2600);
    expect(chosen(t, 'id-laptop'), isTrue);
    expect(chosen(t, 'id-desk'), isFalse);
    expect(find.textContaining('Phone → Tailscale: Step allow'), findsOneWidget);
    await shoot(t, 'way');
    await t.tap(way('id-old'));
    await t.tap(way('id-laptop'));
    await t.pumpAndSettle();
    expect(FakeChecks.opened, isEmpty, reason: 'one cannot be chosen, the other is');
    await t.tap(way('id-desk'));
    await t.pumpAndSettle();
    await t.tap(way(':plain'));
    await t.pumpAndSettle();
    expect(FakeChecks.opened, ['exit:desk-node', 'exit:']);

    // the app is asked for once
    await t.tap(way(':vpn'));
    await t.pumpAndSettle();
    expect(find.text('Tailscale'), findsNothing);
    await t.tap(find.text('Throne').last);
    await t.pumpAndSettle();
    expect(FakeChecks.opened.last, 'own:throne');
    expect(find.text('✓ Through Throne'), findsOneWidget);
    await show(t, tab(goes(tailscale: false), 1), height: 2600);
    expect(chosen(t, ':vpn'), isTrue);
    expect(find.text('My own VPN · Throne'), findsOneWidget);
    await t.tap(find.byTooltip('Another VPN app'));
    await t.pumpAndSettle();
    await t.tap(find.text('Other'));
    await t.pumpAndSettle();
    expect(find.text('My own VPN · Other'), findsOneWidget);
    await show(t, tab(goes(all: false), 2), height: 2600);
    expect(chosen(t, ':plain'), isTrue);
    await t.tap(way(':vpn'));
    await t.pumpAndSettle();
    expect(FakeChecks.opened.last, 'own:other');
    expect(find.text('Connect in Other, then come back'), findsOneWidget);
  });

  testWidgets('own VPN on, the computer out of reach: nobody says the computer is the way out', (t) async {
    final c = named('x', 'desk');
    final api = FakeApi(null, c)..fails = ApiError('No answer');
    await show(t, PhoneTab(api: api, models: [ComputerModel(c, api: api)], checks: FakeChecks(all: true, apps: apps, error: 'x', goes: goes(tailscale: false))), height: 2600);
    expect(find.textContaining('The computer is gone'), findsNothing);
  });

  test('the way through a computer is known while it cannot be asked', () async {
    final m = await start('desk', node: 'desk-node');
    (m.api as FakeApi).fails = null;
    final kept = m.computer.toJson();
    expect(kept['node'], 'desk-node');
  });

  testWidgets('narrow phone with large text: nothing overflows', (t) async {
    final desk = await start('a computer with a long name', node: 'x');
    t.platformDispatcher.textScaleFactorTestValue = 2;
    await show(t, PhoneTab(api: desk.api, models: [desk], checks: FakeChecks(all: true, apps: apps, goes: goes())), width: 320, height: 9000);
    expect(t.takeException(), isNull);
    t.platformDispatcher.clearTextScaleFactorTestValue();
  });
}
