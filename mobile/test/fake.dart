// A computer that answers like the real API, for the screens.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:claude_lock/api.dart';
import 'package:claude_lock/attach.dart';
import 'package:claude_lock/background.dart';
import 'package:claude_lock/dictate.dart';
import 'package:claude_lock/guard.dart';
import 'package:claude_lock/phone_checks.dart';

final computer = Computer(
    deviceId: 'dev1', name: 'desk', hosts: ['192.168.1.5', '100.64.0.2'], port: 8743, token: 't', fingerprint: 'f', lastHost: '192.168.1.5');

double get _now => DateTime.now().millisecondsSinceEpoch / 1000;

Map<String, dynamic> status() => jsonDecode(jsonEncode({
      'health': {'level': 'ok', 'title': 'Locked & live', 'detail': ''},
      'lock': 'on', 'rule': true, 'hosts': true, 'env': true,
      'watchdog': {'active': true, 'enabled': true},
      'watchdog_view': {'level': 'ok', 'text': 'armed · freeze on drop · checked 2s ago'},
      'profile': {'id': 28, 'name': 'Frankfurt', 'type': 'VLESS', 'server': '203.0.113.7', 'bound': ''},
      'link_lock': null, 'link_name': '', 'killswitch': true, 'ks_label': 'Kernel kill-switch', 'direct': 0,
      'exit': {'at': _now, 'ok': true, 'ip': '203.0.113.9', 'country': 'DE', 'colo': 'FRA', 'bad': false},
      'prompts': [{'id': 'p1', 'label': 'api server', 'question': 'Run: npm run migrate?'}],
      'interrupted': [{'id': 's9', 'label': 'Write the docs', 'why': 'frozen too long', 'killed': _now - 900}],
      'orphans': [], 'dismiss': true,
      'connect': '', 'port_open': true, 'throne_running': true, 'throne_installed': true, 'default_iface': 'enp1s0',
      'links': [
        {'iface': 'enp1s0', 'kind': 'ethernet', 'connected': true, 'ip': '192.168.1.5', 'name': 'home', 'signal': null},
        {'iface': 'wlp2s0', 'kind': 'wifi', 'connected': true, 'ip': '192.168.1.6', 'name': 'home-5G', 'signal': 84},
      ],
      'claude_conns': {'enp1s0': 12},
      'sessions': [
        {'pid': 11, 'id': 's1', 'cwd': '/home/me/projects/shop', 'label': 'Fix the checkout', 'where': 'VS Code', 'status': 'busy',
          'frozen': false, 'started': _now - 4000, 'context': 91000, 'tokens_out': 12000, 'model': 'opus', 'last_prompt': 'fix it'},
        {'pid': 12, 'id': 's2', 'cwd': r'C:\Users\me\api', 'label': 'Review', 'where': 'terminal', 'status': 'idle',
          'frozen': false, 'started': _now - 100, 'context': 9000, 'tokens_out': 200, 'model': 'sonnet', 'last_prompt': ''},
      ],
      'proxy': {'ok': true, 'ms': 212.4, 'error': ''},
      'telegram': {'bot': 'my_lock_bot', 'alerts': true, 'listen': false, 'error': '', 'has_token': true, 'chats': ['42']},
      'tokens': {'enabled': true, 'mode': 'auto', 'profile': 'balanced', 'others': [], 'requests': 60, 'saved': 37, 'mean': 90000,
        'baseline': 180000, 'compactions': 3, 'fresh': true, 'five_hour': 41, 'seven_day': 12},
      'learn': {'enabled': true, 'mode': 'on', 'others': [], 'in_use': 1, 'waiting': 1, 'sessions': 9,
        'trend': {'first': 2.5, 'lately': 0.8},
        'rules': [
          {'id': 'r1', 'text': 'Answer in short sentences', 'scope': 'general', 'inUse': true, 'pinned': true},
          {'id': 'r2', 'text': 'Run the tests before saying done', 'scope': 'shop', 'inUse': false},
        ]},
      'busy': null, 'addresses': ['192.168.1.5'], 'device': 'dev1', 'version': '1.3.0', 'platform': 'linux',
      'settings': {'on_drop': 'freeze', 'freeze_max': 600, 'auto_resume': true, 'failover_profiles': [3], 'failover_after': 60, 'kill_switch': true,
        'auto_connect': true, 'daily_report': true, 'daily_report_hour': 21},
    })) as Map<String, dynamic>;

