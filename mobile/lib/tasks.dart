// Tasks for the projects on the computer: find a project, say what to do, see how far it is.
import 'dart:async';
import 'dart:math';

import 'package:flutter/material.dart';

import 'api.dart';
import 'asks.dart';
import 'changes.dart';
import 'dictate.dart';
import 'guard.dart';
import 'markdown.dart';
import 'model.dart';
import 'prompts.dart';
import 'review.dart';
import 'session.dart';
import 'widgets.dart';

const _states = {
  'waiting': ('in line', Color(0xFF77767B), Icons.schedule_rounded),
  'running': ('working', Color(0xFFC88800), Icons.autorenew_rounded),
  'asks': ('asks you', Color(0xFFE01B24), Icons.help_outline_rounded),
  'frozen': ('frozen', Color(0xFF3584E4), Icons.pause_circle_outline_rounded),
  'done': ('done', Color(0xFF26A269), Icons.task_alt_rounded),
  'failed': ('failed', Color(0xFFE01B24), Icons.error_outline_rounded),
  'stopped': ('stopped', Color(0xFF77767B), Icons.stop_circle_outlined),
};

const _verdicts = {
  'open': ('to review', Color(0xFF3584E4), Icons.rate_review_outlined),
  'accepted': ('accepted', Color(0xFF26A269), Icons.task_alt_rounded),
  'rejected': ('rejected', Color(0xFF77767B), Icons.do_not_disturb_on_outlined),
};

/// Once it is done, your judgement is what matters.
(String, Color, IconData) _look(Map t) =>
    (t['now'] == 'done' || t['review'] != 'open' ? _verdicts[t['review']] : null) ?? _states[t['now']] ?? ('?', const Color(0xFF77767B), Icons.help_outline_rounded);

bool taskOver(Map t) => const ['done', 'failed', 'stopped'].contains(t['now']);

String _line(Map t) {
  final note = '${t['note'] ?? ''}', why = '${t['why'] ?? ''}';
  return ['${t['name']}', if (why.isNotEmpty) why else if (note.isNotEmpty) note.split('\n').first.replaceAll(RegExp(r'[*`#]'), '').trim() else ago((t['started'] ?? t['created']) as num?)].join(' · ');
}

class TaskRow extends StatelessWidget {
  const TaskRow(this.m, this.task, {super.key, this.queue = const []});
  final ComputerModel m;
  final Map task;
  final List<ComputerModel> queue;
  @override
  Widget build(BuildContext context) {
    final (word, color, icon) = _look(task);
    return ListTile(
      key: ValueKey('${task['id']}'),
      leading: Icon(icon, color: color),
      title: Text('${task['title']}', maxLines: 2, overflow: TextOverflow.ellipsis, textDirection: directionOf('${task['title']}')),
      subtitle: Text(_line(task), maxLines: 2, overflow: TextOverflow.ellipsis),
      trailing: Pill(word, color: color),
      onTap: () async {
        if (await Guard.instance.pass(context) && context.mounted) {
          Navigator.push(context, MaterialPageRoute(builder: (_) => TaskScreen(m, '${task['id']}', queue: queue.isEmpty ? [m] : queue)));
        }
      },
    );
  }
}

/// The line, on the Sessions tab.
class TaskSection extends StatefulWidget {
  const TaskSection(this.m, {super.key});
  final ComputerModel m;
  @override
  State<TaskSection> createState() => _TaskSectionState();
}

class _TaskSectionState extends State<TaskSection> {
  bool all = false;

