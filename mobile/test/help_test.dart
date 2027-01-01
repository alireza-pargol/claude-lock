// The "?" beside every section: it opens, says something, and fits on a narrow phone with large text.
import 'dart:convert';
import 'dart:io';

import 'package:claude_lock/control.dart';
import 'package:claude_lock/help.dart';
import 'package:claude_lock/main.dart';
import 'package:claude_lock/overview.dart';
import 'package:claude_lock/sessions.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fake.dart';
import 'screens_test.dart' show fonts, open, shoot, show;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(fonts);
  setUp(rootBundle.clear);
  final topics = (jsonDecode(File('assets/help.json').readAsStringSync()) as Map)['topics'] as Map;

  Future<void> tap(WidgetTester t, Finder f) async {
    await t.runAsync(() async {
      await t.tap(f);
      await Future<void>.delayed(const Duration(milliseconds: 50)); // the words come from a file
    });
    await t.pumpAndSettle();
  }

  testWidgets('every topic opens, large text on a narrow phone', (t) async {
    t.view.physicalSize = const Size(320, 640);
    t.view.devicePixelRatio = 1;
    t.platformDispatcher.textScaleFactorTestValue = 1.6;
    addTearDown(t.view.reset);
    addTearDown(t.platformDispatcher.clearTextScaleFactorTestValue);
    for (final k in topics.keys.cast<String>()) {
      await t.pumpWidget(MaterialApp(key: ValueKey(k), theme: ClaudeLockApp.theme(Brightness.light), home: Scaffold(body: HelpButton(k))));
      await tap(t, find.byType(HelpButton));
      expect(find.text('${topics[k]['what']}'), findsOneWidget, reason: k);
      expect(t.takeException(), isNull, reason: k);
      await t.scrollUntilVisible(find.text('Read more in the guide'), 200, scrollable: find.byType(Scrollable).last);
    }
  });

  testWidgets('the sections of each tab have theirs', (t) async {
    final (m, _) = await open();
    for (final (name, w, n) in [
      ('overview', Overview(m, onSessions: () {}), 6),
      ('control', ControlScreen(m), 8),
      ('sessions', SessionsScreen(m), 1),
    ]) {
      await show(t, w);
      expect(find.byType(HelpButton).evaluate().length, greaterThanOrEqualTo(n), reason: name);
      await shoot(t, 'help-$name');
    }
    await show(t, ControlScreen(m), height: 900);
    await tap(t, find.byType(HelpButton).first);
    expect(find.textContaining('The main switch'), findsOneWidget);
    expect(find.text('Icon beside the clock'), findsNothing); // only at the computer
    await shoot(t, 'help-sheet');
  });
}