Map<String, dynamic> _json(Object o) => jsonDecode(jsonEncode(o)) as Map<String, dynamic>;

const colours = {
  'question': 'Which colours?',
  'header': 'Colour',
  'multiSelect': true,
  'options': [
    {'label': 'Red', 'description': 'Like the old shop'},
    {'label': 'Blue', 'description': 'Calm'},
    {'label': 'Green', 'description': 'Fresh'},
  ],
};
const database = {
  'question': 'کدام پایگاه داده؟',
  'header': 'DB',
  'options': [
    {'label': 'SQLite', 'description': 'یک فایل، بدون سرور'},
    {'label': 'Postgres', 'description': 'For many writers', 'preview': 'CREATE TABLE orders (\n  id serial\n);'},
  ],
};

Map<String, dynamic> ask(String id, String kind, {String session = 's1', Map<String, Object?> more = const {}}) => _json({
      'id': id, 'session': session, 'label': 'Fix the checkout', 'cwd': '/home/me/projects/shop', 'kind': kind, 'tool': 'Bash', 'at': _now,
      'title': 'Run a command', 'detail': '', 'body': '', 'edits': <Map>[], 'cut': false, 'questions': null, 'always': <Map>[], 'announced': true,
      ...more,
    });

Map<String, dynamic> question([String id = 'q1']) => ask(id, 'question', more: {'title': 'Which colours?', 'questions': [colours, database]});
Map<String, dynamic> approval([String id = 'a1']) => ask(id, 'approval', more: {
      'title': 'Remove the old build', 'body': 'rm -rf build && npm run build',
      'always': [{'n': 0, 'label': 'Always allow Bash(npm run build) in this project'}],
    });

/// A computer where session control is on.
Map<String, dynamic> controlled([List<Map> asks = const []]) => status()
  ..['files'] = true
  ..['remote'] = {'on': true, 'ready': true, 'asks': asks}
  ..['prompts'] = [
    for (final a in asks)
      if (a['kind'] != 'question') {'id': a['id'], 'key': a['id'], 'label': a['label'], 'question': a['title'], 'ask': true, 'session': a['session']},
    {'id': 'p1', 'label': 'api server', 'question': 'Do you trust this folder?'},
  ];

Map<String, dynamic> job(String id, String now, {Map<String, Object?> more = const {}}) => _json({
      'id': 'task-$id', 'folder': '/home/me/projects/shop', 'name': 'shop', 'text': 'Fix the cart\nand its tests', 'title': 'Fix the cart and its tests', 'own': false,
      'plan': false, 'state': now == 'asks' || now == 'frozen' ? 'running' : now, 'now': now, 'note': '', 'why': '', 'created': _now - 900, 'started': now == 'waiting' ? null : _now - 600,
      'ended': const ['done', 'failed', 'stopped'].contains(now) ? _now - 60 : null, 'session': now == 'waiting' ? null : 's1', 'branch': null, 'commits': null, 'loose': null,
      'open': now != 'waiting', 'copy': false, ...more,
    });

