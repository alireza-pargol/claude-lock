// What was changed on the computer, file by file: read it, commit it, or put a file back.
import 'package:flutter/material.dart';

import 'api.dart';
import 'asks.dart';
import 'dictate.dart';
import 'guard.dart';
import 'markdown.dart';
import 'model.dart';
import 'widgets.dart';

String _files(int n) => '$n file${n == 1 ? '' : 's'}';

String _query(Map<String, String> q) => q.entries.map((e) => '${e.key}=${Uri.encodeQueryComponent(e.value)}').join('&');

/// Name first, its folder below: on a phone the end of a path is what matters.
class FileRow extends StatelessWidget {
  const FileRow(this.f, {super.key, this.leading, this.onTap, this.again = false});
  final Map f;
  final Widget? leading;
  final VoidCallback? onTap;
  final bool again;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context), path = '${f['path']}', at = path.replaceFirst(RegExp(r'/$'), ' ').lastIndexOf('/');
    final fixed = '${f['fixed'] ?? ''}', kind = '${f['kind']}';
    final note = [
      if (at > 0) path.substring(0, at),
      if (fixed.isNotEmpty) fixed else if (again) 'changed again since you looked' else if (f['mine'] == true) 'edited by this session',
    ].join('\n');
    return ListTile(
      key: ValueKey(path),
      leading: leading,
      contentPadding: leading == null ? null : const EdgeInsetsDirectional.only(start: 4, end: 16),
      title: Text(at < 0 ? path : path.substring(at + 1), textDirection: TextDirection.ltr, maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: note.isEmpty ? null : Text(note, textDirection: TextDirection.ltr, maxLines: 4, overflow: TextOverflow.ellipsis, style: again ? TextStyle(color: levelColor('warn')) : null),
      trailing: FittedBox(
          fit: BoxFit.scaleDown,
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.end, children: [
        if (kind != 'changed') Text(kind, style: t.textTheme.labelMedium!.copyWith(color: levelColor(kind == 'new' ? 'ok' : kind == 'conflict' ? 'bad' : 'warn'), fontWeight: FontWeight.w700)),
        if (f['binary'] == true) Text('not text', style: t.textTheme.labelSmall) else if (fixed.isEmpty) _Count(f['add'] as int? ?? 0, f['del'] as int? ?? 0),
          ])),
      onTap: onTap,
    );
  }
}

class _Count extends StatelessWidget {
  const _Count(this.add, this.del);
  final int add, del;
  @override
  Widget build(BuildContext context) => Text.rich(
      TextSpan(children: [
        if (add > 0) TextSpan(text: '+$add', style: TextStyle(color: levelColor('ok'))),
        if (add > 0 && del > 0) const TextSpan(text: ' '),
        if (del > 0) TextSpan(text: '−$del', style: TextStyle(color: levelColor('bad'))),
      ]),
      textDirection: TextDirection.ltr,
      style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600));
}

Widget _failed(String error, VoidCallback again) => Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Text(error, textAlign: TextAlign.center),
          const SizedBox(height: 12),
          FilledButton(onPressed: again, child: const Text('Try again')),
        ]),
      ),
    );

class ChangesScreen extends StatefulWidget {
  const ChangesScreen(this.m, this.place, {super.key});
  final ComputerModel m;
  final Map<String, String> place; // {task: id}, {session: id} or {folder: path}

  static Future<void> open(BuildContext context, ComputerModel m, Map<String, String> place) async {
    if (!await Guard.instance.pass(context) || !context.mounted) return;
    await Navigator.push(context, MaterialPageRoute(builder: (_) => ChangesScreen(m, place)));
  }

  @override
  State<ChangesScreen> createState() => _ChangesScreenState();
}

