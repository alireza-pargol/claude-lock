// One session, live: what Claude says and does, what it asks, and a line to write to it.
import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';

import 'api.dart';
import 'asks.dart';
import 'attach.dart';
import 'changes.dart';
import 'dictate.dart';
import 'guard.dart';
import 'markdown.dart';
import 'model.dart';
import 'prompts.dart';
import 'widgets.dart';

/// The conversation, kept up to date by one request that waits at the computer until something happens.
class SessionModel extends ChangeNotifier {
  SessionModel(this.api, this.id, {this.label = ''});
  final Api api;
  final String id;
  String label;

  List<Map> items = []; // oldest first, without results: those hang on their tool
  final Map<String, Map> results = {};
  Map state = const {};
  String? error; // why nothing new arrives right now
  bool refused = false; // the computer answered, and the answer is no
  bool loaded = false, more = false, loadingOlder = false;
  int _first = 0, _next = 0, _round = 0;
  String _sign = '';
  bool _gone = false, _open = false;

  bool get running => state['running'] == true;
  bool get frozen => state['frozen'] == true;
  bool get working => running && !frozen && (state['status'] == 'busy' || state['status'] == 'waiting');
  String get reach => '${state['reach'] ?? 'no'}';
  List<Map> get asks => ((state['asks'] as List?) ?? const []).cast<Map>();
  List<Map> get queued => ((state['queued'] as List?) ?? const []).cast<Map>();

  /// In words, for the line under the title.
  String get status => !loaded && error == null
      ? 'Opening…'
      : error != null
          ? refused
              ? 'Not available'
              : 'No connection, trying again…'
          : !running
              ? 'Not running'
              : frozen
                  ? 'Frozen'
                  : asks.isNotEmpty || state['status'] == 'waiting'
                      ? 'Waiting for you'
                      : state['status'] == 'busy'
                          ? 'Working…'
                          : 'Idle';

  void start() {
    if (_open || _gone) return;
    _open = true;
    _follow(++_round);
  }

  /// The app went to the background: nothing is asked meanwhile, and nothing is lost.
  void pause() {
    _open = false;
    _round++;
    api.close();
  }

  @override
  void dispose() {
    _gone = true;
    pause();
    super.dispose();
  }

  void _tell() {
    if (!_gone) notifyListeners();
  }

  Future<void> _follow(int round) async {
    bool mine() => !_gone && round == _round;
    var fails = 0;
    while (mine()) {
      try {
        if (!loaded) {
          final r = await api.get('/v1/session?id=$id') as Map;
          if (!mine()) return;
          items = [];
          results.clear();
          _add((r['items'] as List).cast<Map>());
          _first = r['first'] as int;
          _next = r['next'] as int;
          more = r['more'] == true;
          label = '${r['label'] ?? label}';
          _take(r);
          loaded = true;
        } else {
          final r = await api.get('/v1/session/wait?id=$id&at=$_next&sign=$_sign&s=25', timeout: const Duration(seconds: 45)) as Map;
          if (!mine()) return;
          if (r['reset'] == true) {
            loaded = false;
            continue;
          }
          _add((r['items'] as List).cast<Map>());
          _next = r['next'] as int;
          _take(r);
        }
        fails = 0;
        error = null;
        _tell();
      } on ApiError catch (e) {
        if (!mine()) return;
        error = e.message;
        refused = e.code != null;
        _tell();
        await Future<void>.delayed(Duration(seconds: min(15, 1 << min(fails++, 4))));
      }
    }
  }

  void _take(Map r) {
    state = r['state'] as Map;
    _sign = '${r['sign']}';
  }

  void _add(List<Map> l, {bool front = false}) {
    final fresh = <Map>[];
    for (final x in l) {
      if (x['k'] == 'result') {
        results['${x['id']}'] = x;
      } else {
        fresh.add(x);
      }
    }
    items = front ? [...fresh, ...items] : [...items, ...fresh];
  }

  Future<void> older() async {
    if (!loaded || !more || loadingOlder) return;
    loadingOlder = true;
    _tell();
    try {
      final r = await api.get('/v1/session?id=$id&before=$_first') as Map;
      _add((r['items'] as List).cast<Map>(), front: true);
      _first = r['first'] as int;
      more = r['more'] == true;
    } on ApiError catch (_) {
      // the next scroll tries again
    } finally {
      loadingOlder = false;
      _tell();
    }
  }

  Future<Map> full(Map x) async => await api.get('/v1/session/item?id=$id&at=${x['at']}&n=${x['n']}') as Map;
}