/// One conversation on that computer.
class FakeSession {
  List<Map> items = [
    {'at': 900, 'n': 0, 'k': 'user', 't': 1, 'via': 'you', 'text': 'Fix the checkout, please', 'cut': false},
    {'at': 950, 'n': 0, 'k': 'claude', 't': 2, 'text': '## What I found\n\nThe **total** was rounded `twice`:\n\n- in the cart\n- in the invoice\n\n| Where | Off by |\n|---|---|\n| Cart | 0.01 |\n\n```\nround(round(x, 2), 2)\n```', 'cut': false},
    {'at': 1000, 'n': 0, 'k': 'tool', 't': 3, 'id': 't1', 'tool': 'Edit', 'title': 'Edit cart.py', 'detail': '/home/me/projects/shop/cart.py', 'body': '',
      'edits': [{'old': 'round(round(x, 2), 2)', 'new': 'round(x, 2)'}], 'cut': false},
    {'at': 1050, 'n': 0, 'k': 'result', 't': 4, 'id': 't1', 'text': 'The file was updated', 'cut': false, 'bad': false},
    {'at': 1100, 'n': 0, 'k': 'user', 't': 5, 'via': 'phone', 'text': 'حالا تست‌ها را اجرا کن', 'cut': false},
    {'at': 1150, 'n': 0, 'k': 'tool', 't': 6, 'id': 't2', 'tool': 'Bash', 'title': 'Run the tests', 'detail': '', 'body': 'pytest -q', 'edits': <Map>[], 'cut': false},
  ];
  int first = 900, next = 1200;
  bool more = true;
  int opened = 0;
  Map<String, dynamic> state = {
    'id': 's1', 'running': true, 'pid': 11, 'cwd': '/home/me/projects/shop', 'status': 'busy', 'waiting_for': '', 'frozen': false,
    'where': 'VS Code', 'reach': 'turns', 'movable': true, 'asks': <Map>[], 'queued': <Map>[],
  };
  Completer<Map>? _open;
  final List<String> waits = [];

  Map get page => _json({'items': items, 'first': first, 'next': next, 'more': more, 'state': state, 'sign': 'x', 'label': 'Fix the checkout'});

  /// Something happened at the computer: the phone's open request is answered.
  void push({List<Map> items = const [], Map<String, Object?> now = const {}, bool reset = false}) {
    state = {...state, ...now};
    next += 10 * items.length;
    _open!.complete(_json({'items': items, 'next': next, 'state': state, 'sign': 'x$next', if (reset) 'reset': true}));
    _open = null;
  }

  void fail(ApiError e) {
    final c = _open!;
    _open = null;
    c.completeError(e);
  }

  Future<Map> get(String path) {
    final u = Uri.parse(path);
    if (u.path.endsWith('/wait')) {
      waits.add('${u.queryParameters['at']}');
      return (_open = Completer<Map>()).future;
    }
    if (u.path.endsWith('/item')) return Future.value({'k': 'result', 'text': 'Everything, all of it'});
    if (u.queryParameters['before'] != null) {
      return Future.value(_json({
        'items': [
          {'at': 10, 'n': 0, 'k': 'user', 't': 0, 'via': 'you', 'text': 'The very first message', 'cut': false},
          {'at': 20, 'n': 0, 'k': 'note', 't': 0, 'text': 'Conversation summarised'},
        ],
        'first': 10, 'next': 30, 'more': false, 'state': state, 'sign': 'x', 'label': 'Fix the checkout',
      }));
    }
    opened++;
    return Future.value(page);
  }
}

/// What git says about the shop. Marks change like the files do.
Map<String, dynamic> changed({List<Map>? files, Map<String, Object?> more = const {}}) => _json({
      'git': true, 'folder': '/home/me/projects/shop', 'name': 'shop', 'branch': 'main', 'hidden': 0, 'working': false, 'title': '', 'own': false,
      'files': files ??
          [
            changedFile('src/cart/total.py', mine: true, add: 12, del: 4),
            changedFile('README.md', add: 1),
            changedFile('src/new.py', kind: 'new', add: 30),
            changedFile('old/unused.py', kind: 'deleted', del: 80),
            changedFile('logo.png', binary: true),
            changedFile('libs/inner/', kind: 'new', fixed: 'A git project of its own'),
          ],
      'commits': [
        {'id': 'a' * 40, 'at': _now - 3600, 'subject': 'Round once', 'new': true},
        {'id': 'b' * 40, 'at': _now - 90000, 'subject': 'سبد خرید', 'new': false},
      ],
      'kept': <Map>[], 'why': {'commit': '', 'back': ''}, ...more,
    });