class _ChangesScreenState extends State<ChangesScreen> {
  late final Api api = widget.m.api.fork();
  final message = TextEditingController();
  Map? d;
  String? error, doing;
  final Set<String> chosen = {}, again = {}; // again: another version than the one that was on the screen
  bool _first = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    api.close();
    message.dispose();
    super.dispose();
  }

  List<Map> _list(String k) => ((d?[k] as List?) ?? const []).cast<Map>();
  static bool _can(Map f) => '${f['fixed']}'.isEmpty;

  /// [seen]: versions that were read in the meantime, so they are no surprise.
  Future<void> _load({Map<String, String> seen = const {}}) async {
    final old = {for (final f in _list('files')) '${f['path']}': '${f['mark']}'};
    try {
      final r = await api.get('/v1/changes?${_query(widget.place)}', timeout: const Duration(seconds: 90)) as Map;
      if (!mounted) return;
      setState(() {
        d = r;
        error = null;
        final now = {for (final f in _list('files').where(_can)) '${f['path']}': '${f['mark']}'};
        if (_first) {
          _first = false;
          final mine = _list('files').where((f) => f['mine'] == true && _can(f)).map((f) => '${f['path']}');
          chosen.addAll(mine.isNotEmpty ? mine : now.keys);
          if (message.text.isEmpty) message.text = '${r['title'] ?? ''}';
        }
        for (final p in old.keys) {
          if (seen[p] != null && seen[p] == now[p]) {
            again.remove(p);
          } else if (now[p] != null && now[p] != old[p]) {
            again.add(p); // nobody commits by a second tap what was not looked at
            chosen.remove(p);
          }
        }
        chosen.removeWhere((p) => !now.containsKey(p));
        again.removeWhere((p) => !now.containsKey(p));
      });
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    }
  }

  Future<Map?> _do(String action, Map<String, dynamic> body, String label) async {
    if (doing != null || !await Guard.instance.pass(context) || !mounted) return null;
    setState(() => doing = label);
    final r = await attempt(context, () => api.action(action, {...widget.place, ...body}));
    await _load();
    if (mounted) setState(() => doing = null);
    widget.m.refresh();
    return r;
  }

  Future<void> _commit() async {
    final marks = {for (final f in _list('files')) if (chosen.contains(f['path'])) '${f['path']}': f['mark']};
    FocusScope.of(context).unfocus();
    if (await _do('change-commit', {'message': message.text.trim(), 'files': marks}, 'Committing') != null && mounted) setState(message.clear);
  }

  Future<void> _open(Map f) async {
    final seen = await Navigator.push<String>(context, MaterialPageRoute(builder: (_) => FileScreen(widget.m, widget.place, '${f['path']}', why: '${(d!['why'] as Map)['back']}')));
    if (mounted) _load(seen: {if (seen != null) '${f['path']}': seen});
  }

  @override
  Widget build(BuildContext context) {
    final d = this.d, t = Theme.of(context);
    return Scaffold(
      appBar: AppBar(
        title: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Changes'),
          if (d != null)
            Text(doing ?? [d['name'], if ('${d['branch'] ?? ''}'.isNotEmpty) d['branch']].join(' · '),
                maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall!.copyWith(color: t.hintColor)),
        ]),
        actions: [IconButton(tooltip: 'Look again', onPressed: doing != null ? null : _load, icon: const Icon(Icons.refresh_rounded))],
      ),
      body: d == null
          ? error == null
              ? const Center(child: CircularProgressIndicator())
              : _failed(error!, _load)
          : d['git'] != true
              ? Center(child: Padding(padding: const EdgeInsets.all(28), child: Text('${d['why']}: there is nothing to compare with.\n${d['folder']}', textAlign: TextAlign.center)))
              : RefreshIndicator(onRefresh: _load, child: _body(t, d)),
    );
  }

  Widget _body(ThemeData t, Map d) {
    final files = _list('files'), able = files.where(_can).map((f) => '${f['path']}').toSet(), kept = _list('kept'), commits = _list('commits');
    final mine = files.where((f) => f['mine'] == true && _can(f)).map((f) => '${f['path']}').toSet();
    final why = d['why'] as Map, idle = doing == null, all = able.isNotEmpty && chosen.length == able.length, hidden = d['hidden'] as int? ?? 0;
    int sum(String k) => files.fold(0, (n, f) => n + (f[k] as int? ?? 0));
    final n = chosen.length;
    return ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
      if (!idle) const LinearProgressIndicator(minHeight: 2),
      if (error != null) Section(title: 'Not up to date', children: [ListTile(title: Text(error!), trailing: TextButton(onPressed: _load, child: const Text('Try again')))]),
      if (d['working'] == true)
        const Padding(
            padding: EdgeInsets.only(top: 14),
            child: Card(
                margin: EdgeInsets.zero,
                child: ListTile(
                    leading: Icon(Icons.autorenew_rounded), title: Text('Claude is working here'), subtitle: Text('This can still change. Only what you see here is committed')))),
      Section(
        help: 'changes',
        title: 'Not committed',
        subtitle: files.isEmpty ? null : '${_files(files.length + hidden)} · +${sum('add')} −${sum('del')}${mine.isEmpty ? '' : ' · all changes in the project'}',
        trailing: able.isEmpty
            ? null
            : Row(mainAxisSize: MainAxisSize.min, children: [
                if (mine.isNotEmpty && mine.length < able.length)
                  TextButton(onPressed: idle ? () => setState(() => chosen..clear()..addAll(mine)) : null, child: const Text('This session')),
                TextButton(onPressed: idle ? () => setState(() => all ? chosen.clear() : chosen.addAll(able)) : null, child: Text(all ? 'None' : 'All')),
              ]),
        children: [
          if (files.isEmpty) const ListTile(leading: Icon(Icons.task_alt_rounded), title: Text('Everything is committed')),
          for (final f in files)
            FileRow(f,
                again: again.contains(f['path']),
                leading: Checkbox(
                    semanticLabel: '${f['path']}',
                    value: chosen.contains(f['path']),
                    onChanged: idle && _can(f) ? (v) => setState(() => v == true ? chosen.add('${f['path']}') : chosen.remove(f['path'])) : null),
                onTap: _can(f) ? () => _open(f) : null),
          if (hidden > 0) ListTile(dense: true, title: Text('$hidden more are not shown. Commit these first, or look at the computer')),
        ],
      ),
      if (files.isNotEmpty)
        Section(title: 'Commit', children: [
          if ('${why['commit']}'.isNotEmpty)
            ListTile(leading: const Icon(Icons.block_rounded), title: Text('${why['commit']}'))
          else
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 14, 16, 14),
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                TextField(
                    controller: message,
                    enabled: idle,
                    minLines: 1,
                    maxLines: 6,
                    onChanged: (_) => setState(() {}),
                    textDirection: message.text.isEmpty ? null : directionOf(message.text),
                    textCapitalization: TextCapitalization.sentences,
                    decoration: InputDecoration(
                        hintText: 'What was changed?', border: const OutlineInputBorder(), suffixIcon: DictateButton(message, enabled: idle, onChanged: () => setState(() {})))),
                const SizedBox(height: 10),
                FilledButton.icon(
                    onPressed: idle && n > 0 && message.text.trim().isNotEmpty ? _commit : null,
                    icon: const Icon(Icons.commit_rounded),
                    label: Text(n == 0 ? 'Choose files' : 'Commit ${_files(n)}')),
                const SizedBox(height: 6),
                Text('On ${d['branch']}, in your name. Nothing is pushed', textAlign: TextAlign.center, style: t.textTheme.bodySmall!.copyWith(color: t.hintColor)),
              ]),
            ),
        ]),
      if (kept.isNotEmpty)
        Section(title: 'Put back', subtitle: 'What the files were before is kept for 30 days', children: [
          for (final k in kept)
            ListTile(
                key: ValueKey(k['id']),
                leading: const Icon(Icons.history_rounded),
                title: Text('${k['path']}'.split('/').last, textDirection: TextDirection.ltr, maxLines: 1, overflow: TextOverflow.ellipsis),
                subtitle: Text(ago(k['at'] as num?)),
                trailing: TextButton(onPressed: idle ? () => _do('change-undo', {'id': k['id']}, 'Bringing it back') : null, child: const Text('Undo'))),
        ]),
      if (commits.isNotEmpty || d['own'] == true)
        Section(title: d['own'] == true ? 'Commits of this task' : 'Latest commits', children: [
          if (commits.isEmpty) const ListTile(title: Text('None yet')),
          for (final c in commits)
            ListTile(
                key: ValueKey(c['id']),
                leading: const Icon(Icons.commit_rounded),
                title: Text('${c['subject']}', maxLines: 2, overflow: TextOverflow.ellipsis, textDirection: directionOf('${c['subject']}')),
                subtitle: Text([ago(c['at'] as num?), if (c['new'] == true && d['own'] != true) 'not pushed'].join(' · ')),
                trailing: const Icon(Icons.chevron_right_rounded),
                onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => CommitScreen(widget.m, widget.place, '${c['id']}', '${c['subject']}')))),
        ]),
    ]);
  }
}