  @override
  Widget build(BuildContext context) {
    final m = widget.m, l = m.tasks, idle = m.busy == null;
    if (l.isEmpty) return const SizedBox();
    final open = l.where((t) => !taskOver(t)).toList(), look = l.where((t) => m.reviews && toReview(t)).toList();
    final over = l.where((t) => taskOver(t) && !look.contains(t)).toList();
    final paused = m.taskLine['paused'] == true, running = open.where((t) => t['now'] != 'waiting').length;
    return Section(
      help: 'tasks',
      title: 'Tasks',
      subtitle: [
        if (look.isNotEmpty) '${look.length} to review',
        if (open.isNotEmpty) '$running running, ${open.length - running} in line' else if (look.isEmpty) 'Nothing left to do',
        if (open.isNotEmpty && paused) 'paused',
      ].join(' · '),
      trailing: open.isEmpty && !paused
          ? null
          : Row(mainAxisSize: MainAxisSize.min, children: [
              TextButton(
                  onPressed: idle ? () => run(context, m, 'tasks-pause', body: {'on': !paused}, label: paused ? 'Going on' : 'Pausing') : null,
                  child: Text(paused ? 'Go on' : 'Pause')),
              if (running > 0)
                TextButton(
                  style: TextButton.styleFrom(foregroundColor: Theme.of(context).colorScheme.error),
                  onPressed: !idle
                      ? null
                      : () async {
                          if (await confirm(context, 'Stop all tasks?',
                                  body: 'What runs stops, and the line is paused. What waits keeps its place.', yes: 'Stop all', danger: true) &&
                              context.mounted) {
                            run(context, m, 'tasks-stop', label: 'Stopping');
                          }
                        },
                  child: const Text('Stop all'),
                ),
            ]),
      children: [
        for (final t in look) TaskRow(m, t),
        for (final t in open) TaskRow(m, t),
        for (final t in all ? over : over.take(3)) TaskRow(m, t),
        if (over.length > 3)
          ListTile(
              dense: true,
              title: Text(all ? 'Show fewer' : 'Show ${over.length - 3} more finished'),
              trailing: Icon(all ? Icons.expand_less_rounded : Icons.expand_more_rounded),
              onTap: () => setState(() => all = !all)),
        Choice<int>(Icons.view_column_outlined, 'At the same time', (m.taskLine['at_once'] as int?) ?? 2,
            const {1: 'One', 2: 'Two', 3: 'Three', 4: 'Four', 6: 'Six'}, idle ? (v) => run(context, m, 'option', body: {'tasks_at_once': v}, label: 'Saving') : null),
      ],
    );
  }
}

class TaskScreen extends StatefulWidget {
  const TaskScreen(this.m, this.id, {super.key, this.queue = const []});
  final ComputerModel m;
  final String id;
  final List<ComputerModel> queue; // after this one, what waits for a review on these
  @override
  State<TaskScreen> createState() => _TaskScreenState();
}

class _TaskScreenState extends State<TaskScreen> {
  Map? last; // stays readable for the moment after it was removed

  Future<void> _do(String action, String label, {bool leave = false}) async {
    final r = await run(context, widget.m, action, body: {'id': widget.id}, label: label);
    if (r != null && leave && mounted) Navigator.pop(context);
  }

