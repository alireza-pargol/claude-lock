// Every paired computer on one screen: what needs you, what runs, what is finished, each below the computer it belongs to.
import 'package:flutter/material.dart';

import 'help.dart';
import 'model.dart';
import 'review.dart';
import 'session.dart';
import 'tasks.dart';
import 'widgets.dart';

/// What to show of each computer.
enum Show { all, needs, review, working, line, finished }

const _words = {Show.all: 'All', Show.needs: 'Needs you', Show.review: 'To review', Show.working: 'Working', Show.line: 'In line', Show.finished: 'Finished'};

Show _kind(Map task) => toReview(task) ? Show.review : switch ('${task['now']}') {
      'asks' => Show.needs,
      'waiting' => Show.line,
      'done' || 'failed' || 'stopped' => Show.finished,
      _ => Show.working,
    };

/// Questions of sessions that are no task, or whose task does not say so yet: a task that asks has a row of its own.
List<Map> _asks(ComputerModel m) {
  final told = {for (final t in m.tasks) if (_kind(t) == Show.needs) t['session']};
  return m.asks.where((a) => !told.contains(a['session'])).toList();
}

int _count(ComputerModel m, Show s) =>
    m.tasks.where((t) => _kind(t) == s).length + (s == Show.needs ? _asks(m).length + m.prompts.length : 0);

/// What waits for you, on all of them together.
int needsYou(Iterable<ComputerModel> all) => all.fold(0, (n, m) => n + _count(m, Show.needs));

/// The computers' names with their state, for the title of the app.
class ComputerName extends StatelessWidget {
  const ComputerName(this.m, {super.key});
  final ComputerModel m;
  @override
  Widget build(BuildContext context) {
    final n = _count(m, Show.needs);
    return Row(mainAxisSize: MainAxisSize.min, children: [
      Dot(m.level),
      const SizedBox(width: 10),
      Flexible(child: Text(m.computer.name, overflow: TextOverflow.ellipsis)),
      if (n > 0) ...[const SizedBox(width: 8), Badge(label: Text('$n'))],
    ]);
  }
}

class FleetScreen extends StatefulWidget {
  const FleetScreen(this.models, {super.key, required this.onOpen});
  final List<ComputerModel> models;
  final void Function(ComputerModel) onOpen; // show this one in the app
  @override
  State<FleetScreen> createState() => _FleetScreenState();
}

class _FleetScreenState extends State<FleetScreen> {
  Show show = Show.all;

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('All computers'), actions: const [HelpButton('fleet')]),
        body: ListenableBuilder(
          listenable: Listenable.merge(widget.models),
          builder: (context, _) => RefreshIndicator(
            onRefresh: () => Future.wait(widget.models.map((m) => m.refresh())),
            child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.fromLTRB(14, 8, 14, 32), children: [
              Wrap(spacing: 8, runSpacing: 4, children: [
                for (final s in Show.values)
                  ChoiceChip(
                    label: Text(s == Show.all ? _words[s]! : '${_words[s]} ${widget.models.fold(0, (n, m) => n + _count(m, s))}'),
                    selected: show == s,
                    onSelected: (_) => setState(() => show = s),
                  ),
              ]),
              for (final m in widget.models) _Computer(m, show, widget.models, () => widget.onOpen(m), key: ValueKey(m.computer.deviceId)),
            ]),
          ),
        ),
      );
}

class _Computer extends StatelessWidget {
  const _Computer(this.m, this.show, this.models, this.onOpen, {super.key});
  final ComputerModel m;
  final Show show;
  final List<ComputerModel> models;
  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    final all = show == Show.all, needs = all || show == Show.needs;
    final tasks = m.tasks.where((t) => all ? _kind(t) != Show.finished : _kind(t) == show).toList();
    final done = all ? m.tasks.where((t) => _kind(t) == Show.finished).toList() : const <Map>[];
    final mine = {for (final t in m.tasks) t['session']};
    final others = m.sessions.where((x) => !mine.contains(x['id'])).length;
    final rows = [
      if (m.st == null || m.error != null)
        ListTile(
          leading: Icon(m.error == null ? Icons.sync_rounded : Icons.cloud_off_rounded),
          title: Text(m.error == null ? 'Connecting…' : m.unpaired ? 'Not paired' : 'Not connected'),
          subtitle: m.error == null ? null : Text(m.st == null ? m.error! : '${m.error}\nBelow is what it said last.'),
        ),
      if (needs) ...[
        for (final a in _asks(m))
          ListTile(
            leading: const Icon(Icons.help_outline_rounded, color: Color(0xFFE01B24)),
            title: Text('${a['label']}', maxLines: 1, overflow: TextOverflow.ellipsis),
            subtitle: Text('${a['title']}', maxLines: 2, overflow: TextOverflow.ellipsis),
            trailing: const Pill('asks you', color: Color(0xFFE01B24)),
            onTap: () => SessionScreen.open(context, m, '${a['session']}', label: '${a['label']}'),
          ),
        for (final p in m.prompts)
          ListTile(
            leading: const Icon(Icons.help_outline_rounded, color: Color(0xFFE01B24)),
            title: Text('${p['label']}', maxLines: 1, overflow: TextOverflow.ellipsis),
            subtitle: Text('${p['question']}', maxLines: 2, overflow: TextOverflow.ellipsis),
            trailing: const Pill('asks you', color: Color(0xFFE01B24)),
            onTap: onOpen,
          ),
      ],
      for (final t in tasks) TaskRow(m, t, queue: models),
      for (final t in done.take(3)) TaskRow(m, t),
      if (all && others > 0)
        ListTile(
          leading: const Icon(Icons.terminal_rounded),
          title: Text('$others other session${others == 1 ? '' : 's'} open'),
          trailing: const Icon(Icons.chevron_right_rounded),
          onTap: onOpen,
        ),
      if (all && m.st != null && !m.givesTasks)
        ListTile(
          leading: const Icon(Icons.info_outline_rounded),
          title: const Text('No tasks from here yet'),
          subtitle: Text(m.controls
              ? 'Update Claude Lock on ${m.computer.name}'
              : 'At ${m.computer.name}: Claude Lock → Phone → Control sessions, or: claude-lock phone control on'),
        ),
    ];
    if (rows.isEmpty) rows.add(ListTile(title: Text(all ? 'Nothing to do here' : 'Nothing here')));
    return Section(
      title: m.computer.name,
      subtitle: m.st == null || m.error != null ? 'Not connected' : '${m.health['title']}',
      trailing: Row(mainAxisSize: MainAxisSize.min, children: [
        Dot(m.level),
        TextButton(onPressed: onOpen, child: const Text('Open')),
        if (m.givesTasks && m.error == null)
          IconButton.filledTonal(
              tooltip: 'Task for ${m.computer.name}', onPressed: () => ProjectsScreen.open(context, m), icon: const Icon(Icons.add_task_rounded)),
      ]),
      children: rows,
    );
  }
}