/// One commit from the past: only to read.
class CommitScreen extends StatefulWidget {
  const CommitScreen(this.m, this.place, this.id, this.title, {super.key});
  final ComputerModel m;
  final Map<String, String> place;
  final String id, title;
  @override
  State<CommitScreen> createState() => _CommitScreenState();
}

class _CommitScreenState extends State<CommitScreen> {
  late final Api api = widget.m.api.fork();
  Map? d;
  String? error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    api.close();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final r = await api.get('/v1/changes?${_query({...widget.place, 'commit': widget.id})}', timeout: const Duration(seconds: 60)) as Map;
      if (mounted) setState(() => d = r);
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final d = this.d, l = ((d?['files'] as List?) ?? const []).cast<Map>(), hidden = d?['hidden'] as int? ?? 0;
    return Scaffold(
      appBar: AppBar(title: Text(widget.title, maxLines: 1, overflow: TextOverflow.ellipsis)),
      body: d == null
          ? error == null
              ? const Center(child: CircularProgressIndicator())
              : _failed(error!, () {
                  setState(() => error = null);
                  _load();
                })
          : ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
              Section(title: 'Commit', subtitle: '${d['by']} · ${ago(d['at'] as num?)} · ${'${d['id']}'.substring(0, 8)}', children: [
                Padding(
                    padding: const EdgeInsets.all(16),
                    child: SizedBox(width: double.infinity, child: SelectableText('${d['text']}', textDirection: directionOf('${d['text']}')))),
              ]),
              Section(title: _files(l.length + hidden), children: [
                if (l.isEmpty) const ListTile(title: Text('No file was changed')),
                for (final f in l)
                  FileRow(f,
                      onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => FileScreen(widget.m, widget.place, '${f['path']}', commit: widget.id)))),
                if (hidden > 0) ListTile(dense: true, title: Text('$hidden more are not shown')),
              ]),
            ]),
    );
  }
}