  VoidCallback? _next() {
    for (final m in widget.queue.where((m) => m.reviews)) {
      for (final t in m.tasks.where((t) => toReview(t) && (m != widget.m || t['id'] != widget.id))) {
        return () => Navigator.pushReplacement(context, MaterialPageRoute(builder: (_) => TaskScreen(m, '${t['id']}', queue: widget.queue)));
      }
    }
    return null;
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: widget.m,
        builder: (context, _) {
          final m = widget.m, t = last = m.tasks.where((t) => t['id'] == widget.id).firstOrNull ?? last;
          if (t == null) return Scaffold(appBar: AppBar(title: const Text('Task')), body: const Center(child: Text('That task is gone')));
          final now = '${t['now']}', over = taskOver(t), idle = m.busy == null;
          final (word, color, icon) = _look(t);
          final note = '${t['note'] ?? ''}', why = '${t['why'] ?? ''}', session = '${t['session'] ?? ''}';
          final commits = (t['commits'] as int?) ?? 0, loose = (t['loose'] as int?) ?? 0;
          return Scaffold(
            appBar: AppBar(title: Text('${t['name']}')),
            body: ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
              if (!idle) const LinearProgressIndicator(minHeight: 2),
              Section(title: 'Task', children: [
                ListTile(
                  leading: Icon(icon, color: color),
                  title: Text('${word[0].toUpperCase()}${word.substring(1)}', style: TextStyle(color: color, fontWeight: FontWeight.w700)),
                  subtitle: Text([
                    if (m.several) 'on ${m.computer.name}',
                    if (why.isNotEmpty) why,
                    if ((t['rounds'] as int? ?? 0) > 0) 'sent back ${t['rounds'] == 1 ? 'once' : '${t['rounds']} times'}',
                    if (t['ended'] != null) ago(t['ended'] as num?) else if (t['started'] != null) 'started ${ago(t['started'] as num?)}' else 'given ${ago(t['created'] as num?)}',
                  ].join(' · ')),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 0, 16, 14),
                  child: SizedBox(width: double.infinity, child: SelectableText('${t['text']}', textDirection: directionOf('${t['text']}'))),
                ),
              ]),
              if (over && note.isNotEmpty)
                Section(title: now == 'done' ? 'Claude\'s answer' : 'What happened', children: [
                  Padding(
                    padding: const EdgeInsets.all(16),
                    child: SizedBox(width: double.infinity, child: now == 'done' ? Markdown(note) : SelectableText(note, textDirection: directionOf(note))),
                  ),
                ]),
              if (m.reviews && '${t['review'] ?? ''}'.isNotEmpty) ReviewSection(m, t, key: ValueKey('review-${widget.id}'), next: _next()),
              if ('${t['branch'] ?? ''}'.isNotEmpty)
                Section(title: 'Its own copy', children: [
                  ListTile(
                    leading: const Icon(Icons.call_split_rounded),
                    title: SelectableText('${t['branch']}'),
                    subtitle: Text(!over
                        ? 'The project itself is not touched'
                        : [commits == 1 ? '1 commit' : '$commits commits', if (loose > 0) '$loose changed file${loose == 1 ? '' : 's'} not committed'].join(' · ')),
                  ),
                ]),
              const SizedBox(height: 14),
              if (session.isNotEmpty)
                FilledButton.icon(
                  onPressed: () => SessionScreen.open(context, m, session, label: '${t['title']}'),
                  icon: const Icon(Icons.forum_rounded),
                  label: Text(now == 'asks' ? 'Answer' : over ? 'Read it, or write more' : 'Look in'),
                ),
              if (session.isNotEmpty && m.showsChanges)
                OutlinedButton.icon(
                    onPressed: () => ChangesScreen.open(context, m, {'task': widget.id}), icon: const Icon(Icons.difference_outlined), label: const Text('See the changes')),
              Wrap(alignment: WrapAlignment.center, spacing: 8, children: [
                if (now == 'waiting') TextButton.icon(onPressed: idle ? () => _do('task-first', 'Moving') : null, icon: const Icon(Icons.vertical_align_top_rounded), label: const Text('Do it next')),
                if (!over)
                  TextButton.icon(
                      style: TextButton.styleFrom(foregroundColor: Theme.of(context).colorScheme.error),
                      onPressed: idle ? () => _do('task-cancel', 'Stopping') : null,
                      icon: const Icon(Icons.stop_circle_outlined),
                      label: Text(now == 'waiting' ? 'Take it out' : 'Stop')),
                if (over) TextButton.icon(onPressed: idle ? () => _do('task-again', 'Giving it again', leave: true) : null, icon: const Icon(Icons.replay_rounded), label: const Text('Once more')),
                if (over)
                  TextButton.icon(
                      onPressed: !idle
                          ? null
                          : () async {
                              if (t['open'] != true && t['copy'] != true ||
                                  await confirm(context, 'Remove this task?',
                                      body: [
                                        'Its session closes; the conversation can still be opened again.',
                                        if (t['copy'] == true) 'Its copy of the project goes too. Commits stay on the branch, and work that is not committed is never thrown away.',
                                      ].join('\n\n'),
                                      yes: 'Remove')) {
                                if (mounted) _do('task-clear', 'Removing', leave: true);
                              }
                            },
                      icon: const Icon(Icons.delete_outline_rounded),
                      label: const Text('Remove')),
              ]),
            ]),
          );
        },
      );
}

/// Every project on the computer, those used last first.
class ProjectsScreen extends StatefulWidget {
  const ProjectsScreen(this.m, {super.key});
  final ComputerModel m;

