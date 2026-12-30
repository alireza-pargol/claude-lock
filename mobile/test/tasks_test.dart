// Projects and tasks: what is asked for arrives at the computer, and nothing is lost on the way.
import 'package:claude_lock/api.dart';
import 'package:claude_lock/guard.dart';
import 'package:claude_lock/model.dart';
import 'package:claude_lock/prompts.dart';
import 'package:claude_lock/sessions.dart';
import 'package:claude_lock/tasks.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake.dart';
import 'screens_test.dart' show fonts, live, shoot, show;

Future<(ComputerModel, FakeApi)> start([List<Map> jobs = const [], bool paused = false]) async {
  final api = FakeApi(controlled()..['tasks'] = {'running': 0, 'waiting': 0, 'paused': paused})..line = {'paused': paused, 'at_once': 2, 'tasks': jobs};
  final m = ComputerModel(computer, api: api);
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

  testWidgets('find a project, give it a task', (t) async {
    final (m, api) = await start();
    await show(t, live(m, SessionsScreen.new), height: 1400);
    expect(find.text('Tasks'), findsNothing, reason: 'an empty line takes no room');
    await t.tap(find.text('Task for a project'));
    await t.pumpAndSettle();
    await shoot(t, 'projects');
    expect(find.text('Not trusted yet'), findsOneWidget);
    await t.tap(find.text('blog'));
    await t.pumpAndSettle();
    expect(find.textContaining('trust the folder'), findsOneWidget);
    await t.enterText(find.byType(TextField), 'PROJ sho');
    await t.pumpAndSettle();
    expect(find.text('api'), findsNothing);
    await t.tap(find.text('shop'));
    await t.pumpAndSettle();
    expect(find.textContaining('3 changed files not committed'), findsOneWidget);
    expect(t.widget<FilledButton>(find.ancestor(of: find.text('Give the task'), matching: find.byWidgetPredicate((w) => w is FilledButton))).onPressed, isNull, reason: 'nothing to give yet');
    await t.tap(find.text('Fix the tests'));
    await t.pumpAndSettle();
    expect(find.text(templates['Fix the tests']!), findsOneWidget);
    await t.enterText(find.byType(TextField).last, 'سبد خرید را درست کن');
    await t.tap(find.text('In a copy of its own'));
    await t.tap(find.text('Plan first'));
    await t.pumpAndSettle();
    await shoot(t, 'project');
    api.fails = ApiError('No answer');
    await t.tap(find.text('Give the task'));
    await t.pumpAndSettle();
    expect(find.text('سبد خرید را درست کن'), findsOneWidget, reason: 'what was written stays');
    api.fails = null;
    await t.tap(find.text('Give the task'));
    await t.pumpAndSettle();
    final (name, body) = api.done.single;
    expect(name, 'task-new');
    expect(body..remove('nonce'), {'folder': '/home/me/projects/shop', 'text': 'سبد خرید را درست کن', 'own': true, 'plan': true, 'first': false});
    expect(find.text('Running'), findsOneWidget, reason: 'back where the task is seen');
  });

  testWidgets('a project without git has no copy', (t) async {
    final (m, api) = await start();
    await show(t, ProjectScreen(m, api.projects[1]), height: 1400);
    expect(find.text('Only for git projects'), findsOneWidget);
    await t.tap(find.text('In a copy of its own'));
    await t.pumpAndSettle();
    expect(t.widget<Switch>(find.byType(Switch).first).value, isFalse);
  });

  testWidgets('the line: every state, pause, stop, how many', (t) async {
    final (m, api) = await start([
      job('1', 'asks'), job('2', 'running', more: {'branch': 'task/x', 'copy': true}), job('3', 'waiting', more: {'why': 'In line: 2 running'}),
      job('4', 'done', more: {'note': 'All **tests** pass.', 'branch': 'task/cart-1a2b', 'commits': 2, 'loose': 1, 'copy': true}), job('5', 'failed', more: {'note': 'Claude did not start'}),
      job('6', 'stopped'), job('7', 'done'), job('8', 'done'),
    ]);
    await show(t, live(m, SessionsScreen.new), height: 2200);
    await shoot(t, 'tasks');
    expect(find.text('2 running, 1 in line'), findsOneWidget);
    expect(find.text('Show 2 more finished'), findsOneWidget);
    await t.tap(find.text('Pause'));
    await t.pumpAndSettle();
    await t.tap(find.text('Stop all'));
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Stop all'));
    await t.pumpAndSettle();
    await t.tap(find.text('At the same time'));
    await t.pumpAndSettle();
    await t.tap(find.text('Three'));
    await t.pumpAndSettle();
    expect(api.done.map((d) => '${d.$1} ${d.$2}'), ['tasks-pause {on: true}', 'tasks-stop {}', 'option {tasks_at_once: 3}']);
    api.done.clear();
    await t.tap(find.byKey(const ValueKey('task-3')));
    await t.pumpAndSettle();
    await t.tap(find.text('Do it next'));
    await t.pumpAndSettle();
    await t.tap(find.text('Take it out'));
    await t.pumpAndSettle();
    expect(api.done.map((d) => d.$1), ['task-first', 'task-cancel']);
  });

  testWidgets('a finished task: the answer, its branch, once more, remove', (t) async {
    final (m, api) = await start([job('4', 'done', more: {'note': 'All tests pass.', 'branch': 'task/cart-1a2b', 'commits': 2, 'loose': 1, 'copy': true})]);
    await show(t, TaskScreen(m, 'task-4'), height: 1200);
    await shoot(t, 'task');
    expect(find.textContaining('All tests pass.', findRichText: true), findsWidgets);
    expect(find.text('2 commits · 1 changed file not committed'), findsOneWidget);
    await t.tap(find.text('Remove'));
    await t.pumpAndSettle();
    await t.tap(find.text('Cancel'));
    await t.pumpAndSettle();
    expect(api.done, isEmpty);
    await t.tap(find.text('Once more'));
    await t.pumpAndSettle();
    expect('${api.done.single}', '(task-again, {id: task-4})');
  });

  testWidgets('an older computer: no word of tasks', (t) async {
    final api = FakeApi(controlled());
    final m = ComputerModel(computer, api: api);
    await m.refresh(all: true);
    await show(t, live(m, SessionsScreen.new), height: 1400);
    expect(find.text('Task for a project'), findsNothing);
    expect(find.text('Start or reopen a session'), findsOneWidget);
  });

  testWidgets('narrow phone with large text: nothing overflows', (t) async {
    t.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(t.platformDispatcher.clearTextScaleFactorTestValue);
    final (m, api) = await start([for (final s in ['asks', 'running', 'waiting', 'done', 'failed', 'frozen']) job(s, s, more: {'branch': 'task/a-very-long-branch-name-that-does-not-end', 'note': 'n' * 200})], true);
    for (final w in [live(m, SessionsScreen.new), ProjectsScreen(m), ProjectScreen(m, api.projects.first), TaskScreen(m, 'task-done'), TaskScreen(m, 'task-waiting')]) {
      await show(t, KeyedSubtree(key: UniqueKey(), child: w), width: 320, height: 6000);
      expect(t.takeException(), isNull);
    }
  });
}