/// One file, line by line. Leaves with the mark of the version that was read.
class FileScreen extends StatefulWidget {
  const FileScreen(this.m, this.place, this.path, {super.key, this.commit = '', this.why = ''});
  final ComputerModel m;
  final Map<String, String> place;
  final String path, commit;
  final String why; // it cannot be put back
  @override
  State<FileScreen> createState() => _FileScreenState();
}

class _FileScreenState extends State<FileScreen> {
  late final Api api = widget.m.api.fork();
  Map? d;
  String? error;
  bool busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    api.close();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() => error = null);
    try {
      final r = await api.get('/v1/change?${_query({...widget.place, 'path': widget.path, if (widget.commit.isNotEmpty) 'commit': widget.commit})}', timeout: const Duration(seconds: 60)) as Map;
      if (mounted) setState(() => d = r);
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    }
  }

  Future<void> _back() async {
    final gone = d!['kind'] == 'new';
    if (!await confirm(context, gone ? 'Delete this new file?' : 'Put this file back?',
            body: '${gone ? 'The last commit does not have it, so it goes.' : 'It becomes what it was in the last commit, whoever changed it.'} You can undo that for 30 days.',
            yes: gone ? 'Delete it' : 'Put it back',
            danger: true) ||
        !mounted ||
        !await Guard.instance.pass(context) ||
        !mounted) {
      return;
    }
    setState(() => busy = true);
    final r = await attempt(context, () => api.action('change-back', {...widget.place, 'path': widget.path, 'mark': d!['mark']}));
    if (!mounted) return;
    setState(() => busy = false);
    widget.m.refresh();
    r != null ? Navigator.pop(context) : _load();
  }

  @override
  Widget build(BuildContext context) {
    final d = this.d, t = Theme.of(context), note = '${d?['note'] ?? ''}', at = widget.path.lastIndexOf('/');
    final rows = d == null ? const <_Row>[] : _rows((d['hunks'] as List).cast<Map>());
    final wide = rows.fold(0, (n, r) => [n, r.old ?? 0, r.now ?? 0].reduce((a, b) => a > b ? a : b)).toString().length;
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (gone, _) => gone ? null : Navigator.pop(context, d?['mark'] as String?),
      child: Scaffold(
        appBar: AppBar(
          title: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(widget.path.substring(at + 1), maxLines: 1, overflow: TextOverflow.ellipsis),
            if (at > 0) Text(widget.path.substring(0, at), maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall!.copyWith(color: t.hintColor)),
          ]),
          actions: [
            if (d != null && widget.commit.isEmpty && '${d['fixed']}'.isEmpty && widget.why.isEmpty)
              TextButton.icon(
                  style: TextButton.styleFrom(foregroundColor: t.colorScheme.error),
                  onPressed: busy ? null : _back,
                  icon: Icon(d['kind'] == 'new' ? Icons.delete_outline_rounded : Icons.undo_rounded),
                  label: Text(d['kind'] == 'new' ? 'Delete' : 'Put back')),
          ],
        ),
        body: d == null
            ? error == null
                ? const Center(child: CircularProgressIndicator())
                : _failed(error!, _load)
            : SafeArea(
                child: Column(children: [
                  if (busy) const LinearProgressIndicator(minHeight: 2),
                  for (final n in [if (note.isNotEmpty) note, if (d['cut'] == true) 'Too long to show completely. See the rest at the computer', if (error != null) error!])
                    ListTile(dense: true, leading: const Icon(Icons.info_outline_rounded), title: Text(n)),
                  Expanded(
                    child: rows.isEmpty
                        ? Center(child: Padding(padding: const EdgeInsets.all(28), child: Text(d['binary'] == true ? 'Not a text file, so there is nothing to read here' : 'No line was changed', textAlign: TextAlign.center)))
                        : SelectionArea(child: ListView.builder(itemCount: rows.length, itemBuilder: (_, i) => rows[i].build(t, wide))),
                  ),
                ]),
              ),
      ),
    );
  }

  static List<_Row> _rows(List<Map> hunks) => [
        for (final h in hunks) ...[
          _Row('@', '${h['head']}'),
          ...() {
            var old = h['old'] as int, now = h['new'] as int;
            return (h['lines'] as List).map((x) {
              final l = '$x', k = l[0], s = l.substring(1);
              return switch (k) {
                '+' => _Row('+', s, now: now++),
                '-' => _Row('−', s, old: old++),
                '\\' => _Row('\\', s.trim()),
                _ => _Row(' ', s, old: old++, now: now++),
              };
            });
          }(),
        ],
      ];
}