Map changedFile(String path, {String kind = 'changed', bool mine = false, int add = 0, int del = 0, bool binary = false, String fixed = '', String mark = 'm1'}) =>
    {'path': path, 'kind': kind, 'fixed': fixed, 'binary': binary, 'add': add, 'del': del, 'mark': fixed.isEmpty ? mark : '', 'mine': mine};

/// The recognizer of the phone, spoken to by the test.
class FakeDictation extends Dictation {
  FakeDictation({this.there = true, this.saved = 'en-US'});
  final bool there;
  String? saved;
  String? started; // the language it listens for
  int stopped = 0, cancelled = 0;
  late void Function(String, bool) hear;
  late void Function(String) end;
  @override
  Future<bool> available() async => there;
  @override
  Future<String?> start(String language, {required void Function(String text, bool done) onText, required void Function(String why) onEnd}) async {
    started = language;
    hear = onText;
    end = onEnd;
    return null;
  }

  @override
  Future<void> stop() async => stopped++;
  @override
  Future<void> cancel() async => cancelled++;
  @override
  Future<String?> language() async => saved;
  @override
  Future<void> setLanguage(String l) async => saved = l;
}

/// The phone's own lock.
class FakeGuard extends Guard {
  FakeGuard([this.says]);
  String? says; // null: it is you
  int asked = 0;
  @override
  Future<String?> ask() async {
    asked++;
    return says;
  }
}

class FakeApi extends Api {
  FakeApi([Map<String, dynamic>? s, Computer? of]) : st = s ?? status(), super(of ?? computer);
  Map<String, dynamic> st;
  ApiError? fails;
  final List<(String, Map<String, dynamic>)> done = [];
  final FakeSession session = FakeSession();
  Map line = {'paused': false, 'at_once': 2, 'tasks': <Map>[]};
  List<Map> projects = [
    {'path': '/home/me/projects/shop', 'name': 'shop', 'in': '/home/me/projects', 'branch': 'main', 'git': true, 'used': _now - 60, 'trusted': true},
    {'path': '/home/me/api', 'name': 'api', 'in': '/home/me', 'branch': '', 'git': false, 'used': _now - 9000, 'trusted': true},
    {'path': '/home/me/projects/blog', 'name': 'blog', 'in': '/home/me/projects', 'branch': 'dev', 'git': true, 'used': _now - 90000, 'trusted': false},
  ];
  Map review = {
    'id': 'task-1', 'review': 'open', 'own': true, 'head': 'b' * 40, 'into': 'main', 'why': '', 'undo': '',
    'tests': {'state': 'ok', 'command': 'pytest -q', 'output': '12 passed in 0.8s', 'stale': false},
    'files': {'list': [changedFile('src/cart/total.py', add: 12, del: 3), changedFile('tests/test_total.py', add: 30, del: 0)], 'hidden': 0},
    'commits': [{'id': 'c' * 40, 'at': _now - 100, 'subject': 'Round once', 'new': true}],
  };
  Map routes = {
    'on': true, 'at': _now - 60, 'suggest': null,
    'profiles': [
      {'id': 3, 'name': 'Paris', 'current': false, 'up': .998, 'minutes': 1200, 'ms': 190, 'answers': true, 'answer_ms': 22, 'why': '', 'country': 'FR'},
      {'id': 28, 'name': 'Frankfurt', 'current': true, 'up': .85, 'minutes': 300, 'ms': 514, 'answers': true, 'answer_ms': 20, 'why': '', 'country': 'DE'},
      {'id': 5, 'name': 'Oslo Hysteria', 'current': false, 'up': null, 'minutes': 0, 'ms': null, 'answers': null, 'answer_ms': null, 'why': 'not measured (UDP)', 'country': ''},
      {'id': 4, 'name': 'Oslo', 'current': false, 'up': .4, 'minutes': 20, 'ms': 900, 'answers': false, 'answer_ms': null, 'why': 'its server does not answer', 'country': 'NO'},
    ],
  };
  Map? tailscale; // null: an older computer
  Map changes = changed();
  Map file = {
    'path': 'src/cart/total.py', 'kind': 'changed', 'fixed': '', 'cut': false, 'binary': false, 'mark': 'm1', 'note': '',
    'hunks': [
      {'old': 9, 'new': 9, 'head': 'def total(cart):', 'lines': [' ', '     """What the cart costs."""', '-    return round(round(x, 2), 2)', '+    return round(sum(i.price * i.count for i in cart), 2)  # once is enough, and that is why', '+', '+    # یک بار کافی است']},
      {'old': 40, 'new': 42, 'head': '', 'lines': [' end', r'\ No newline at end of file']},
    ],
  };
  List<Map> prompts = [
    {'id': '00000001', 'name': 'My review', 'text': 'Review it the way I like it'},
    {'id': '00000002', 'name': 'تست', 'text': 'تست‌ها را اجرا کن'},
  ];
  final List<String> asked = [];
  final Map<String, Map> says = {}; // what an action answers

