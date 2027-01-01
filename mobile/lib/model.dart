// One paired computer as the screens see it: polled while the app is open, one action at a time.
import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';

class ComputerModel extends ChangeNotifier {
  ComputerModel(this.computer, {Api? api, this.onSaved}) : api = api ?? Api(computer);

  final Computer computer;
  final Api api;
  final VoidCallback? onSaved; // the computer's addresses changed: save them
  bool front = true; // on screen; the others are asked less often, and only for their state
  bool several = false; // more than one computer is paired: screens then say which one they are about

  Map<String, dynamic>? st;
  Map<String, dynamic>? hist;
  Map<String, dynamic>? usage; // tokens per day and project; null from a computer that does not count them
  Map taskLine = const {}; // tasks for projects (1.8.0 and later); empty when there are none
  List<Map>? myPrompts; // ready-made ones of your own (1.9.0 and later); null: not asked yet
  String? openStep; // the first step of its Tailscale setup that is not done
  List<Map> events = [];
  List<Map>? profiles;
  List<Map> devices = [];
  String? error;
  bool unpaired = false;
  int failures = 0; // in a row: one missed poll on a shaky network is not worth an alarm
  int? ms; // how long the last status took to arrive
  String? busy; // the action that is running, in words

  /// What the user just asked for, shown at once while the computer works on it.
  final Map<String, Object?> _wanted = {};
  Timer? _timer;
  DateTime _slowAt = DateTime(2000), _wayAt = DateTime(2000);
  String? _lastHost;
  bool _polling = false, _gone = false;

  void start() {
    _timer?.cancel();
    refresh();
    _timer = Timer.periodic(Duration(seconds: front ? 4 : 10), (_) => refresh());
  }

  void stop() => _timer?.cancel();

  @override
  void dispose() {
    _gone = true;
    stop();
    api.close();
    super.dispose();
  }

  void _tell() {
    if (!_gone) notifyListeners();
  }

  Future<void> refresh({bool all = false}) async {
    if (_polling && !all) return; // a slow answer must not pile up polls
    _polling = true;
    try {
      final t0 = DateTime.now();
      final s = (await api.get('/v1/status')) as Map<String, dynamic>;
      ms = DateTime.now().difference(t0).inMilliseconds;
      st = s;
      error = null;
      unpaired = false;
      failures = 0;
      if (api.learnAddresses(s['addresses'] as List?) || computer.lastHost != _lastHost) {
        _lastHost = computer.lastHost;
        onSaved?.call();
      }
      if (s['tasks'] == null) {
        taskLine = const {};
      } else {
        try {
          taskLine = (await api.get('/v1/tasks')) as Map;
        } on ApiError catch (_) {
          // switched off this moment: the next status says so
        }
      }
      _tell();
      if (all || DateTime.now().difference(_wayAt).inSeconds > 60) {
        _wayAt = DateTime.now();
        await _learnWay();
      }
      if (all || front && DateTime.now().difference(_slowAt).inSeconds > 60) {
        _slowAt = DateTime.now();
        hist = (await api.get('/v1/history')) as Map<String, dynamic>;
        events = ((await api.get('/v1/events?n=60')) as List).cast<Map>();
        if (complete) devices = ((await api.get('/v1/devices')) as List).cast<Map>();
        _tell();
        try {
          usage = (await api.get('/v1/usage')) as Map<String, dynamic>;
          _tell();
        } on ApiError catch (_) {
          // an older computer, or it cannot read them: nothing to show
        }
      }
    } on ApiError catch (e) {
      failures++;
      unpaired = e.unpaired;
      // keep showing the last good data; say so only when it keeps failing
      if (e.unpaired || failures >= 3 || st == null) error = e.message;
      _tell();
    } finally {
      _polling = false;
    }
  }

  /// Whether this phone can go out through it: kept, because it is needed when the computer cannot be asked.
  Future<void> _learnWay() async {
    try {
      final t = await api.get('/v1/tailscale') as Map;
      final steps = (t['steps'] as List? ?? const []).cast<Map>();
      openStep = steps.where((x) => x['done'] != true && x['key'] != 'phone').firstOrNull?['title'] as String?;
      final ready = t['exit'] == true && t['offered'] == true && steps.every((x) => x['key'] != 'allow' || x['done'] == true);
      final node = ready ? '${t['name'] ?? ''}' : '';
      if (node != computer.node) {
        computer.node = node;
        onSaved?.call();
      }
      _tell();
    } on ApiError catch (_) {
      // an older computer, or it is gone this moment: what is known stays
    }
  }

