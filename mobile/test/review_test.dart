// Judging tasks, and the smart route: only what was looked at is merged, and nothing is switched without a question.
import 'package:claude_lock/api.dart';
import 'package:claude_lock/control.dart';
import 'package:claude_lock/fleet.dart';
import 'package:claude_lock/guard.dart';
import 'package:claude_lock/model.dart';
import 'package:claude_lock/overview.dart';
import 'package:claude_lock/review.dart';
import 'package:claude_lock/route.dart';
import 'package:claude_lock/sessions.dart';
import 'package:claude_lock/tasks.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake.dart';
import 'screens_test.dart' show fonts, live, shoot, show;

const own = {'own': true, 'copy': true, 'branch': 'task/fix-1a2b', 'commits': 1, 'loose': 0, 'review': 'open', 'note': 'The cart is fixed.'};

Future<(ComputerModel, FakeApi)> start(List<Map> jobs, {bool reviews = true, Map? route, String name = 'desk'}) async {
  final c = Computer(deviceId: 'id-$name', name: name, hosts: ['192.168.1.9'], port: 8743, token: 't', fingerprint: name, lastHost: '192.168.1.9');
  final api = FakeApi(
      controlled()
        ..['tasks'] = {'running': 0, 'waiting': 0, 'paused': false}
        ..['changes'] = true
        ..['prompts'] = <Map>[]
        ..addAll({if (reviews) 'review': true, if (route != null) 'route': route}),
      c)
    ..line = {'paused': false, 'at_once': 2, 'tasks': jobs};
  final m = ComputerModel(c, api: api);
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

  testWidgets('accept: exactly what was looked at, after a question', (t) async {
    final (m, api) = await start([job('1', 'done', more: own)]);
    await show(t, TaskScreen(m, 'task-1', queue: [m]), height: 1600);
    await t.pumpAndSettle();
    await shoot(t, 'review');
    for (final s in ['Tests passed', 'total.py', 'test_total.py', '2 files · +42 −3 · 1 commit', 'To review']) {
      expect(find.text(s), findsOneWidget, reason: s);
    }
    await t.tap(find.text('total.py'));
    await t.pumpAndSettle();
    expect(api.asked.last, contains('commit=all'));
    await t.pageBack();
    await t.pumpAndSettle();
    await t.tap(find.text('Accept and merge into main'));
    await t.pumpAndSettle();
    expect(api.done, isEmpty);
    await t.tap(find.text('Merge'));
    await t.pumpAndSettle();
    expect(api.done.single.$1, 'task-accept');
    expect(api.done.single.$2, {'id': 'task-1', 'head': 'b' * 40, 'into': 'main'});
    api.review = {...api.review, 'review': 'accepted'};
    api.line['tasks'] = [job('1', 'done', more: {...own, 'review': 'accepted'}), job('2', 'done', more: {...own, 'title': 'The other one'})];
    await m.refresh();
    await t.pumpAndSettle();
    expect(find.text('Merged into main'), findsOneWidget);
    await t.tap(find.text('Take it back'));
    await t.pumpAndSettle();
    expect(api.done.last.$1, 'task-reopen');
    api.review = {...api.review, 'review': 'open'};
    await t.tap(find.text('Next to review'));
    await t.pumpAndSettle();
    expect(find.text('Accept and merge into main'), findsOneWidget);
    expect(t.widget<TaskScreen>(find.byType(TaskScreen)).id, 'task-2');
  });

  testWidgets('send back: the words arrive once, and are kept until then', (t) async {
    final (m, api) = await start([job('1', 'done', more: own)]);
    api.review = {
      ...api.review,
      'why': 'It does not fit the project any more. Changed in both: a.txt. Send it back: Claude can bring the two together in its copy',
      'tests': null,
    };
    await show(t, TaskScreen(m, 'task-1'), height: 1600);
    await t.pumpAndSettle();
    await shoot(t, 'review-conflict');
    expect(t.widget<FilledButton>(find.ancestor(of: find.text('Accept and merge into main'), matching: find.byWidgetPredicate((w) => w is FilledButton))).onPressed, isNull);
    await t.tap(find.text('Ask for them'));
    await t.pumpAndSettle();
    expect(find.text('Run the tests, and fix what fails.'), findsOneWidget);
    await t.enterText(find.byType(TextField), 'دکمه را بزرگ‌تر کن');
    await t.pumpAndSettle();
    api.fails = ApiError('No answer');
    await t.tap(find.text('Send back'));
    await t.pumpAndSettle();
    expect(find.text('دکمه را بزرگ‌تر کن'), findsOneWidget);
    api.fails = null;
    await t.tap(find.text('Send back'));
    await t.pumpAndSettle();
    expect(api.done.single.$1, 'task-back');
    expect(api.done.single.$2['text'], 'دکمه را بزرگ‌تر کن');
    expect('${api.done.single.$2['nonce']}'.length, greaterThan(5));
    await t.tap(find.text('Reject'));
    await t.pumpAndSettle();
    expect(api.done.last.$1, 'task-reject');
  });

  testWidgets('an older computer, and a phone that is not yours', (t) async {
    final (m, _) = await start([job('1', 'done', more: {...own}..remove('review'))], reviews: false);
    await show(t, TaskScreen(m, 'task-1'), height: 1600);
    await t.pumpAndSettle();
    expect(find.byType(ReviewSection), findsNothing);
    final (n, api) = await start([job('1', 'done', more: own)]);
    await show(t, TaskScreen(n, 'task-1'), height: 1600);
    await t.pumpAndSettle();
    Guard.instance = FakeGuard('Not you');
    await t.tap(find.text('Reject'));
    await t.pumpAndSettle();
    expect(api.done, isEmpty);
  });

  testWidgets('one queue over all computers', (t) async {
    final (a, _) = await start([job('1', 'done', more: {...own, 'title': 'On desk'})]);
    final (b, _) = await start([job('2', 'done', more: {...own, 'title': 'On laptop'}), job('3', 'done', more: {'title': 'Seen', 'review': 'accepted'})], name: 'laptop');
    await show(t, FleetScreen([a, b], onOpen: (_) {}), height: 1400);
    await t.tap(find.text('To review 2'));
    await t.pumpAndSettle();
    await shoot(t, 'fleet-review');
    expect(find.text('Seen'), findsNothing);
    expect(find.text('On laptop'), findsOneWidget);
    await show(t, live(a, SessionsScreen.new), height: 1400);
    expect(find.text('1 to review'), findsOneWidget);
    await t.tap(find.text('On desk'));
    await t.pumpAndSettle();
    expect(find.byType(ReviewSection), findsOneWidget);
  });

  testWidgets('smart route: a better one is suggested, and switched to after a question', (t) async {
    const hint = {'from': 28, 'id': 3, 'name': 'Paris', 'drops': 3, 'text': '99.8% up in 20 h of use'};
    final (m, api) = await start([], route: {'on': true, 'at': 1, 'suggest': hint});
    await show(t, live(m, (m) => Overview(m, onSessions: () {})), height: 2600);
    await t.pumpAndSettle();
    expect(find.text('A better route'), findsOneWidget);
    expect(find.textContaining('Frankfurt dropped 3 times'), findsOneWidget);
    await t.tap(find.text('Switch'));
    await t.pumpAndSettle();
    expect(api.done, isEmpty);
    await t.tap(find.text('Switch').last);
    await t.pumpAndSettle();
    expect(api.done.single.$1, 'profile');
    expect(api.done.single.$2, {'id': 3});
    (api.st['profile'] as Map)['id'] = 3;
    await m.refresh();
    await t.pumpAndSettle();
    expect(find.text('A better route'), findsNothing, reason: 'it is in use now');
    await show(t, RouteScreen(m), height: 1400);
    await t.pumpAndSettle();
    await shoot(t, 'route');
    expect(find.text('99.8%'), findsOneWidget);
    expect(find.textContaining('not measured (UDP)'), findsOneWidget);
    await t.tap(find.text('Measure now'));
    await t.pumpAndSettle();
    expect(api.done.last.$1, 'routes-measure');
    await t.tap(find.byType(Switch));
    await t.pumpAndSettle();
    expect(api.done.last.$2, {'smart_route': true});
  });

  testWidgets('the setting, only where the computer knows it', (t) async {
    final (m, _) = await start([], route: {'on': false, 'at': 0, 'suggest': null});
    await show(t, live(m, ControlScreen.new), height: 2600);
    expect(find.text('How the profiles do'), findsOneWidget);
    final (old, _) = await start([]);
    await show(t, live(old, ControlScreen.new), height: 2600);
    expect(find.text('How the profiles do'), findsNothing);
  });

  testWidgets('narrow phone with large text: nothing overflows', (t) async {
    t.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(t.platformDispatcher.clearTextScaleFactorTestValue);
    const hint = {'from': 28, 'id': 3, 'name': 'A profile with a very long name that does not end', 'drops': 3, 'text': '99.8% up in 20 h of use'};
    final (m, api) = await start([job('1', 'done', more: own)], route: {'on': true, 'at': 1, 'suggest': hint});
    for (final state in ['open', 'accepted', 'rejected']) {
      api.review = {...api.review, 'review': state, 'undo': state == 'accepted' ? 'It is pushed already. Take it back at the computer' : ''};
      await show(t, KeyedSubtree(key: UniqueKey(), child: TaskScreen(m, 'task-1', queue: [m])), width: 320, height: 6000);
      await t.pumpAndSettle();
      expect(t.takeException(), isNull, reason: state);
    }
    await show(t, KeyedSubtree(key: UniqueKey(), child: RouteScreen(m)), width: 320, height: 6000);
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
  });
}