  @override
  Api fork() => this;

  @override
  Future<dynamic> get(String path, {Duration timeout = const Duration(seconds: 20)}) async {
    if (fails != null) throw fails!;
    if (path == '/v1/session/start') {
      return _json({
        'folders': [
          {'path': '/home/me/projects/shop', 'name': 'shop', 'used': _now},
          {'path': '/home/me/api', 'name': 'api', 'used': 0},
        ],
        'past': [
          {'id': 's7', 'label': 'سبد خرید را بازنویسی کن', 'cwd': '/home/me/projects/shop', 'updated': _now - 7200, 'last_prompt': 'x'},
        ],
      });
    }
    if (path.startsWith('/v1/session')) return session.get(path);
    if (path == '/v1/status') return st;
    if (path.startsWith('/v1/change') || path == '/v1/prompts') asked.add(path);
    if (path == '/v1/prompts') return _json({'prompts': prompts});
    if (path.startsWith('/v1/change?')) return _json(file);
    if (path.contains('&commit=')) {
      return _json({'id': 'a' * 40, 'at': _now - 3600, 'by': 'Me', 'text': 'Round once\n\nTwice was wrong.', 'hidden': 0, 'files': [changedFile('src/cart/total.py', add: 2, del: 1)]});
    }
    if (path.startsWith('/v1/changes?')) return _json(changes);
    if (path == '/v1/tailscale') return tailscale ?? (throw ApiError('unknown path', code: 404));
    if (path == '/v1/tasks') return _json(line);
    if (path.startsWith('/v1/review?')) return _json({...review, 'id': Uri.parse(path).queryParameters['id']});
    if (path == '/v1/routes') return _json(routes);
    if (path.startsWith('/v1/projects')) return _json({'projects': projects});
    if (path.startsWith('/v1/project?')) {
      final p = projects.firstWhere((p) => p['path'] == Uri.parse(path).queryParameters['path']);
      return _json({
        ...p,
        'work': p['git'] == true ? {'git': true, 'branch': 'main', 'remote': 'ahead 2', 'changed': 3, 'commit': 'Round once', 'commit_at': _now - 3600, 'commits': true} : {'git': false},
        'sessions': [{'id': 's1', 'status': 'busy', 'frozen': false, 'cwd': p['path'], 'label': 'Fix the checkout'}],
        'past': [{'id': 's7', 'label': 'سبد خرید را بازنویسی کن', 'cwd': p['path'], 'updated': _now - 7200, 'last_prompt': 'x'}],
      });
    }
    if (path == '/v1/profiles') {
      return jsonDecode('[{"id":28,"name":"Frankfurt","group":"Main","proto":"VLESS","server":"203.0.113.7","current":true},'
          '{"id":3,"name":"Paris","group":"Main","proto":"VLESS","server":"203.0.113.8","current":false},'
          '{"id":4,"name":"Oslo","group":"Spare","proto":"Trojan","server":"203.0.113.10","current":false}]');
    }
    if (path == '/v1/usage') {
      if (st['connect'] == null) throw ApiError('unknown path', code: 404);
      return jsonDecode('{"days":["2026-12-23","2026-12-24","2026-12-25","2026-12-26","2026-12-27","2026-12-28","2026-12-29"],'
          '"daily":[0,120000,0,645000,4600000,5200000,2100000],"used":12665000,"cached":244500000,"projects":['
          '{"name":"shop","used":8100000,"cached":184000000},{"name":"api","used":4565000,"cached":60500000}]}');
    }
    if (path == '/v1/devices') return jsonDecode('[{"id":"dev1","name":"My phone","last_seen":1},{"id":"dev2","name":"Old phone","last_seen":0}]');
    if (path.startsWith('/v1/events')) {
      return jsonDecode(jsonEncode([for (var i = 0; i < 12; i++) {'t': _now - i * 700, 'kind': i.isEven ? 'up' : 'down', 'msg': 'Event $i'}]));
    }
    return jsonDecode(jsonEncode({
      'uptime': .9971, 'median_ms': 214, 'p95_ms': 640.5, 'drops': 1,
      'hourly': [for (var i = 0; i < 24; i++) {'up': i == 5 ? .92 : 1.0, 'ms': 200 + i * 5}],
      'profiles': [{'name': 'Frankfurt', 'checks': 900, 'ms': 214, 'up': .9971}],
    }));
  }

