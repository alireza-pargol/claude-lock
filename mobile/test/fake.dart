// A computer that answers like the real API, for the screens.
import 'dart:convert';

import 'package:claude_lock/api.dart';
import 'package:claude_lock/background.dart';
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
      'orphans': [],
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

class FakeApi extends Api {
  FakeApi([Map<String, dynamic>? s]) : st = s ?? status(), super(computer);
  Map<String, dynamic> st;
  ApiError? fails;
  final List<(String, Map<String, dynamic>)> done = [];

  @override
  Future<dynamic> get(String path) async {
    if (fails != null) throw fails!;
    if (path == '/v1/status') return st;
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
    return {'message': 'Done', if (name == 'telegram-detect') 'chats': [{'id': '77', 'name': 'Me'}]};
  }

  @override
  Future<Probe> probe(String host) async => host.startsWith('192') ? Probe(host, why: 'No answer') : Probe(host, ms: 31);
}

class FakeChecks extends PhoneChecks {
  static final List<String> opened = [];
  const FakeChecks({this.apps = const [], this.vpn = true, this.result = Leak.safe, this.country = 'DE'});
  final List<VpnApp> apps;
  @override
  bool get canOpenVpn => true;
  @override
  Future<List<VpnApp>> vpnApps() async => apps;
  @override
  Future<void> openApp(String package) async => opened.add(package);
  @override
  Future<void> openVpnSettings() async => opened.add('settings');
  final bool vpn;
  final Leak result;
  final String country;
  @override
  Future<Exit> exit(String domain) async =>
      domain == 'clau.de' ? const Exit(error: 'No answer in time') : Exit(ip: '203.0.113.9', country: country, colo: 'FRA');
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
