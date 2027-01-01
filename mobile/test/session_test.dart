import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:claude_lock/api.dart';
import 'package:claude_lock/asks.dart';
import 'package:claude_lock/attach.dart';
import 'package:claude_lock/guard.dart';
import 'package:claude_lock/markdown.dart';
import 'package:claude_lock/overview.dart';
import 'package:claude_lock/session.dart';
import 'package:claude_lock/sessions.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'fake.dart';
import 'screens_test.dart' show fonts, live, open, shoot, show;

/// Time for answers and animations; a session at work has a progress bar that never settles.
Future<void> settle(WidgetTester t) async {
  for (var i = 0; i < 12; i++) {
    await t.pump(const Duration(milliseconds: 50));
  }
}

String did(FakeApi api) => [for (final d in api.done) '${d.$1} ${d.$2}'].join('\n');

class _RealHttp extends HttpOverrides {}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(fonts);
  late FakeGuard guard;
  setUp(() {
    SharedPreferences.setMockInitialValues({});
    Guard.instance = guard = FakeGuard();
  });

  Future<FakeApi> conversation(WidgetTester t, {Map<String, Object?> now = const {}, Brightness b = Brightness.light, double height = 1100, double width = 400}) async {
    final (m, api) = await open(controlled());
    api.session.state.addAll(now);
    await t.pumpWidget(const SizedBox());
    // like show(), but a working session never settles
    t.view.physicalSize = Size(width, height);
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    await show(t, const SizedBox(), height: height, width: width, b: b);
    SessionScreen.open(t.element(find.byType(SizedBox).first), m, 's1', label: 'Fix the checkout');
    await settle(t);
    return api;
  }

  test('what is asked arrives at the computer as it was asked', () {
    final a = Api(computer);
    expect('${a.uri('192.168.1.5', '/v1/events?n=60')}', 'https://192.168.1.5:8743/v1/events?n=60');
    expect('${a.uri('fd7a::1', '/v1/session/wait?id=a-b&at=12&sign=x&s=25')}', 'https://[fd7a::1]:8743/v1/session/wait?id=a-b&at=12&sign=x&s=25');
    expect('${a.uri('desk', '/v1/status')}', 'https://desk:8743/v1/status');
  });

  testWidgets('a conversation: read, look into a step, news arrives by itself', (t) async {
    final api = await conversation(t);
    expect(find.text('Working…'), findsOneWidget);
    expect(find.text('Fix the checkout, please'), findsOneWidget);
    expect(find.text('from Claude Lock'), findsOneWidget);
    expect(find.textContaining('**'), findsNothing, reason: 'Markdown is drawn, not shown');
    expect(find.text('Edit cart.py'), findsOneWidget);
    expect(find.text('+ round(x, 2)'), findsNothing);
    await t.tap(find.text('Edit cart.py'));
    await settle(t);
    expect(find.text('− round(round(x, 2), 2)'), findsOneWidget);
    expect(find.text('+ round(x, 2)'), findsOneWidget);
    expect(find.text('The file was updated'), findsOneWidget);
    await shoot(t, 'session');

    expect(api.session.waits, ['1200']);
    api.session.push(items: [
      {'at': 1200, 'n': 0, 'k': 'result', 't': 7, 'id': 't2', 'text': '14 passed', 'cut': true, 'bad': false},
      {'at': 1210, 'n': 0, 'k': 'claude', 't': 8, 'text': 'همهٔ تست‌ها سبز است', 'cut': false},
    ], now: {'status': 'idle'});
    await settle(t);
    expect(find.text('Idle'), findsOneWidget);
    expect(find.textContaining('همهٔ تست‌ها'), findsOneWidget);
    expect(api.session.waits, ['1200', '1220'], reason: 'it goes on from there');
    expect(find.byTooltip('Stop'), findsNothing);
    await t.tap(find.text('Run the tests'));
    await settle(t);
    await t.tap(find.text('Show all'));
    await settle(t);
    expect(find.text('Everything, all of it'), findsOneWidget);
    expect(guard.asked, 1);
  });

  testWidgets('older messages come in at the top, once', (t) async {
    final api = await conversation(t, now: {'status': 'idle'}, height: 420);
    await t.drag(find.byType(ListView).first, const Offset(0, 1500));
    await settle(t);
    await t.drag(find.byType(ListView).first, const Offset(0, 1500));
    await settle(t);
    expect(find.text('The very first message'), findsOneWidget);
    expect(find.text('Earlier'), findsNothing);
    expect(api.session.opened, 1);
  });

  testWidgets('a message: kept and sent as the same one until it has arrived', (t) async {
    final api = await conversation(t);
    IconButton send() => t.widget(find.ancestor(of: find.byIcon(Icons.arrow_upward_rounded), matching: find.byType(IconButton)));
    expect(send().onPressed, isNull);
    await t.enterText(find.byType(TextField), '  also the invoice ');
    await t.pump();
    api.fails = ApiError('No route to desk');
    await t.tap(find.byTooltip('Send'));
    await settle(t);
    expect(find.textContaining('No route to desk'), findsOneWidget);
    expect(find.text('  also the invoice '), findsOneWidget, reason: 'nothing typed is lost');
    api.fails = null;
    api.done.clear();
    api.says['session-send'] = {'message': 'In line: Claude gets it when this turn is done'};
    await t.tap(find.byTooltip('Send'));
    await settle(t);
    final (name, first) = api.done.single;
    expect((name, first['id'], first['text']), ('session-send', 's1', 'also the invoice'));
    expect(first['nonce'], matches(RegExp(r'^[0-9A-Za-z]{16}$')));
    expect(find.text('  also the invoice '), findsNothing);
    expect(find.textContaining('In line'), findsOneWidget);
    await t.enterText(find.byType(TextField), 'and this');
    await t.pump();
    await t.tap(find.byTooltip('Send'));
    await settle(t);
    expect(api.done.last.$2['nonce'], isNot(first['nonce']));

    api.session.push(now: {'queued': [{'id': '5-abc', 'text': 'and this', 'at': 1}]});
    await settle(t);
    expect(find.text('In line: and this'), findsOneWidget);
    await shoot(t, 'session-queued');
    await t.tap(find.byTooltip('Take back'));
    await settle(t);
    expect(api.done.last.$2, {'id': 's1', 'message': '5-abc'});
    expect(find.text('and this'), findsOneWidget, reason: 'back in the box, to change it');
  });

  Future<void> attach(WidgetTester t, String from) async {
    await t.tap(find.byTooltip('Attach'));
    await settle(t);
    await t.tap(find.text(from));
    await settle(t);
  }

  testWidgets('pictures and files: chosen, looked over, sent once', (t) async {
    Picker.instance = FakePicker();
    addTearDown(() => Picker.instance = const Picker());
    final api = await conversation(t);
    await attach(t, 'Photos');
    expect(find.text('cart.jpg'), findsOneWidget);
    expect(find.textContaining('huge.png is too large'), findsOneWidget);
    await attach(t, 'Files');
    await shoot(t, 'session-attached');
    expect(api.uploads, isEmpty, reason: 'nothing leaves the phone before you send it');
    api.fails = ApiError('No route to desk');
    await t.tap(find.byTooltip('Send'));
    await settle(t);
    expect(find.text('cart.jpg'), findsOneWidget, reason: 'still attached');
    api.fails = null;
    await t.tap(find.byTooltip('Send'));
    await settle(t);
    expect(api.uploads.map((u) => u.$1), ['cart.jpg', 'یک صورتحساب با نامی خیلی خیلی طولانی.pdf']);
    expect(api.done.single.$2['text'], '');
    expect(api.done.single.$2['files'], [for (final u in api.uploads) u.$2]);
    expect(find.byType(InputChip), findsNothing);

    api.session.push(now: {'queued': [{'id': '5-abc', 'text': '', 'files': [{'id': 'k1k1k1', 'name': 'cart.jpg'}], 'at': 1}]});
    await settle(t);
    expect(find.textContaining('📎 cart.jpg'), findsOneWidget);
    await t.tap(find.byTooltip('Take back'));
    await settle(t);
    api.session.push(now: {'queued': <Map>[]});
    await settle(t);
    await t.tap(find.byTooltip('Send'));
    await settle(t);
    expect(api.done.last.$2['files'], ['k1k1k1']);
    expect(api.uploads.length, 2, reason: 'it is at the computer already');
  });

  testWidgets('an older computer takes no files', (t) async {
    final (m, _) = await open(controlled()..remove('files'));
    await show(t, StartScreen(m));
    expect(find.byTooltip('Attach'), findsNothing);
    expect(find.text('Start'), findsOneWidget);
  });

  testWidgets('a new session starts with a file', (t) async {
    Picker.instance = FakePicker();
    addTearDown(() => Picker.instance = const Picker());
    final (m, api) = await open(controlled());
    await show(t, StartScreen(m), height: 1100);
    await attach(t, 'Files');
    api.says['session-new'] = {'message': 'Started', 'id': 's1'};
    await t.tap(find.widgetWithText(FilledButton, 'Start'));
    await settle(t);
    expect(api.done.single.$2['files'], [api.uploads.single.$2]);
  });

  test('a file travels as it is, over the real client', () async {
    final dir = Directory.systemTemp.createTempSync('claude-lock-up');
    final key = '${dir.path}/k', cert = '${dir.path}/c';
    final made = Process.runSync('openssl', ['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-subj', '/CN=x', '-keyout', key, '-out', cert]);
    expect(made.exitCode, 0, reason: '${made.stderr}');
    final der = Process.runSync('openssl', ['x509', '-in', cert, '-noout', '-fingerprint', '-sha256']).stdout as String;
    final data = List.generate(300000, (i) => i * 7 % 256);
    final f = File('${dir.path}/f')..writeAsBytesSync(data);
    final srv = await HttpServer.bindSecure('127.0.0.1', 0, SecurityContext()..useCertificateChain(cert)..usePrivateKey(key));
    final got = <int>[];
    late HttpRequest seen;
    srv.listen((r) async {
      seen = r;
      await r.forEach(got.addAll);
      r.response.write(jsonEncode({'ok': true}));
      await r.response.close();
    });
    final api = Api(Computer(deviceId: 'd', name: 'desk', hosts: ['127.0.0.1'], port: srv.port, token: 't',
        fingerprint: der.split('=').last.trim().replaceAll(':', '').toLowerCase()));
    // the test binding answers every HttpClient with 400
    await HttpOverrides.runZoned(() => api.upload(f, 'عکس & من.jpg', 'k1k1k1'), createHttpClient: (c) => _RealHttp().createHttpClient(c));
    expect(got, data);
    expect(seen.uri.queryParameters, {'name': 'عکس & من.jpg', 'key': 'k1k1k1'});
    expect(seen.contentLength, data.length);
    api.close();
    await srv.close(force: true);
    dir.deleteSync(recursive: true);
  });

  test('an address where something else answers is passed over; only a wrong certificate is called one', () async {
    final dir = Directory.systemTemp.createTempSync('claude-lock-tls');
    Future<(SecurityContext, String)> cert(String n) async {
      final key = '${dir.path}/$n.k', c = '${dir.path}/$n.c';
      Process.runSync('openssl', ['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-subj', '/CN=$n', '-keyout', key, '-out', c]);
      final p = Process.runSync('openssl', ['x509', '-in', c, '-noout', '-fingerprint', '-sha256']).stdout as String;
      return (SecurityContext()..useCertificateChain(c)..usePrivateKey(key), p.split('=').last.trim().replaceAll(':', '').toLowerCase());
    }

    final (mine, print) = await cert('mine');
    final (other, _) = await cert('other');
    final srv = await HttpServer.bindSecure('127.0.0.1', 0, mine);
    srv.listen((r) => (r.response..write('{"ok":true}')).close());
    final seen = <String>[];
    final wrong = await HttpServer.bindSecure('127.0.0.2', srv.port, other);
    wrong.listen((r) => seen.add('${r.headers['authorization']}'));
    final broken = await ServerSocket.bind('127.0.0.3', srv.port); // a VPN that takes the connection and drops it
    broken.listen((s) => s.destroy());
    Future<Object?> ask(List<String> hosts) => HttpOverrides.runZoned(() async {
          final api = Api(Computer(deviceId: 'd', name: 'desk', hosts: hosts, port: srv.port, token: 't', fingerprint: print));
          try {
            return await api.get('/v1/status');
          } on ApiError catch (e) {
            return e.message;
          } finally {
            api.close();
          }
        }, createHttpClient: (c) => _RealHttp().createHttpClient(c));
    expect(await ask(['127.0.0.3', '127.0.0.2', '127.0.0.1']), {'ok': true});
    expect(await ask(['127.0.0.3']), isNot(contains('certificate')));
    expect(await ask(['127.0.0.3', '127.0.0.2']), contains('127.0.0.2 has a different certificate'));
    expect(seen, isEmpty, reason: 'the token never left for a stranger');
    await srv.close(force: true);
    await wrong.close(force: true);
    await broken.close();
    dir.deleteSync(recursive: true);
  });

  testWidgets('a question is answered inside the conversation', (t) async {
    final api = await conversation(t, now: {'status': 'waiting', 'asks': [question()]}, b: Brightness.dark);
    expect(find.text('Waiting for you'), findsOneWidget);
    await shoot(t, 'session-question');
    FilledButton answer() => t.widget(find.widgetWithText(FilledButton, 'Answer'));
    expect(answer().onPressed, isNull);
    Future<void> tap(String s) async {
      await t.ensureVisible(find.text(s));
      await settle(t);
      await t.tap(find.text(s));
      await settle(t);
    }

    await tap('Red');
    await tap('Green');
    await tap('Red');
    await tap('Blue');
    expect(answer().onPressed, isNull, reason: 'the second question is open');
    await tap('SQLite');
    await tap('Postgres');
    expect(find.textContaining('CREATE TABLE'), findsOneWidget);
    await tap('Answer');
    expect(api.done.single.$1, 'session-answer');
    expect(api.done.single.$2, {
      'id': 's1', 'ask': 'q1', 'yes': true,
      'answers': {'Which colours?': 'Blue, Green', 'کدام پایگاه داده؟': 'Postgres'},
    });
    api.session.push(now: {'status': 'busy', 'asks': <Map>[]});
    await settle(t);
    expect(find.text('Which colours?'), findsNothing);
  });

  testWidgets('stop, continue here, freeze, end', (t) async {
    final api = await conversation(t);
    await t.tap(find.byTooltip('Stop'));
    await settle(t);
    Future<void> menu(String item, [String? yes]) async {
      await t.tap(find.byType(PopupMenuButton<VoidCallback>));
      await settle(t);
      await t.tap(find.text(item));
      await settle(t);
      if (yes != null) {
        await t.tap(find.text(yes));
        await settle(t);
      }
    }

    await menu('Freeze');
    await menu('Continue here', 'Cancel');
    await menu('Continue here', 'Continue here');
    await menu('End session', 'End it');
    expect(did(api), 'session-stop {id: s1}\nfreeze {id: s1, pid: 11}\nsession-move {id: s1}\nkill {id: s1, pid: 11}');
    api.session.push(now: {'running': false});
    await settle(t);
    expect(find.byType(TextField), findsNothing);
    await t.tap(find.text('Open again'));
    await settle(t);
    expect(api.done.last.$1, 'session-open');
    expect(find.text('Done'), findsOneWidget);
    await t.pump(const Duration(seconds: 7));
    expect(find.text('Done'), findsNothing);
  });

  testWidgets('a session that does not listen yet says what to do', (t) async {
    final api = await conversation(t, now: {'status': 'idle', 'reach': 'no'});
    expect(t.widget<TextField>(find.byType(TextField)).enabled, isFalse);
    expect(find.textContaining('does not listen yet'), findsOneWidget);
    await t.tap(find.text('Continue here'));
    await settle(t);
    await t.tap(find.text('Continue here').last);
    await settle(t);
    expect(did(api), 'session-move {id: s1}');
  });

  testWidgets('the connection drops: the conversation stays, and goes on', (t) async {
    final api = await conversation(t, now: {'status': 'idle'});
    api.session.fail(ApiError('No route to desk'));
    await t.pump();
    await t.pump();
    expect(find.text('No connection, trying again…'), findsOneWidget);
    expect(find.text('Fix the checkout, please'), findsOneWidget);
    await t.pump(const Duration(seconds: 2));
    await settle(t);
    expect(api.session.waits, ['1200', '1200'], reason: 'from where it was');
    api.session.push(reset: true); // the transcript was replaced at the computer
    await settle(t);
    expect(find.text('Idle'), findsOneWidget);
    expect(api.session.opened, 2);
    expect(find.text('Fix the checkout, please'), findsOneWidget, reason: 'read again, not twice');

    final before = api.session.waits.length;
    for (final a in [AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]) {
      t.binding.handleAppLifecycleStateChanged(a);
    }
    api.session.push(items: [{'at': 1300, 'n': 0, 'k': 'claude', 't': 9, 'text': 'while you were away', 'cut': false}]);
    await settle(t);
    expect(api.session.waits.length, before, reason: 'in the background it asks nothing');
    for (final a in [AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]) {
      t.binding.handleAppLifecycleStateChanged(a);
    }
    await settle(t);
    expect(api.session.waits.last, api.session.waits[before - 1], reason: 'what was missed is asked for again');
  });

  testWidgets('the overview shows every question, and an old-style prompt beside them', (t) async {
    final (m, api) = await open(controlled([question(), approval()]));
    await show(t, live(m, (m) => Overview(m, onSessions: () {})), height: 4200);
    expect(find.text('Which colours?'), findsOneWidget);
    expect(find.text('Remove the old build'), findsOneWidget);
    expect(find.text('Do you trust this folder?'), findsOneWidget);
    await shoot(t, 'overview-asks');
    await t.tap(find.textContaining('Always allow Bash'));
    await t.pumpAndSettle();
    expect(api.done.last.$2, {'ask': 'a1', 'yes': true, 'always': 0});
    await t.tap(find.text('Deny, because…'));
    await t.pumpAndSettle();
    await t.enterText(find.descendant(of: find.byType(AlertDialog), matching: find.byType(TextField)), 'keep build/cache');
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Deny'));
    await t.pumpAndSettle();
    expect(api.done.last.$2, {'ask': 'a1', 'yes': false, 'say': 'keep build/cache'});
    await t.enterText(find.widgetWithText(TextField, 'Something else as well'), 'Black');
    await t.enterText(find.widgetWithText(TextField, 'Something else'), 'DuckDB');
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Answer'));
    await t.pumpAndSettle();
    expect(api.done.last.$2['answers'], {'Which colours?': 'Black', 'کدام پایگاه داده؟': 'DuckDB'});
  });

  testWidgets('a plan: read it, send it back or approve it', (t) async {
    final sent = <Map>[];
    final plan = ask('p9', 'plan', more: {'title': 'Plan', 'body': '# Plan\n\n1. Read `cart.py`\n2. Fix it', 'cut': true});
    await show(t, ListView(children: [AskCard(plan, label: 'shop', onAnswer: (b) async => (sent..add(b)).isNotEmpty)]), height: 600);
    expect(find.textContaining('Too long to show completely'), findsOneWidget);
    await shoot(t, 'plan');
    await t.tap(find.text('Change it'));
    await t.pumpAndSettle();
    await t.enterText(find.byType(TextField), 'tests first');
    await t.pumpAndSettle();
    await t.tap(find.text('Send back'));
    await t.pumpAndSettle();
    await t.tap(find.text('Approve the plan'));
    await t.pumpAndSettle();
    expect(sent, [{'ask': 'p9', 'yes': false, 'say': 'tests first'}, {'ask': 'p9', 'yes': true}]);
  });

  testWidgets('sessions: a tap opens one, and a new one starts in a trusted folder', (t) async {
    final (m, api) = await open(controlled());
    await show(t, live(m, SessionsScreen.new), height: 1100);
    await shoot(t, 'sessions-control');
    await t.tap(find.text('Start or reopen a session'));
    await t.pumpAndSettle();
    await shoot(t, 'start');
    expect(find.textContaining('سبد خرید'), findsOneWidget);
    await t.tap(find.text('Folder'));
    await t.pumpAndSettle();
    await t.tap(find.text('api').last);
    await t.pumpAndSettle();
    await t.enterText(find.byType(TextField), 'List the files');
    api.says['session-new'] = {'message': 'Started in api', 'id': 's1'};
    await t.tap(find.widgetWithText(FilledButton, 'Start'));
    await settle(t);
    expect(did(api), 'session-new {folder: /home/me/api, text: List the files}');
    expect(find.text('Message Claude'), findsOneWidget, reason: 'and there it is');
  });

  testWidgets('interrupted sessions: one or all are dismissed', (t) async {
    final (m, api) = await open(controlled()
      ..['orphans'] = [{'id': 's8', 'label': 'Crashed one', 'updated': 1}]);
    await show(t, live(m, SessionsScreen.new), height: 1400);
    await shoot(t, 'interrupted');
    await t.tap(find.byTooltip('Dismiss').first);
    await t.pumpAndSettle();
    await t.tap(find.text('Dismiss all'));
    await t.pumpAndSettle();
    expect(did(api), 'dismiss {id: s9}', reason: 'all of them: it asks first');
    await t.tap(find.text('Dismiss'));
    await t.pumpAndSettle();
    expect(did(api), 'dismiss {id: s9}\ndismiss {all: true}');
    final (old, _) = await open(controlled()..remove('dismiss'));
    await show(t, live(old, SessionsScreen.new), height: 1400);
    expect(find.byTooltip('Dismiss'), findsNothing, reason: 'an older computer cannot');
    expect(find.text('Resume'), findsOneWidget);
  });

  testWidgets('off at the computer: the list says how to turn it on', (t) async {
    final (m, _) = await open(status()..['remote'] = {'on': false, 'ready': false, 'asks': <Map>[]});
    await show(t, live(m, SessionsScreen.new), height: 1100);
    expect(find.textContaining('claude-lock phone control on'), findsOneWidget);
    expect(find.text('Start or reopen a session'), findsNothing);
  });

  testWidgets('not you: nothing is shown and nothing is sent', (t) async {
    guard.says = '';
    final (m, api) = await open(controlled([approval()]));
    await show(t, live(m, SessionsScreen.new), height: 1400);
    await t.tap(find.text('Approve').first);
    await t.pumpAndSettle();
    await t.tap(find.text('Review'));
    await t.pumpAndSettle();
    await t.tap(find.text('Start or reopen a session'));
    await t.pumpAndSettle();
    expect(guard.asked, 3);
    expect(api.done, isEmpty);
    expect(api.session.opened, 0);
    expect(find.text('Start a session'), findsNothing);
    guard.says = null;
    await t.tap(find.text('Approve').first);
    await t.pumpAndSettle();
    await t.tap(find.text('Approve').first);
    await t.pumpAndSettle();
    expect(guard.asked, 4, reason: 'once is enough for a while');
    expect(api.done.length, 2);
    guard.lock();
    await t.tap(find.text('Approve').first);
    await t.pumpAndSettle();
    expect(guard.asked, 5);
  });

  testWidgets('the lock is not switched off by somebody else', (t) async {
    guard.says = '';
    await show(t, ListView(children: const [GuardSection()]), height: 400);
    await t.tap(find.byType(Switch));
    await t.pumpAndSettle();
    expect(await guard.enabled(), isTrue);
    expect(t.widget<Switch>(find.byType(Switch)).value, isTrue);
    guard.says = null;
    await t.tap(find.byType(Switch));
    await t.pumpAndSettle();
    expect(await guard.enabled(), isFalse);
  });

  testWidgets('Markdown: whatever Claude writes, half finished or broken, is shown', (t) async {
    expect(directionOf('سلام API'), TextDirection.rtl);
    expect(directionOf('VPN داره دوباره بالا میاد'), TextDirection.rtl);
    expect(directionOf('`git push origin main` رو بزن'), TextDirection.rtl);
    expect(directionOf('Claude goes through amr-آلمان now'), TextDirection.ltr);
    expect(directionOf('1. «سلام»'), TextDirection.rtl);
    const odd = ['', '```', '```\nopen', '|', '| a |', '|---|', '| a | b |\n|---|', '**', '*a', '`', '[x](', '# ', '- ', '> ', '1.', '| a |\n| b | c |', '***\n\n---', '\u202b'];
    final r = Random(4);
    final all = [...odd, for (var i = 0; i < 150; i++) List.generate(r.nextInt(12), (_) => [...odd, '\n', ' ', 'سلام', 'text', '\n\n'][r.nextInt(odd.length + 5)]).join()];
    for (final (i, s) in all.indexed) {
      await t.pumpWidget(MaterialApp(home: Scaffold(body: SingleChildScrollView(key: ValueKey(i), child: Markdown(s)))));
      expect(t.takeException(), isNull, reason: s);
    }
  });

  testWidgets('narrow phone with large text: nothing overflows', (t) async {
    t.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(t.platformDispatcher.clearTextScaleFactorTestValue);
    final (m, _) = await open(controlled([question(), approval()]));
    await show(t, live(m, (m) => Overview(m, onSessions: () {})), width: 320, height: 9000);
    expect(t.takeException(), isNull);
    await show(t, live(m, SessionsScreen.new), width: 320, height: 9000);
    expect(t.takeException(), isNull);
    await show(t, StartScreen(m), width: 320, height: 3000);
    expect(t.takeException(), isNull);
    for (final now in <Map<String, Object?>>[
      {'asks': [question()], 'status': 'waiting'},
      {'queued': [{'id': '1-a', 'text': 'a long message that waits in the line', 'at': 1}]},
      {'reach': 'no', 'status': 'idle'},
      {'running': false},
    ]) {
      await conversation(t, now: now, width: 320, height: 640);
      expect(t.takeException(), isNull, reason: '$now');
    }
  });
}