class SessionScreen extends StatefulWidget {
  const SessionScreen(this.m, {super.key, required this.id, this.label = ''});
  final ComputerModel m;
  final String id, label;

  /// After the phone knows it is you: a conversation is as private as the computer it is on.
  static Future<void> open(BuildContext context, ComputerModel m, String id, {String label = ''}) async {
    if (!await Guard.instance.pass(context) || !context.mounted) return;
    await Navigator.push(context, MaterialPageRoute(builder: (_) => SessionScreen(m, id: id, label: label)));
  }

  @override
  State<SessionScreen> createState() => _SessionScreenState();
}

class _SessionScreenState extends State<SessionScreen> with WidgetsBindingObserver {
  late final SessionModel s = SessionModel(widget.m.api.fork(), widget.id, label: widget.label);
  late final Api act = widget.m.api.fork(); // what you do must not wait behind the request that waits
  final text = TextEditingController();
  final attached = Attachments();
  final scroll = ScrollController();
  String nonce = number();
  String? doing;
  String? said; // what came of it: above the line you write in, not over it
  Timer? _saidFor;

  void _say(String t) {
    if (!mounted) return;
    _saidFor?.cancel();
    setState(() => said = t);
    if (!t.startsWith('✗')) _saidFor = Timer(const Duration(seconds: 6), () => mounted ? setState(() => said = null) : null);
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    s.start();
    scroll.addListener(() {
      if (scroll.position.extentAfter < 400) s.older();
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    s.dispose();
    act.close();
    _saidFor?.cancel();
    text.dispose();
    attached.dispose();
    scroll.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState st) => switch (st) {
        AppLifecycleState.resumed => s.start(),
        AppLifecycleState.paused || AppLifecycleState.detached => s.pause(),
        _ => null,
      };

  Future<Map?> _do(String name, String label, [Map<String, dynamic> body = const {}, bool quiet = false, Attachments? files]) async {
    if (doing != null || !await Guard.instance.pass(context) || !mounted) return null;
    setState(() {
      doing = label;
      said = null;
    });
    final r = await attempt(context, () async {
      final keys = await files?.send(act) ?? const [];
      return act.action(name, {'id': s.id, ...body, if (keys.isNotEmpty) 'files': keys});
    }, quiet: quiet, say: _say);
    if (mounted) setState(() => doing = null);
    return r;
  }

  Future<void> _send() async {
    final t = text.text.trim();
    if (t.isEmpty && attached.list.isEmpty) return;
    // the same number until it has arrived: trying again never sends it twice
    final r = await _do('session-send', 'Sending', {'text': t, 'nonce': nonce}, true, attached);
    if (r == null || !mounted) return;
    nonce = number();
    text.clear();
    attached.clear();
    if (r['message'] != 'Sent') _say('${r['message']}');
    if (scroll.hasClients) scroll.animateTo(0, duration: const Duration(milliseconds: 250), curve: Curves.easeOut);
  }

  /// One of the ready-made prompts, where the cursor is. It is only written: you send it.
  Future<void> _prompt() async {
    final t = await PromptsScreen.open(context, widget.m, draft: text.text.trim());
    if (t == null || !mounted) return;
    final v = text.value, sel = v.selection, at = sel.isValid ? sel.start : v.text.length, end = sel.isValid ? sel.end : at;
    text.value = TextEditingValue(text: v.text.replaceRange(at, end, t), selection: TextSelection.collapsed(offset: at + t.length));
  }

  Future<void> _move() async {
    if (await confirm(context, 'Continue here?',
        body: 'The session closes in ${s.state['where'] ?? 'its window'} and carries on ${widget.m.windows ? 'in a new window' : 'in tmux'} on the computer, where the phone can reach it. '
            'The conversation stays the same.${s.working ? ' Claude is working: that step is cut off.' : ''}',
        yes: 'Continue here')) {
      await _do('session-move', 'Moving');
    }
  }

  Future<void> _kill() async {
    if (await confirm(context, 'End this session?', body: 'It stops at once. You can open it again.', yes: 'End it', danger: true)) {
      await _do('kill', 'Ending the session', {'pid': s.state['pid']});
    }
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: s,
        builder: (context, _) {
          final t = Theme.of(context);
          return Scaffold(
            appBar: AppBar(
              title: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(s.label.isEmpty ? 'Session' : s.label, maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.titleMedium),
                Text(doing ?? s.status, style: t.textTheme.bodySmall!.copyWith(color: t.hintColor)),
              ]),
              actions: [
                if (widget.m.showsChanges && s.loaded)
                  IconButton(tooltip: 'Changes', icon: const Icon(Icons.difference_outlined), onPressed: () => ChangesScreen.open(context, widget.m, {'session': s.id})),
                if (s.working)
                  IconButton(tooltip: 'Stop', icon: const Icon(Icons.stop_circle_outlined), onPressed: doing != null ? null : () => _do('session-stop', 'Stopping')),
                if (s.running)
                  PopupMenuButton<VoidCallback>(
                    onSelected: (f) => f(),
                    itemBuilder: (_) => [
                      if (s.state['movable'] == true) PopupMenuItem(value: _move, child: const Text('Continue here')),
                      PopupMenuItem(
                          value: () => _do(s.frozen ? 'thaw' : 'freeze', s.frozen ? 'Unfreezing' : 'Freezing', {'pid': s.state['pid']}),
                          child: Text(s.frozen ? 'Unfreeze' : 'Freeze')),
                      PopupMenuItem(value: _kill, child: const Text('End session')),
                    ],
                  ),
              ],
            ),
            body: SafeArea(
              // shares of what is really there: with the keyboard open that is half a screen
              child: LayoutBuilder(
                builder: (_, box) => Column(children: [
                  if (s.working && s.asks.isEmpty || doing != null) const LinearProgressIndicator(minHeight: 2),
                  Expanded(
                    child: Column(children: [
                      if (s.error != null) Flexible(child: SingleChildScrollView(primary: false, child: _bar(t, Icons.cloud_off_rounded, s.error!))),
                      Expanded(child: _conversation(t)),
                    ]),
                  ),
                  if (s.asks.isNotEmpty) _open(t, box.maxHeight * .55),
                  ConstrainedBox(
                    constraints: BoxConstraints(maxHeight: box.maxHeight * .4),
                    child: SingleChildScrollView(
                      primary: false,
                      reverse: true,
                      child: Column(mainAxisSize: MainAxisSize.min, children: [
                        if (said != null)
                          _bar(t, said!.startsWith('✗') ? Icons.error_outline_rounded : Icons.info_outline_rounded, said!.replaceFirst(RegExp('^[✗✓] '), ''),
                              action: IconButton(
                                  tooltip: 'Hide',
                                  visualDensity: VisualDensity.compact,
                                  icon: const Icon(Icons.close_rounded, size: 18),
                                  onPressed: () => setState(() => said = null))),
                        ..._bottom(t),
                      ]),
                    ),
                  ),
                ]),
              ),
            ),
          );
        },
      );