  static Future<void> open(BuildContext context, ComputerModel m) async {
    if (!await Guard.instance.pass(context) || !context.mounted) return;
    await Navigator.push(context, MaterialPageRoute(builder: (_) => ProjectsScreen(m)));
  }

  @override
  State<ProjectsScreen> createState() => _ProjectsScreenState();
}

class _ProjectsScreenState extends State<ProjectsScreen> {
  late final Api api = widget.m.api.fork();
  final find = TextEditingController();
  List<Map>? all;
  String? error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    api.close();
    find.dispose();
    super.dispose();
  }

  Future<void> _load({bool fresh = false}) async {
    try {
      final r = await api.get('/v1/projects${fresh ? '?fresh=1' : ''}', timeout: const Duration(seconds: 30)) as Map;
      if (mounted) {
        setState(() {
          all = (r['projects'] as List).cast<Map>();
          error = null;
        });
      }
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    }
  }

  Widget _tile(Map p) => ListTile(
        leading: Icon(p['git'] == true ? Icons.source_rounded : Icons.folder_rounded),
        title: Text('${p['name']}', maxLines: 1, overflow: TextOverflow.ellipsis),
        subtitle: Text([if ('${p['branch'] ?? ''}'.isNotEmpty) p['branch'], shortPath(p['in']), ago(p['used'] as num?)].join(' · '), maxLines: 2, overflow: TextOverflow.ellipsis),
        trailing: p['trusted'] == true ? const Icon(Icons.chevron_right_rounded) : const Icon(Icons.lock_outline_rounded, size: 18),
        onTap: () async {
          if (p['trusted'] != true) {
            return say(context, 'Start Claude in ${p['name']} once at the computer and trust the folder. Then it works from here');
          }
          final given = await Navigator.push<bool>(context, MaterialPageRoute(builder: (_) => ProjectScreen(widget.m, p)));
          if (given == true && mounted) Navigator.pop(context);
        },
      );

  @override
  Widget build(BuildContext context) {
    final words = find.text.toLowerCase().split(RegExp(r'\s+')).where((w) => w.isNotEmpty);
    final l = all?.where((p) => words.every('${p['path']} ${p['branch']}'.toLowerCase().contains)).toList();
    final ready = l?.where((p) => p['trusted'] == true).toList(), locked = l?.where((p) => p['trusted'] != true).toList();
    return Scaffold(
      appBar: AppBar(title: Text(widget.m.several ? 'Projects on ${widget.m.computer.name}' : 'Projects')),
      body: l == null
          ? Center(
              child: error == null
                  ? const CircularProgressIndicator()
                  : Padding(
                      padding: const EdgeInsets.all(24),
                      child: Column(mainAxisSize: MainAxisSize.min, children: [
                        Text(error!, textAlign: TextAlign.center),
                        const SizedBox(height: 12),
                        FilledButton(onPressed: _load, child: const Text('Try again')),
                      ]),
                    ))
          : RefreshIndicator(
              onRefresh: () => _load(fresh: true),
              child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.fromLTRB(14, 8, 14, 32), children: [
                TextField(
                  controller: find,
                  onChanged: (_) => setState(() {}),
                  autocorrect: false,
                  decoration: InputDecoration(
                    hintText: 'Find a project',
                    prefixIcon: const Icon(Icons.search_rounded),
                    suffixIcon: find.text.isEmpty ? null : IconButton(tooltip: 'Clear', onPressed: () => setState(find.clear), icon: const Icon(Icons.close_rounded)),
                    border: const OutlineInputBorder(borderRadius: BorderRadius.all(Radius.circular(16))),
                  ),
                ),
                if (ready!.isNotEmpty) Section(title: 'Ready', children: [for (final p in ready) _tile(p)]),
                if (locked!.isNotEmpty)
                  Section(title: 'Not trusted yet', subtitle: 'Start Claude there once at the computer', children: [for (final p in locked) _tile(p)]),
                if (l.isEmpty)
                  Padding(
                    padding: const EdgeInsets.all(28),
                    child: Text(
                        words.isNotEmpty
                            ? 'Nothing found. More folders can be searched: at the computer, claude-lock projects add FOLDER'
                            : 'No project yet. Start Claude in one at the computer, or add a folder to search: claude-lock projects add FOLDER',
                        textAlign: TextAlign.center),
                  ),
              ]),
            ),
    );
  }
}