  Future<List<Map>> loadProfiles() async {
    final l = ((await api.get('/v1/profiles')) as List).cast<Map>();
    profiles = l;
    _tell();
    return l;
  }

  Future<List<Map>> loadPrompts() async {
    final l = (((await api.get('/v1/prompts')) as Map)['prompts'] as List).cast<Map>();
    myPrompts = l;
    _tell();
    return l;
  }

  /// Runs an action and returns the computer's answer. [show] is drawn at once, until the result is in.
  Future<Map> act(String name, {Map<String, dynamic> body = const {}, String? label, Map<String, Object?> show = const {}}) async {
    if (busy != null) throw ApiError('Wait for "$busy" to finish');
    busy = label ?? 'Working…';
    _wanted.addAll(show);
    _tell();
    try {
      return await api.action(name, body);
    } finally {
      await refresh(all: true);
      show.keys.forEach(_wanted.remove);
      busy = null;
      _tell();
    }
  }

  T want<T>(String key, T now) => _wanted.containsKey(key) ? _wanted[key] as T : now;

  // ---------- reading the status ----------
  Map<String, dynamic> get s => st ?? const {};

  /// The computer runs a version that knows everything this app can ask for.
  bool get complete => s['settings'] != null;
  bool get windows => s['platform'] == 'windows';
  /// For a dot beside its name.
  String get level => error != null ? 'off' : st == null ? 'busy' : '${health['level']}';
  Map get settings => (s['settings'] as Map?) ?? const {};
  Map get health => (s['health'] as Map?) ?? const {'level': 'off', 'title': '…', 'detail': ''};
  /// What the big button says; '' when there is nothing to do. Older computers do not send it.
  String get connectLabel {
    if (s['connect'] is String) return s['connect'] as String;
    if (st == null || s['throne_installed'] == false) return '';
    if (s['lock'] == 'off') return profile == null ? 'Choose a profile' : 'Connect';
    if (s['throne_running'] != true || (proxy != null && proxy!['ok'] != true)) return 'Connect';
    return s['lock'] == 'partial' ? 'Repair' : '';
  }

  /// The computer's lock action also starts Throne (1.4.0 and later).
  bool get connects => s['connect'] is String;
  Map? get profile => s['profile'] as Map?;
  Map? get proxy => s['proxy'] as Map?;
  Map? get exit => s['exit'] as Map?;
  Map get tokens => (s['tokens'] as Map?) ?? const {};
  Map get learn => (s['learn'] as Map?) ?? const {};
  Map get telegram => (s['telegram'] as Map?) ?? const {};
  int get direct => (s['direct'] as int?) ?? 0;
  String get killLabel => (s['ks_label'] as String?) ?? 'Kill-switch';
  List<Map> _list(String k) => ((s[k] as List?) ?? const []).cast<Map>();
  List<Map> get sessions => _list('sessions');

  /// Sessions can be controlled from here: switched on at the computer (1.6.0 and later know it at all).
  Map get remote => (s['remote'] as Map?) ?? const {};
  bool get controls => remote['on'] == true;

  /// Questions and approvals in full, answered with `session-answer`.
  List<Map> get asks => ((remote['asks'] as List?) ?? const []).cast<Map>();

  /// The computer knows projects and tasks.
  bool get givesTasks => controls && s['tasks'] != null;
  List<Map> get tasks => ((taskLine['tasks'] as List?) ?? const []).cast<Map>();

  /// The computer shows changes, and keeps prompts.
  bool get showsChanges => controls && s['changes'] == true;

  /// Finished tasks can be accepted, sent back or rejected.
  bool get reviews => controls && s['review'] == true;

  /// The computer ranks its profiles.
  bool get routes => s['route'] is Map;

  /// Another profile than the one in use, which keeps dropping: {id, name, drops, text}.
  Map? get better {
    final x = (s['route'] as Map?)?['suggest'] as Map?;
    return x == null || x['from'] != profile?['id'] ? null : x;
  }

  /// The computer takes files with a message.
  bool get takesFiles => controls && s['files'] == true;

  /// Approvals read from a screen: only yes or no. Those that are in [asks] as well are left out.
  List<Map> get prompts => _list('prompts').where((p) => p['ask'] != true || !controls).toList();
  List<Map> get links => _list('links');
  List<Map> get stopped => [
        ..._list('interrupted'),
        ..._list('orphans').map((o) => {...o, 'why': 'died while working', 'killed': o['updated']}),
      ];