  Widget _bar(ThemeData t, IconData icon, String text, {Widget? action}) => Container(
        color: t.colorScheme.surfaceContainerHighest,
        padding: const EdgeInsets.fromLTRB(14, 8, 8, 8),
        child: Row(children: [
          Icon(icon, size: 20, color: t.hintColor),
          const SizedBox(width: 10),
          Expanded(child: Text(text, maxLines: 6, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall)),
          if (action != null) action,
        ]),
      );

  Widget _conversation(ThemeData t) {
    if (!s.loaded) return s.error == null ? const Center(child: CircularProgressIndicator()) : const SizedBox();
    if (s.items.isEmpty) return Center(child: Text('Nothing said yet', style: TextStyle(color: t.hintColor)));
    final n = s.items.length;
    return ListView.builder(
      controller: scroll,
      reverse: true, // the newest stays in view, and older ones are put above without a jump
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 12),
      itemCount: n + (s.more ? 1 : 0),
      itemBuilder: (_, i) {
        if (i == n) {
          return Padding(
            padding: const EdgeInsets.all(8),
            child: Center(
                child: s.loadingOlder
                    ? const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
                    : TextButton(onPressed: s.older, child: const Text('Earlier'))),
          );
        }
        final x = s.items[n - 1 - i];
        return ItemView(x, key: ValueKey('${x['at']}-${x['n']}'), result: s.results['${x['id']}'], live: s.working, full: s.full);
      },
    );
  }

  Widget _open(ThemeData t, double most) => ConstrainedBox(
        constraints: BoxConstraints(maxHeight: most),
        child: Material(
          color: t.colorScheme.surfaceContainerHigh,
          elevation: 3,
          child: SingleChildScrollView(
            primary: false,
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              for (final a in s.asks)
                AskCard(a, key: ValueKey(a['id']), onAnswer: doing != null ? null : (body) async => await _do('session-answer', 'Answering', body, true) != null),
            ]),
          ),
        ),
      );

  List<Widget> _bottom(ThemeData t) {
    if (!s.loaded) return const [];
    if (!s.running) {
      return [
        _bar(t, Icons.power_settings_new_rounded, 'This session is not running',
            action: FilledButton.tonal(onPressed: doing != null ? null : () => _do('session-open', 'Opening'), child: const Text('Open again')))
      ];
    }
    final move = s.state['movable'] == true
        ? TextButton(onPressed: doing != null ? null : _move, child: const Text('Continue here'))
        : null;
    final wait = s.reach != 'full' && s.working && s.asks.isEmpty;
    return [
      for (final q in s.queued)
        _bar(t, Icons.schedule_send_rounded,
            ['In line: ${q['text']}'.trim(), for (final f in (q['files'] as List?) ?? const []) '📎 ${f['name']}'].join('\n'),
            action: IconButton(
                tooltip: 'Take back',
                visualDensity: VisualDensity.compact,
                icon: const Icon(Icons.close_rounded, size: 18),
                onPressed: doing != null
                    ? null
                    : () async {
                        final r = await _do('session-unsend', 'Taking it back', {'message': q['id']}, true);
                        if (r == null || !mounted || text.text.trim().isNotEmpty || attached.list.isNotEmpty) return;
                        text.text = '${q['text']}';
                        attached.add([for (final f in (q['files'] as List?) ?? const []) Attachment.there('${f['id']}', '${f['name']}')]);
                      })),
      if (s.reach == 'no')
        _bar(t, Icons.link_off_rounded, 'Idle since before session control was on, so it does not listen yet. Write to it once at the computer, or:', action: move)
      else if (wait && s.queued.isEmpty)
        _bar(t, Icons.info_outline_rounded, 'What you write now reaches Claude when this turn is done', action: null),
      AttachedFiles(attached, enabled: doing == null),
      Padding(
        padding: EdgeInsets.fromLTRB(widget.m.takesFiles ? 0 : 12, 8, 8, 8),
        child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
          if (widget.m.takesFiles) AttachButton(attached, enabled: doing == null && s.reach != 'no', say: _say),
          Expanded(
            child: ValueListenableBuilder(
              valueListenable: text,
              builder: (_, v, __) => TextField(
                controller: text,
                enabled: s.reach != 'no',
                minLines: 1,
                maxLines: 6,
                maxLength: 20000,
                buildCounter: (_, {required currentLength, required isFocused, maxLength}) => currentLength > 18000 ? Text('$currentLength / $maxLength') : null,
                textDirection: v.text.isEmpty ? null : directionOf(v.text),
                textCapitalization: TextCapitalization.sentences,
                decoration: InputDecoration(
                  hintText: 'Message Claude',
                  isDense: true,
                  filled: true,
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(22), borderSide: BorderSide.none),
                  contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                  prefixIcon: widget.m.showsChanges
                      ? IconButton(tooltip: 'Ready-made prompts', icon: const Icon(Icons.bookmark_border_rounded), onPressed: s.reach == 'no' ? null : _prompt)
                      : null,
                  suffixIcon: DictateButton(text, enabled: s.reach != 'no'),
                ),
              ),
            ),
          ),
          const SizedBox(width: 6),
          ListenableBuilder(
            listenable: Listenable.merge([text, attached]),
            builder: (_, __) => IconButton.filled(
                tooltip: 'Send',
                icon: const Icon(Icons.arrow_upward_rounded),
                onPressed: doing != null || text.text.trim().isEmpty && attached.list.isEmpty || s.reach == 'no' ? null : _send),
          ),
        ]),
      ),
    ];
  }
}