  @override
  Future<Map> action(String name, [Map<String, dynamic> body = const {}]) async {
    if (fails != null) throw fails!;
    done.add((name, body));
    return says[name] ?? {'message': 'Done', if (name == 'telegram-detect') 'chats': [{'id': '77', 'name': 'Me'}]};
  }

  final List<(String, String)> uploads = [];
  @override
  Future<Map> upload(File file, String name, String key) async {
    if (fails != null) throw fails!;
    uploads.add((name, key));
    return {'id': key, 'name': name};
  }

  @override
  Future<Probe> probe(String host) async => host.startsWith('192') ? Probe(host, why: 'No answer') : Probe(host, ms: 31);
}

class FakePicker extends Picker {
  @override
  Future<List<Attachment>> photos() async => [Attachment('cart.jpg', '/p/cart.jpg', 5000), Attachment('huge.png', '/p/huge.png', 31 << 20)];
  @override
  Future<List<Attachment>> files() async => [Attachment('یک صورتحساب با نامی خیلی خیلی طولانی.pdf', '/p/b.pdf', 9000)];
}

class FakeChecks extends PhoneChecks {
  static final List<String> opened = [];
  const FakeChecks({this.all, this.error, this.apps = const [], this.vpn = true, this.result = Leak.safe, this.country = 'DE', this.goes});
  final Way? goes;
  @override
  Future<Way?> way() async => goes;
  @override
  Future<String> ownVpn(String package) async {
    opened.add('own:$package');
    return package == 'throne' ? 'on' : 'opened';
  }

  final List<VpnApp> apps;
  final bool? all;
  final String? error; // why claude.ai is not reached
  @override
  Future<bool?> carriesAll() async => all;
  @override
  Future<bool?> hasApp(String package) async => apps.any((a) => a.package == package);
  @override
  bool get canOpenVpn => true;
  @override
  Future<List<VpnApp>> vpnApps() async => apps;
  @override
  Future<void> openApp(String package) async => opened.add(package);
  @override
  Future<bool> exitNode(String node) async {
    opened.add('exit:$node');
    return node != 'stuck';
  }

  @override
  Future<void> openVpnSettings() async => opened.add('settings');
  final bool vpn;
  final Leak result;
  final String country;
  @override
  Future<Exit> exit(String domain) async =>
      error != null ? Exit(error: error) : domain == 'clau.de' ? const Exit(error: 'No answer in time') : Exit(ip: '203.0.113.9', country: country, colo: 'FRA');
  @override
  Future<bool> vpnOn() async => vpn;
  @override
  Future<Leak> leak() async => result;
}

class FakeBackground extends Background {
  bool on = false, refuse = false;
  final List<String> opened = [];
  @override
  Future<Map<String, bool>> state() async => {'watching': on, 'notifications': !refuse, 'battery': false, 'widget': true, 'tile': true};
  @override
  Future<Map<String, bool>> watch(bool want) async {
    on = want && !refuse;
    return state();
  }

  @override
  Future<void> open(String what) async => opened.add(what);
}