String shortPath(Object? p) => '${p ?? ''}'.replaceFirst(RegExp(r'^(/home/[^/]+|/Users/[^/]+|[A-Za-z]:\\Users\\[^\\]+)'), '~');

/// One project: how it stands, what runs there, and a new task for it.
class ProjectScreen extends StatefulWidget {
  const ProjectScreen(this.m, this.project, {super.key});
  final ComputerModel m;
  final Map project;
  @override
  State<ProjectScreen> createState() => _ProjectScreenState();
}

class _ProjectScreenState extends State<ProjectScreen> {
  late final Api api = widget.m.api.fork();
  final text = TextEditingController();
  Map? d;
  String? error;
  bool own = false, plan = false, first = false, busy = false;
  String nonce = _number();

  static String _number() => List.generate(16, (_) => Random.secure().nextInt(16).toRadixString(16)).join();
  String get path => '${widget.project['path']}';
  List<Map> get _mine => widget.m.showsChanges ? widget.m.myPrompts ?? const [] : const [];

  @override
  void initState() {
    super.initState();
    _load();
    if (widget.m.showsChanges) _prompts();
  }

  Future<void> _prompts() async {
    try {
      await widget.m.loadPrompts();
      if (mounted) setState(() {});
    } on ApiError catch (_) {
      // the ones to start from are always there
    }
  }

  Future<void> _more() async {
    final t = await PromptsScreen.open(context, widget.m, draft: text.text.trim());
    if (!mounted) return;
    setState(() {});
    if (t != null) await _template(t);
  }