class _Row {
  const _Row(this.kind, this.text, {this.old, this.now});
  final String kind, text;
  final int? old, now;

  Widget build(ThemeData t, int wide) {
    const mono = TextStyle(fontFamily: 'monospace', fontSize: 12.5, height: 1.45);
    final faint = mono.copyWith(color: t.hintColor, fontSize: 11);
    if (kind == '@' || kind == '\\') {
      return Container(
          width: double.infinity,
          color: kind == '@' ? t.colorScheme.surfaceContainerHighest : null,
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
          child: Text(kind == '@' ? '⋯ $text' : text, textDirection: TextDirection.ltr, maxLines: 1, overflow: TextOverflow.ellipsis, style: faint));
    }
    return Container(
      color: kind == '+' ? levelColor('ok').withValues(alpha: .15) : kind == '−' ? levelColor('bad').withValues(alpha: .13) : null,
      padding: const EdgeInsets.symmetric(horizontal: 6),
      child: Row(textDirection: TextDirection.ltr, crossAxisAlignment: CrossAxisAlignment.start, children: [
        // the number in the file as it is now; of a removed line, the one it had
        SelectionContainer.disabled(child: Text('${now ?? old}'.padLeft(wide), textDirection: TextDirection.ltr, style: faint.copyWith(height: 1.65))),
        SelectionContainer.disabled(
            child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 5),
                child: Text(kind, style: mono.copyWith(fontWeight: FontWeight.w700, color: kind == '+' ? levelColor('ok') : levelColor('bad'))))),
        Expanded(child: Text(text.isEmpty ? ' ' : text.replaceAll('\t', '    '), textDirection: TextDirection.ltr, style: mono.copyWith(color: t.colorScheme.onSurface))),
      ]),
    );
  }
}