// ---------- one entry ----------
class ItemView extends StatelessWidget {
  const ItemView(this.x, {super.key, this.result, this.live = false, required this.full});
  final Map x;
  final Map? result;
  final bool live;
  final Future<Map> Function(Map) full;

  void _all(BuildContext context, Map what) => Navigator.push(context, MaterialPageRoute(builder: (_) => FullText(() => full(what))));

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context), text = '${x['text'] ?? ''}';
    Widget more(Map what) => Align(
        alignment: AlignmentDirectional.centerStart, child: TextButton(onPressed: () => _all(context, what), child: const Text('Show all')));
    switch (x['k']) {
      case 'user':
        return Align(
          alignment: Alignment.centerRight,
          child: Container(
            margin: const EdgeInsets.fromLTRB(40, 8, 0, 8),
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
            decoration: BoxDecoration(color: t.colorScheme.primaryContainer, borderRadius: BorderRadius.circular(18)),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
              SelectableText(text, textDirection: directionOf(text), style: TextStyle(color: t.colorScheme.onPrimaryContainer, height: 1.4)),
              if (x['cut'] == true) more(x),
              if (x['via'] == 'phone')
                Padding(
                  padding: const EdgeInsets.only(top: 3),
                  child: Text('from Claude Lock', style: TextStyle(fontSize: 11, color: t.colorScheme.onPrimaryContainer.withValues(alpha: .7))),
                ),
            ]),
          ),
        );
      case 'claude':
        return Padding(
          padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 4),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            x['bad'] == true ? Text(text, style: TextStyle(color: t.colorScheme.error)) : Markdown(text),
            if (x['cut'] == true) more(x),
          ]),
        );
      case 'tool':
        return _tool(context, t, more);
      default:
        return Padding(
          padding: const EdgeInsets.symmetric(vertical: 10),
          child: Text(text, textAlign: TextAlign.center, style: t.textTheme.bodySmall!.copyWith(color: x['bad'] == true ? t.colorScheme.error : t.hintColor)),
        );
    }
  }

  static IconData _icon(String tool) => switch (tool) {
        'Bash' || 'PowerShell' => Icons.terminal_rounded,
        'Edit' || 'MultiEdit' || 'NotebookEdit' => Icons.edit_rounded,
        'Write' => Icons.note_add_rounded,
        'Read' => Icons.description_outlined,
        'Grep' || 'Glob' || 'ToolSearch' => Icons.search_rounded,
        'WebFetch' || 'WebSearch' => Icons.public_rounded,
        'Agent' || 'Task' => Icons.smart_toy_outlined,
        'TodoWrite' => Icons.checklist_rounded,
        'AskUserQuestion' => Icons.help_outline_rounded,
        'ExitPlanMode' => Icons.map_outlined,
        _ => Icons.extension_outlined,
      };

  Widget _tool(BuildContext context, ThemeData t, Widget Function(Map) more) {
    final r = result, out = '${r?['text'] ?? ''}', title = '${x['title']}';
    final mark = r == null
        ? live
            ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
            : Icon(Icons.remove_rounded, size: 18, color: t.hintColor)
        : r['bad'] == true
            ? Icon(Icons.close_rounded, size: 18, color: t.colorScheme.error)
            : Icon(Icons.check_rounded, size: 18, color: levelColor('ok'));
    return Theme(
      data: t.copyWith(dividerColor: Colors.transparent),
      child: ExpansionTile(
        key: PageStorageKey('${x['at']}-${x['n']}'),
        dense: true,
        visualDensity: VisualDensity.compact,
        tilePadding: const EdgeInsets.symmetric(horizontal: 4),
        childrenPadding: const EdgeInsets.fromLTRB(4, 0, 4, 10),
        expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
        leading: Icon(_icon('${x['tool']}'), size: 18, color: t.hintColor),
        title: Text(title, textDirection: directionOf(title), maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall),
        trailing: mark,
        children: [
          PageStorage(
            bucket: PageStorageBucket(), // the tile keeps "open" under its key; the boxes in it would read that as their scroll position
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              ToolBody(x),
              if (x['cut'] == true) more(x),
              if (out.isNotEmpty) ...[
                const SizedBox(height: 8),
                CodeBox(out, color: r!['bad'] == true ? t.colorScheme.errorContainer.withValues(alpha: .5) : null),
                if (r['cut'] == true) more(r),
              ] else if (r != null)
                Padding(padding: const EdgeInsets.only(top: 6), child: Text('No output', style: t.textTheme.bodySmall!.copyWith(color: t.hintColor))),
            ]),
          ),
        ],
      ),
    );
  }
}