  @override
  void dispose() {
    api.close();
    text.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final r = await api.get('/v1/project?path=${Uri.encodeQueryComponent(path)}', timeout: const Duration(seconds: 40)) as Map;
      if (mounted) {
        setState(() {
          d = r;
          error = null;
        });
      }
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    }
  }

  Future<void> _give() async {
    if (busy || !await Guard.instance.pass(context) || !mounted) return;
    setState(() => busy = true);
    // the same number until it has arrived: a second try does not give it twice
    final r = await attempt(context, () => api.action('task-new', {'folder': path, 'text': text.text.trim(), 'own': own, 'plan': plan, 'first': first, 'nonce': nonce}));
    if (!mounted) return;
    setState(() => busy = false);
    if (r == null) return;
    nonce = _number();
    widget.m.refresh();
    Navigator.pop(context, true);
  }

  Future<void> _template(String t) async {
    if (text.text.trim().isEmpty || templates.containsValue(text.text) || _mine.any((p) => p['text'] == text.text) || await confirm(context, 'Replace what you wrote?', yes: 'Replace')) {
      if (mounted) setState(() => text.text = t);
    }
  }

  @override
  Widget build(BuildContext context) {
    final d = this.d, w = (d?['work'] as Map?) ?? const {}, git = w['git'] == true, copies = git && w['commits'] == true;
    final changed = (w['changed'] as int?) ?? 0;
    final live = ((d?['sessions'] as List?) ?? const []).cast<Map>(), past = ((d?['past'] as List?) ?? const []).cast<Map>();
    return Scaffold(
      appBar: AppBar(title: Text('${widget.project['name']}')),
      body: ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
        if (busy) const LinearProgressIndicator(minHeight: 2),
        Section(help: 'new_task', title: 'New task', subtitle: [if (widget.m.several) 'on ${widget.m.computer.name}', shortPath(path)].join(' · '), children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 14, 16, 6),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              TextField(
                  controller: text,
                  onChanged: (_) => setState(() {}),
                  minLines: 3,
                  maxLines: 10,
                  textDirection: text.text.isEmpty ? null : directionOf(text.text),
                  decoration: InputDecoration(
                      hintText: 'What should Claude do?', border: const OutlineInputBorder(), suffixIcon: DictateButton(text, enabled: !busy, onChanged: () => setState(() {})))),
              const SizedBox(height: 10),
              Wrap(spacing: 8, runSpacing: 4, children: [
                for (final p in _mine) ActionChip(avatar: const Icon(Icons.bookmark_rounded), label: Text('${p['name']}'), onPressed: busy ? null : () => _template('${p['text']}')),
                if (widget.m.showsChanges) ActionChip(avatar: const Icon(Icons.edit_note_rounded), label: const Text('Your own…'), onPressed: busy ? null : _more),
                for (final t in templates.entries) ActionChip(label: Text(t.key), onPressed: busy ? null : () => _template(t.value)),
              ]),
            ]),
          ),
          Toggle(Icons.call_split_rounded, 'In a copy of its own',
              d == null ? 'Checking…' : !git ? 'Only for git projects' : !copies ? 'The project has no commit yet' : 'Works on a new branch. The project itself is not touched${changed > 0 ? ', and changes that are not committed are not in the copy' : ''}',
              own, copies && !busy ? (v) => setState(() => own = v) : null),
          Toggle(Icons.map_outlined, 'Plan first', 'Claude asks for your OK before it changes anything', plan, busy ? null : (v) => setState(() => plan = v)),
          Toggle(Icons.vertical_align_top_rounded, 'Before the others', 'Goes to the front of the line', first, busy ? null : (v) => setState(() => first = v)),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 6, 16, 14),
            child: SizedBox(
              width: double.infinity,
              child: FilledButton.icon(
                  onPressed: busy || text.text.trim().isEmpty ? null : _give, icon: const Icon(Icons.add_task_rounded), label: const Text('Give the task')),
            ),
          ),
        ]),
        if (error != null)
          Section(title: 'The project', children: [
            ListTile(title: Text(error!), trailing: TextButton(onPressed: _load, child: const Text('Try again'))),
          ]),
        if (git)
          Section(title: 'The project', children: [
            ListTile(
                leading: const Icon(Icons.commit_rounded),
                title: Text(['${w['branch']}', if ('${w['remote'] ?? ''}'.isNotEmpty) '${w['remote']}'].join(' · ')),
                subtitle: Text([
                  changed == 0 ? 'Everything is committed' : '$changed changed file${changed == 1 ? '' : 's'} not committed',
                  if (copies) '${w['commit']} (${ago(w['commit_at'] as num?)})',
                ].join('\n')),
                trailing: widget.m.showsChanges ? const Icon(Icons.chevron_right_rounded) : null,
                onTap: widget.m.showsChanges
                    ? () async {
                        await ChangesScreen.open(context, widget.m, {'folder': path});
                        if (mounted) _load();
                      }
                    : null),
          ]),
        if (live.isNotEmpty)
          Section(title: 'Open here', subtitle: 'Write to one of these to go on with what it was doing', children: [
            for (final x in live)
              ListTile(
                leading: const Icon(Icons.terminal_rounded),
                title: Text('${x['label']}', maxLines: 2, overflow: TextOverflow.ellipsis, textDirection: directionOf('${x['label']}')),
                subtitle: Text(x['frozen'] == true ? 'Frozen' : x['status'] == 'idle' ? 'Idle' : x['status'] == 'waiting' ? 'Asks you' : 'Working'),
                trailing: const Icon(Icons.chevron_right_rounded),
                onTap: () => SessionScreen.open(context, widget.m, '${x['id']}', label: '${x['label']}'),
              ),
          ]),
        if (past.isNotEmpty)
          Section(title: 'Earlier conversations', children: [
            for (final x in past)
              ListTile(
                leading: const Icon(Icons.history_rounded),
                title: Text('${x['label']}', maxLines: 2, overflow: TextOverflow.ellipsis, textDirection: directionOf('${x['label']}')),
                subtitle: Text(ago(x['updated'] as num?)),
                trailing: const Icon(Icons.chevron_right_rounded),
                onTap: () => SessionScreen.open(context, widget.m, '${x['id']}', label: '${x['label']}'),
              ),
          ]),
      ]),
    );
  }
}
