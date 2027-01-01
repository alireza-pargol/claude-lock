// Several computers: each keeps its own tasks and questions, and nothing goes to the wrong one.
import 'dart:convert';

import 'package:claude_lock/api.dart';
import 'package:claude_lock/fleet.dart';
import 'package:claude_lock/guard.dart';
import 'package:claude_lock/main.dart';
import 'package:claude_lock/model.dart';
import 'package:claude_lock/tasks.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake.dart';
import 'screens_test.dart' show fonts, shoot, show;

Computer named(String id, String name) =>
    Computer(deviceId: id, name: name, hosts: ['192.168.1.9'], port: 8743, token: 't', fingerprint: id, lastHost: '192.168.1.9');

Future<(ComputerModel, FakeApi)> start(String name, {List<Map> jobs = const [], List<Map> asks = const []}) async {
  final c = named('id-$name', name);
  final api = FakeApi(controlled(asks)..['tasks'] = {'running': 0, 'waiting': 0, 'paused': false}..['prompts'] = <Map>[], c)
    ..line = {'paused': false, 'at_once': 2, 'tasks': jobs};
  final m = ComputerModel(c, api: api)..several = true;
  await m.refresh(all: true);
  return (m, api);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(fonts);
  setUp(() {
    rootBundle.clear();
    SharedPreferences.setMockInitialValues({});
    Guard.instance = FakeGuard();
  });

  testWidgets('each computer with its own tasks; the filter goes over all of them', (t) async {
    final (desk, _) = await start('desk', jobs: [
      job('1', 'running', more: {'title': 'Desk works'}),
      job('2', 'done', more: {'title': 'Desk is done'}),
      // one that asks has a question too: said once
      job('3', 'asks', more: {'title': 'Desk asks', 'session': 's3'}),
    ], asks: [ask('a3', 'approval', session: 's3', more: {'title': 'Remove the build'})]);
    final (lap, _) = await start('laptop', jobs: [job('4', 'waiting', more: {'title': 'Laptop waits'})], asks: [question()]);
    final opened = <ComputerModel>[];
    await show(t, FleetScreen([desk, lap], onOpen: opened.add), height: 1400);
    await shoot(t, 'fleet');
    for (final s in ['desk', 'laptop', 'Desk works', 'Desk is done', 'Laptop waits', 'Needs you 2', 'Working 1', 'In line 1', 'Finished 1']) {
      expect(find.text(s), findsOneWidget, reason: s);
    }
    expect(find.text('Remove the build'), findsNothing);
    expect(needsYou([desk, lap]), 2);
    await t.tap(find.text('In line 1'));
    await t.pumpAndSettle();
    expect(find.text('Laptop waits'), findsOneWidget);
    expect(find.text('Desk works'), findsNothing);
    expect(find.text('Nothing here'), findsOneWidget);
    await t.tap(find.text('Open').last);
    expect(opened, [lap]);
  });

  testWidgets('a task goes to the computer it was given to', (t) async {
    final (desk, a) = await start('desk');
    final (lap, b) = await start('laptop');
    await show(t, FleetScreen([desk, lap], onOpen: (_) {}), height: 1400);
    await t.tap(find.byTooltip('Task for laptop'));
    await t.pumpAndSettle();
    expect(find.text('Projects on laptop'), findsOneWidget);
    await t.tap(find.text('shop'));
    await t.pumpAndSettle();
    expect(find.textContaining('on laptop · '), findsOneWidget);
    await t.enterText(find.byType(TextField).last, 'Fix it');
    await t.pumpAndSettle();
    await t.tap(find.text('Give the task'));
    await t.pumpAndSettle();
    expect(b.done.single.$1, 'task-new');
    expect(a.done, isEmpty);
    expect(find.text('All computers'), findsOneWidget);
  });

  testWidgets('one is away: it says so, the other goes on', (t) async {
    final (desk, _) = await start('desk', jobs: [job('1', 'running', more: {'title': 'Desk works'})]);
    final c = named('x', 'laptop');
    final away = ComputerModel(c, api: FakeApi(null, c)..fails = ApiError('No answer'))..several = true;
    await away.refresh();
    await show(t, FleetScreen([desk, away], onOpen: (_) {}), height: 1400);
    expect(find.text('Not connected'), findsNWidgets(2), reason: 'below the name and as the row');
    expect(find.text('Desk works'), findsOneWidget);
    expect(find.byTooltip('Task for laptop'), findsNothing);
    expect(away.level, 'off');
  });

  test('the ones not on screen are asked for their state only', () async {
    final c = named('x', 'laptop');
    final m = ComputerModel(c, api: FakeApi(null, c))..front = false;
    await m.refresh();
    expect(m.st, isNotNull);
    expect(m.hist, isNull);
    m.front = true;
    await m.refresh();
    expect(m.hist, isNotNull);
  });

  testWidgets('a task says where it runs', (t) async {
    final (lap, _) = await start('laptop', jobs: [job('1', 'running')]);
    await show(t, TaskScreen(lap, 'task-1'), height: 1400);
    expect(find.textContaining('on laptop'), findsOneWidget);
  });

  testWidgets('the app with two: switch, see all, rename', (t) async {
    final two = [named('d1', 'desk'), named('d2', 'laptop')];
    SharedPreferences.setMockInitialValues({'computers': jsonEncode([for (final c in two) c.toJson()])});
    FlutterSecureStorage.setMockInitialValues({'token-d1': 't', 'token-d2': 't'});
    PackageInfo.setMockInitialValues(appName: 'Claude Lock', packageName: 'x', version: '1.3.0', buildNumber: '1', buildSignature: '');
    t.view.physicalSize = const Size(400, 900);
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    await t.pumpWidget(const ClaudeLockApp());
    await t.pumpAndSettle();
    expect(find.text('desk'), findsOneWidget);
    await t.tap(find.text('desk'));
    await t.pumpAndSettle();
    await t.tap(find.text('laptop').last);
    await t.pumpAndSettle();
    expect(find.text('laptop'), findsOneWidget);
    await t.tap(find.byTooltip('All computers'));
    await t.pumpAndSettle();
    expect(find.text('desk'), findsOneWidget);
    await t.tap(find.text('Open').first);
    await t.pumpAndSettle();
    expect(find.text('All computers'), findsNothing);
    expect(find.text('desk'), findsOneWidget);
    await t.tap(find.text('More'));
    await t.pumpAndSettle();
    await t.tap(find.byTooltip('Rename').last);
    await t.pumpAndSettle();
    await t.enterText(find.byType(TextField), 'Old laptop');
    await t.tap(find.text('Save'));
    await t.pumpAndSettle();
    expect(find.text('Old laptop'), findsOneWidget);
    expect((await SharedPreferences.getInstance()).getString('computers'), contains('Old laptop'));
    await t.pumpWidget(const SizedBox()); // ends the polling
  });

  testWidgets('narrow phone with large text: nothing overflows', (t) async {
    final (desk, _) = await start('a computer with a long name', jobs: [for (final s in ['running', 'asks', 'waiting', 'done']) job(s, s)], asks: [question()]);
    final (lap, _) = await start('laptop');
    t.platformDispatcher.textScaleFactorTestValue = 2;
    await show(t, FleetScreen([desk, lap], onOpen: (_) {}), width: 320, height: 6000);
    expect(t.takeException(), isNull);
    t.platformDispatcher.clearTextScaleFactorTestValue();
  });
}