class FullText extends StatelessWidget {
  FullText(Future<Map> Function() load, {super.key}) : _x = load();
  final Future<Map> _x;
  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('In full')),
        body: FutureBuilder<Map>(
          future: _x,
          builder: (context, a) {
            if (a.hasError) return Center(child: Padding(padding: const EdgeInsets.all(24), child: Text('${a.error}')));
            final x = a.data;
            if (x == null) return const Center(child: CircularProgressIndicator());
            return SelectionArea(
              child: ListView(padding: const EdgeInsets.all(14), children: [
                if (x['k'] == 'claude') Markdown('${x['text']}') else if (x['k'] == 'tool') ToolBody(x) else CodeBox('${x['text']}', wrap: true),
              ]),
            );
          },
        ),
      );
}

// ---------- a new one, or one from the past ----------
class StartScreen extends StatefulWidget {
  const StartScreen(this.m, {super.key});
  final ComputerModel m;
  @override
  State<StartScreen> createState() => _StartScreenState();
}

class _StartScreenState extends State<StartScreen> {
  late final Api api = widget.m.api.fork();
  final text = TextEditingController();
  final attached = Attachments();
  List<Map>? folders, past;
  String? folder, error;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    api.close();
    text.dispose();
    attached.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() => error = null);
    try {
      final r = await api.get('/v1/session/start', timeout: const Duration(seconds: 40)) as Map;
      if (!mounted) return;
      setState(() {
        folders = (r['folders'] as List).cast<Map>();
        past = (r['past'] as List).cast<Map>();
        folder ??= folders!.firstOrNull?['path'] as String?;
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    }
  }

  Future<void> _go(String action, Map<String, dynamic> body, String label, [Attachments? files]) async {
    if (busy || !await Guard.instance.pass(context) || !mounted) return;
    setState(() => busy = true);
    final r = await attempt(context, () async {
      final keys = await files?.send(api) ?? const [];
      return api.action(action, {...body, if (keys.isNotEmpty) 'files': keys});
    }, quiet: true);
    if (!mounted) return;
    setState(() => busy = false);
    if (r != null) {
      widget.m.refresh();
      Navigator.pushReplacement(context, MaterialPageRoute(builder: (_) => SessionScreen(widget.m, id: '${r['id'] ?? body['id']}', label: label)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final f = folders, p = past;
    return Scaffold(
      appBar: AppBar(title: const Text('Start a session')),
      body: error != null
          ? Center(
              child: Padding(
                padding: const EdgeInsets.all(24),
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  Text(error!, textAlign: TextAlign.center),
                  const SizedBox(height: 12),
                  FilledButton(onPressed: _load, child: const Text('Try again')),
                ]),
              ))
          : f == null || p == null
              ? const Center(child: CircularProgressIndicator())
              : ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
                  if (busy) const LinearProgressIndicator(minHeight: 2),
                  Section(title: 'New', subtitle: widget.m.windows ? 'Opens a window on the computer' : 'Runs in tmux on the computer', children: [
                    if (f.isEmpty)
                      const ListTile(title: Text('No folder yet'), subtitle: Text('Start Claude in a folder once at the computer and trust it. Then it is listed here.'))
                    else ...[
                      Choice<String>(Icons.folder_rounded, 'Folder', folder!, {for (final x in f) '${x['path']}': '${x['name']}'}, (v) => setState(() => folder = v),
                          help: {for (final x in f) '${x['path']}': '${x['path']}'}),
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 8, 16, 14),
                        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                          TextField(controller: text, minLines: 2, maxLines: 8, decoration: InputDecoration(hintText: 'What should Claude do?', border: const OutlineInputBorder(), suffixIcon: DictateButton(text, enabled: !busy))),
                          if (widget.m.takesFiles) ...[
                            AttachedFiles(attached, enabled: !busy),
                            Align(
                                alignment: AlignmentDirectional.centerStart,
                                child: AttachButton(attached,
                                    enabled: !busy, say: (t) => mounted ? ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(t))) : null)),
                          ],
                          const SizedBox(height: 10),
                          FilledButton.icon(
                              onPressed: busy ? null : () => _go('session-new', {'folder': folder, 'text': text.text.trim()}, '${f.firstWhere((x) => x['path'] == folder)['name']}', attached),
                              icon: const Icon(Icons.play_arrow_rounded),
                              label: const Text('Start')),
                        ]),
                      ),
                    ],
                  ]),
                  Section(title: 'Earlier conversations', subtitle: 'Read one, or open it again', children: [
                    if (p.isEmpty) const ListTile(title: Text('None')),
                    for (final x in p)
                      ListTile(
                        leading: const Icon(Icons.history_rounded),
                        title: Text('${x['label']}', maxLines: 2, overflow: TextOverflow.ellipsis, textDirection: directionOf('${x['label']}')),
                        subtitle: Text('${'${x['cwd']}'.split(RegExp(r'[\\/]')).last} · ${ago(x['updated'] as num?)}'),
                        trailing: const Icon(Icons.chevron_right_rounded),
                        onTap: () => SessionScreen.open(context, widget.m, '${x['id']}', label: '${x['label']}'),
                      ),
                  ]),
                ]),
    );
  }
}