  /// The computer can take sessions off that list.
  bool get dismisses => s['dismiss'] == true;
  bool get anyFrozen => sessions.any((x) => x['frozen'] == true);
  Map? link(String kind) => links.where((l) => l['kind'] == kind).firstOrNull;
  String? get linkLock => (s['link_lock'] as Map?)?['kind'] as String?;
  String profileName(Object? id) =>
      (profiles ?? const []).where((p) => p['id'] == id).firstOrNull?['name']?.toString() ?? 'Profile $id';

  /// Every part of the lock, with what repairs it.
  List<Check> get checks {
    if (st == null) return const [];
    final locked = s['lock'] != 'off';
    final ex = exit, p = proxy, wd = s['watchdog_view'] as Map?;
    final missing = [
      if (s['rule'] != true) 'route rule',
      if (s['hosts'] != true) 'hosts block',
      if (s['env'] != true) 'proxy setting',
      if ((s['watchdog'] as Map?)?['active'] != true) 'watchdog',
    ];
    final conns = ((s['claude_conns'] as Map?) ?? const {})
        .entries
        .map((e) => '${e.value} via ${e.key == '' ? 'default route' : e.key}')
        .join(', ');
    return [
      Check(Icons.lock_rounded, 'Claude lock',
          s['lock'] == 'on' ? 'Every part is in place' : locked ? 'Missing: ${missing.join(', ')}' : 'Off: Claude uses any route',
          s['lock'] == 'on' ? 'ok' : locked ? 'warn' : 'off',
          fix: s['lock'] == 'on' ? null : Fix(locked ? 'Repair' : 'Turn on', 'lock', {'on': true})),
      Check(Icons.apps_rounded, 'Throne',
          s['throne_installed'] == false ? 'Not found' : s['throne_running'] == true ? 'Running' : 'Not running',
          s['throne_running'] == true ? 'ok' : 'bad',
          fix: s['throne_running'] == true || s['throne_installed'] == false
              ? null
              : connects && locked
                  ? const Fix('Start', 'lock', {'on': true})
                  : const Fix('Start', 'restart-throne', {})),
      Check(Icons.swap_vert_rounded, 'Proxy',
          p == null ? 'Checking…' : p['ok'] == true ? 'Live · ${(p['ms'] as num?)?.round() ?? '—'} ms' : 'Down · ${p['error']}',
          p == null ? 'busy' : p['ok'] == true ? 'ok' : 'bad',
          fix: p == null || p['ok'] == true
              ? null
              : connects && locked
                  ? const Fix('Connect', 'lock', {'on': true})
                  : const Fix('Restart', 'restart-throne', {})),
      Check(Icons.place_rounded, 'Exit country',
          (ex?['ip'] ?? '') == ''
              ? 'Not checked yet'
              : '${ex!['country']} · ${ex['ip']}${ex['bad'] == true ? ' · blocked region' : ''}',
          (ex?['ip'] ?? '') == '' ? 'off' : ex!['bad'] == true ? 'bad' : 'ok',
          fix: (ex?['ip'] ?? '') == '' ? const Fix('Check', 'exit', {}) : null),
      Check(Icons.compare_arrows_rounded, 'Claude traffic',
          direct > 0 ? '$direct connection(s) bypass the proxy' : conns.isEmpty ? 'Nothing open right now' : conns,
          direct > 0 ? 'bad' : 'ok',
          fix: direct > 0 && s['killswitch'] != true ? const Fix('Block', 'killswitch', {'on': true}) : null),
      Check(Icons.shield_rounded, killLabel,
          s['killswitch'] == true ? 'Active: direct packets are rejected' : s['killswitch'] == false ? 'Not loaded' : 'On with the lock',
          s['killswitch'] == true ? 'ok' : s['killswitch'] == false ? 'warn' : 'off',
          fix: s['killswitch'] == false ? const Fix('Turn on', 'killswitch', {'on': true}) : null),
      if (wd != null) Check(Icons.monitor_heart_rounded, 'Watchdog', wd['text'].toString(), wd['level'].toString()),
      Check(Icons.smartphone_rounded, 'This phone', 'Connected to ${computer.lastHost ?? computer.hosts.first}${ms == null ? '' : ' · $ms ms'}',
          error == null ? 'ok' : 'bad'),
    ];
  }
}

class Fix {
  const Fix(this.label, this.action, this.body);
  final String label, action;
  final Map<String, dynamic> body;
}

class Check {
  const Check(this.icon, this.title, this.detail, this.level, {this.fix});
  final IconData icon;
  final String title, detail, level;
  final Fix? fix;
}
