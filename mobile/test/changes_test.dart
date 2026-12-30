// See and approve changes, ready-made prompts, dictation.
import 'package:claude_lock/api.dart';
import 'package:claude_lock/changes.dart';
import 'package:claude_lock/dictate.dart';
import 'package:claude_lock/guard.dart';
import 'package:claude_lock/model.dart';
import 'package:claude_lock/prompts.dart';
import 'package:claude_lock/session.dart';
import 'package:claude_lock/tasks.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake.dart';
import 'screens_test.dart' show fonts, shoot, show;

Future<(ComputerModel, FakeApi)> start({bool newer = true, List<Map> jobs = const []}) async {
  final api = FakeApi(controlled()
    ..['tasks'] = {'running': 0, 'waiting': 0, 'paused': false}
    ..['changes'] = newer ? true : null)
    ..line = {'paused': false, 'at_once': 2, 'tasks': jobs};
  api.session.state['status'] = 'idle'; // or something would turn forever
  final m = ComputerModel(computer, api: api);
  await m.refresh(all: true);
  return (m, api);
}

const place = {'session': 's1'};
Finder box(String path) => find.descendant(of: find.byKey(ValueKey(path)), matching: find.byType(Checkbox));
bool ticked(WidgetTester t, String path) => t.widget<Checkbox>(box(path)).value!;
Finder get commitButton => find.byWidgetPredicate((w) => w is FilledButton);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(fonts);
  setUp(() {
    rootBundle.clear();
    SharedPreferences.setMockInitialValues({});
    Guard.instance = FakeGuard();
    Dictation.instance = FakeDictation(there: false);
  });

  testWidgets('choose files, say what it is, commit exactly those', (t) async {
    final (m, api) = await start();
    await show(t, ChangesScreen(m, place), height: 1500);
    expect(api.asked, ['/v1/changes?session=s1']);
    expect([ticked(t, 'src/cart/total.py'), ticked(t, 'README.md')], [true, false], reason: 'what this session edited is chosen');
    expect(t.widget<Checkbox>(box('libs/inner/')).onChanged, isNull);
    expect(t.widget<FilledButton>(commitButton).onPressed, isNull, reason: 'no message yet');
    await t.tap(find.text('All'));
    await t.pumpAndSettle();
    expect(find.text('Commit 5 files'), findsOneWidget);
    await t.tap(box('README.md'));
    await t.enterText(find.byType(TextField), 'گرد کردن فقط یک بار');
    await t.pumpAndSettle();
    await shoot(t, 'changes');
    await t.tap(find.text('Commit 4 files'));
    await t.pumpAndSettle();
    final (name, body) = api.done.single;
    expect(name, 'change-commit');
    expect(body, {'session': 's1', 'message': 'گرد کردن فقط یک بار', 'files': {for (final p in ['src/cart/total.py', 'src/new.py', 'old/unused.py', 'logo.png']) p: 'm1'}});
    expect(t.widget<TextField>(find.byType(TextField)).controller!.text, isEmpty);
  });

  testWidgets('changed since it was looked at: taken out, and it says so', (t) async {
    final (m, api) = await start();
    await show(t, ChangesScreen(m, place), height: 1500);
    await t.tap(find.text('All'));
    await t.enterText(find.byType(TextField), 'x');
    await t.pumpAndSettle();
    api.changes = changed(files: [changedFile('src/cart/total.py', mark: 'm2'), changedFile('README.md')]);
    await t.tap(find.byTooltip('Look again'));
    await t.pumpAndSettle();
    expect(ticked(t, 'src/cart/total.py'), isFalse);
    expect(ticked(t, 'README.md'), isTrue);
    expect(find.textContaining('changed again since you looked'), findsOneWidget);
    api.file = {...api.file, 'mark': 'm2'};
    await t.tap(find.text('total.py'));
    await t.pumpAndSettle();
    await t.pageBack();
    await t.pumpAndSettle();
    expect(find.textContaining('changed again since you looked'), findsNothing, reason: 'it was read');
  });

  testWidgets('one file: its lines, put it back, undo', (t) async {
    final (m, api) = await start();
    await show(t, ChangesScreen(m, place), height: 900);
    await t.tap(find.text('total.py'));
    await t.pumpAndSettle();
    await shoot(t, 'file');
    expect(api.asked.last, '/v1/change?session=s1&path=src%2Fcart%2Ftotal.py');
    expect(find.text('⋯ def total(cart):'), findsOneWidget);
    expect(find.text('11'), findsNWidgets(2), reason: 'the removed line and the one instead of it');
    await t.tap(find.text('Put back'));
    await t.pumpAndSettle();
    await t.tap(find.text('Cancel'));
    await t.pumpAndSettle();
    expect(api.done, isEmpty);
    api.changes = changed(files: [], more: {'kept': [{'id': 'back-1', 'path': 'src/cart/total.py', 'at': 1}]});
    await t.tap(find.text('Put back'));
    await t.pumpAndSettle();
    await t.tap(find.text('Put it back'));
    await t.pumpAndSettle();
    expect('${api.done.single}', '(change-back, {session: s1, path: src/cart/total.py, mark: m1})');
    expect(find.text('Everything is committed'), findsOneWidget);
    await t.tap(find.text('Undo'));
    await t.pumpAndSettle();
    expect(api.done.last.$1, 'change-undo');
    expect(api.done.last.$2['id'], 'back-1');
  });

  testWidgets('a new file is deleted, not put back', (t) async {
    final (m, api) = await start();
    api.file = {...api.file, 'kind': 'new'};
    await show(t, FileScreen(m, place, 'src/new.py'), height: 900);
    await t.tap(find.text('Delete'));
    await t.pumpAndSettle();
    expect(find.text('Delete this new file?'), findsOneWidget);
  });

  testWidgets('a commit from the past is only read', (t) async {
    final (m, api) = await start();
    await show(t, ChangesScreen(m, place), height: 1500);
    await t.tap(find.text('Round once'));
    await t.pumpAndSettle();
    expect(find.textContaining('Twice was wrong.'), findsOneWidget);
    await t.tap(find.text('total.py'));
    await t.pumpAndSettle();
    expect(api.asked.last, contains('&commit=aaaa'));
    expect(find.text('Put back'), findsNothing);
  });

  testWidgets('half a merge, no git, no connection', (t) async {
    final (m, api) = await start();
    api.changes = changed(more: {'why': {'commit': 'A merge is half done here', 'back': 'A merge is half done here'}, 'working': true});
    await show(t, ChangesScreen(m, place), height: 1500);
    expect(find.text('A merge is half done here'), findsOneWidget);
    expect(find.text('Claude is working here'), findsOneWidget);
    expect(commitButton, findsNothing);
    await t.tap(find.text('total.py'));
    await t.pumpAndSettle();
    expect(find.text('Put back'), findsNothing);
    await t.pageBack();
    await t.pumpAndSettle();
    api.changes = {'git': false, 'folder': '/x', 'name': 'x', 'why': 'This folder is not a git project'};
    await show(t, KeyedSubtree(key: UniqueKey(), child: ChangesScreen(m, const {'folder': '/x'})));
    expect(find.textContaining('not a git project'), findsOneWidget);
    api.fails = ApiError('No answer');
    await show(t, KeyedSubtree(key: UniqueKey(), child: ChangesScreen(m, place)));
    api.fails = null;
    await t.tap(find.text('Try again'));
    await t.pumpAndSettle();
    expect(find.textContaining('not a git project'), findsOneWidget);
  });

  testWidgets('the way there: from a session, a task and a project', (t) async {
    final (m, api) = await start(jobs: [job('4', 'done', more: {'branch': 'task/x', 'copy': true, 'commits': 0, 'loose': 2})]);
    await show(t, SessionScreen(m, id: 's1'), height: 900);
    await t.pump();
    await t.tap(find.byTooltip('Changes'));
    await t.pump();
    await t.pump(const Duration(seconds: 1));
    expect(api.asked.last, '/v1/changes?session=s1');
    await t.pageBack();
    await t.pumpAndSettle();
    await show(t, TaskScreen(m, 'task-4'), height: 1200);
    await t.tap(find.text('See the changes'));
    await t.pumpAndSettle();
    expect(api.asked.last, '/v1/changes?task=task-4');
    await t.pageBack();
    await t.pumpAndSettle();
    await show(t, ProjectScreen(m, api.projects.first), height: 1500);
    await t.tap(find.textContaining('3 changed files'));
    await t.pumpAndSettle();
    expect(api.asked.last, '/v1/changes?folder=%2Fhome%2Fme%2Fprojects%2Fshop');
  });

  testWidgets('an older computer: no word of any of it', (t) async {
    final (m, api) = await start(newer: false, jobs: [job('4', 'done')]);
    await show(t, SessionScreen(m, id: 's1'), height: 900);
    expect(find.byTooltip('Changes'), findsNothing);
    expect(find.byTooltip('Ready-made prompts'), findsNothing);
    await show(t, TaskScreen(m, 'task-4'), height: 1200);
    expect(find.text('See the changes'), findsNothing);
    await show(t, ProjectScreen(m, api.projects.first), height: 1500);
    expect(find.text('Your own…'), findsNothing);
    expect(api.asked, isEmpty);
  });

  testWidgets('prompts: one tap into a task or a message; new, change, remove', (t) async {
    final (m, api) = await start();
    await show(t, ProjectScreen(m, api.projects.first), height: 1500);
    await t.tap(find.text('My review'));
    await t.pumpAndSettle();
    expect(find.text('Review it the way I like it'), findsOneWidget);
    await t.tap(find.text('Your own…'));
    await t.pumpAndSettle();
    await shoot(t, 'prompts');
    await t.tap(find.text('تست'));
    await t.pumpAndSettle();
    expect(find.text('تست‌ها را اجرا کن'), findsOneWidget, reason: 'one of them replaces another without a question');
    await t.enterText(find.byType(TextField), 'Something of my own');
    await t.tap(find.text('Your own…'));
    await t.pumpAndSettle();
    await t.tap(find.text('New'));
    await t.pumpAndSettle();
    expect(find.text('Something of my own'), findsOneWidget, reason: 'what is written becomes a prompt');
    await t.enterText(find.byType(TextField).first, 'Mine');
    await t.pumpAndSettle();
    await t.tap(find.text('Save'));
    await t.pumpAndSettle();
    expect('${api.done.single}', '(prompt-save, {name: Mine, text: Something of my own})');
    await t.tap(find.byTooltip('More').last);
    await t.pumpAndSettle();
    await t.tap(find.text('Remove'));
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Remove'));
    await t.pumpAndSettle();
    expect('${api.done.last}', '(prompt-remove, {id: 00000002})');
  });

  testWidgets('a prompt goes where the cursor is, and is not sent', (t) async {
    final (m, api) = await start();
    await show(t, SessionScreen(m, id: 's1'), height: 900);
    final c = t.widget<TextField>(find.byType(TextField)).controller!;
    c.value = const TextEditingValue(text: 'First.  Then stop.', selection: TextSelection.collapsed(offset: 7));
    await t.tap(find.byTooltip('Ready-made prompts'));
    await t.pump();
    await t.pump(const Duration(seconds: 1));
    await t.tap(find.text('My review'));
    await t.pump();
    await t.pump(const Duration(seconds: 1));
    expect(c.text, 'First. Review it the way I like it Then stop.');
    expect(api.done, isEmpty);
  });

  testWidgets('dictation: words arrive at the cursor, a pause goes on, sending ends it', (t) async {
    final ear = Dictation.instance = FakeDictation(saved: null);
    final c = TextEditingController(text: 'Please  now');
    await show(t, Column(children: [TextField(controller: c), DictateButton(c)]), height: 700);
    c.selection = const TextSelection.collapsed(offset: 7);
    await t.tap(find.bySemanticsLabel('Dictate'));
    await t.pumpAndSettle();
    expect(find.text('فارسی'), findsOneWidget, reason: 'the first time it asks for the language');
    await t.tap(find.text('Deutsch'));
    await t.pumpAndSettle();
    expect([ear.started, ear.saved], ['de-DE', 'de-DE']);
    ear.hear('fix', false);
    ear.hear('fix the cart', true);
    ear.hear('and', false);
    expect(c.text, 'Please fix the cart and now');
    c.value = const TextEditingValue(text: 'By hand', selection: TextSelection.collapsed(offset: 7));
    ear.hear('and test it', false);
    expect(c.text, 'By hand and test it', reason: 'nothing typed meanwhile is lost');
    await t.pumpAndSettle();
    await t.tap(find.bySemanticsLabel('Stop dictating'));
    ear.end('');
    await t.pumpAndSettle();
    expect(ear.stopped, 1);
    await t.tap(find.bySemanticsLabel('Dictate'));
    await t.pumpAndSettle();
    ear.hear('more', false);
    c.clear();
    await t.pumpAndSettle();
    ear.hear('more words', true);
    expect(c.text, isEmpty, reason: 'what was sent does not come back');
    expect(ear.cancelled, 1);
    await t.tap(find.bySemanticsLabel('Dictate'));
    await t.pumpAndSettle();
    ear.end('language');
    await t.pumpAndSettle();
    expect(find.textContaining('cannot write down Deutsch'), findsOneWidget);
    await t.longPress(find.bySemanticsLabel('Dictate'));
    await t.pumpAndSettle();
    expect(find.text('What do you speak?'), findsOneWidget);
  });

  testWidgets('narrow phone with large text: nothing overflows', (t) async {
    Dictation.instance = FakeDictation();
    t.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(t.platformDispatcher.clearTextScaleFactorTestValue);
    final (m, api) = await start(jobs: [job('4', 'done', more: {'branch': 'task/x'})]);
    api.changes = changed(files: [changedFile('a/${'very-long-' * 12}/${'name' * 20}.py', kind: 'deleted', mine: true, add: 12345, del: 99999), changedFile('b', kind: 'conflict', fixed: 'x ' * 60)],
        more: {'branch': 'task/a-very-long-branch-name-that-does-not-end', 'hidden': 900, 'working': true, 'kept': [{'id': 'back-1', 'path': 'n' * 90, 'at': 1}]});
    for (final w in [ChangesScreen(m, place), FileScreen(m, place, 'src/${'long' * 30}.py'), CommitScreen(m, place, 'a' * 40, 't' * 90), PromptsScreen(m), ProjectScreen(m, api.projects.first), TaskScreen(m, 'task-4'), SessionScreen(m, id: 's1')]) {
      await show(t, KeyedSubtree(key: UniqueKey(), child: w), width: 320, height: w is SessionScreen ? 700 : 6000);
      expect(t.takeException(), isNull, reason: '${w.runtimeType}');
    }
  });
}
