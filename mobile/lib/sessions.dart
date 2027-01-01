// Claude's sessions on the computer: running, waiting for an answer, interrupted.
import 'package:flutter/material.dart';

import 'asks.dart';
import 'guard.dart';
import 'model.dart';
import 'overview.dart';
import 'session.dart';
import 'tasks.dart';
import 'widgets.dart';

class SessionsScreen extends StatelessWidget {
  const SessionsScreen(this.m, {super.key});
  final ComputerModel m;

  @override
  Widget build(BuildContext context) {
    final idle = m.busy == null, live = m.sessions, rest = m.stopped;
    return ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
      ...asks(context, m, onOpen: (a) => SessionScreen.open(context, m, '${a['session']}', label: '${a['label']}')),
      ...prompts(context, m),
      if (m.controls)
        Padding(
          padding: const EdgeInsets.only(top: 14),
          child: Wrap(spacing: 10, runSpacing: 4, children: [
            if (m.givesTasks)
              FilledButton.icon(
                  onPressed: () => ProjectsScreen.open(context, m), icon: const Icon(Icons.add_task_rounded), label: const Text('Task for a project')),
            FilledButton.tonalIcon(
              onPressed: () async {
                if (await Guard.instance.pass(context) && context.mounted) {
                  Navigator.push(context, MaterialPageRoute(builder: (_) => StartScreen(m)));
                }
              },
              icon: const Icon(Icons.add_rounded),
              label: const Text('Start or reopen a session')),
          ]),
        )
      else if (m.st?['remote'] != null)
        const Section(help: 'remote', title: 'Read and control sessions', children: [
          ListTile(
            leading: Icon(Icons.forum_rounded),
            title: Text('Off'),
            subtitle: Text('See what Claude does, write to it and answer its questions from here. Turn it on at the computer: '
                'Claude Lock → Phone → Control sessions, or: claude-lock phone control on'),
          ),
        ]),
      if (m.givesTasks) TaskSection(m),
      Section(
        help: 'sessions',
        title: 'Running',
        subtitle: live.isEmpty ? 'None' : '${live.length} session${live.length == 1 ? '' : 's'}',
        trailing: live.isEmpty
            ? null
            : Row(mainAxisSize: MainAxisSize.min, children: [
                TextButton(
                  onPressed: !idle
                      ? null
                      : m.anyFrozen
                          ? () => run(context, m, 'thaw', body: {'all': true}, label: 'Unfreezing')
                          : () => freezeAll(context, m),
                  child: Text(m.anyFrozen ? 'Unfreeze all' : 'Freeze all'),
                ),
                TextButton(
                  style: TextButton.styleFrom(foregroundColor: Theme.of(context).colorScheme.error),
                  onPressed: !idle
                      ? null
                      : () async {
                          if (await confirm(context, 'Kill ${live.length} Claude session${live.length == 1 ? '' : 's'}?',
                                  body: 'They stop at once. You can resume them from the interrupted list.',
                                  yes: 'Kill all',
                                  danger: true) &&
                              context.mounted) {
                            run(context, m, 'kill', body: {'all': true}, label: 'Ending sessions');
                          }
                        },
                  child: const Text('Kill all'),
                ),
              ]),
        children: live.isEmpty
            ? [
                const ListTile(
                    leading: Icon(Icons.bedtime_outlined), title: Text('No Claude sessions on this computer right now'))
              ]
            : [for (final x in live) m.controls ? _row(context, x) : _tile(context, x)],
      ),
      if (rest.isNotEmpty)
        Section(
          help: 'interrupted',
          title: 'Interrupted',
          subtitle: 'Resume reopens the conversation on the computer and tells Claude to continue',
          trailing: rest.length < 2
              ? null
              : Row(mainAxisSize: MainAxisSize.min, children: [
                  if (m.dismisses)
                    TextButton(
                        onPressed: !idle
                            ? null
                            : () async {
                                if (await confirm(context, 'Dismiss all ${rest.length} sessions?',
                                        body: 'They leave this list and are not resumed by themselves. Their conversations stay on the computer.',
                                        yes: 'Dismiss',
                                        danger: true) &&
                                    context.mounted) {
                                  run(context, m, 'dismiss', body: {'all': true}, label: 'Dismissing');
                                }
                              },
                        child: const Text('Dismiss all')),
                  TextButton(
                  onPressed: !idle
                      ? null
                      : () async {
                          if (await confirm(context, 'Resume all ${rest.length} sessions?', yes: 'Resume') && context.mounted) {
                            run(context, m, 'resume', body: {'all': true}, label: 'Resuming');
                          }
                        },
                  child: const Text('Resume all')),
                ]),
          children: [
            for (final d in rest)
              ListTile(
                leading: const Icon(Icons.pause_circle_outline_rounded),
                title: Text('${d['label'] ?? d['title'] ?? d['id']}', maxLines: 2, overflow: TextOverflow.ellipsis),
                subtitle: Text([if ('${d['why'] ?? ''}' != '') d['why'], ago(d['killed'] as num?)].join(' · ')),
                trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                  FilledButton.tonal(
                      onPressed: idle ? () => run(context, m, 'resume', body: {'id': d['id']}, label: 'Resuming') : null,
                      child: const Text('Resume')),
                  if (m.dismisses)
                    IconButton(
                        tooltip: 'Dismiss',
                        visualDensity: VisualDensity.compact,
                        icon: const Icon(Icons.close_rounded),
                        onPressed: idle ? () => run(context, m, 'dismiss', body: {'id': d['id']}, label: 'Dismissing') : null),
                ]),
              ),
          ],
        ),
    ]);
  }

  static String _home(Object? cwd) =>
      '${cwd ?? ''}'.replaceFirst(RegExp(r'^(/home/[^/]+|/Users/[^/]+|[A-Za-z]:\\Users\\[^\\]+)'), '~');

  /// With control: a tap opens the session, everything else is in there.
  Widget _row(BuildContext context, Map x) {
    final last = '${x['last_prompt'] ?? ''}';
    return ListTile(
      key: ValueKey(x['pid']),
      leading: Icon(x['where'] == 'VS Code' ? Icons.code_rounded : Icons.terminal_rounded),
      title: Text('${x['label'] ?? ''}', maxLines: 1, overflow: TextOverflow.ellipsis),
      subtitle: Text(['${_home(x['cwd'])} · ${x['where']}', if (last.isNotEmpty) '› $last'].join('\n'), maxLines: 2, overflow: TextOverflow.ellipsis),
      trailing: Row(mainAxisSize: MainAxisSize.min, children: [_pill(x), const Icon(Icons.chevron_right_rounded)]),
      onTap: '${x['id'] ?? ''}'.isEmpty ? null : () => SessionScreen.open(context, m, '${x['id']}', label: '${x['label'] ?? ''}'),
    );
  }

  Widget _pill(Map x) => x['frozen'] == true
        ? const Pill('frozen', color: Color(0xFF3584E4))
        : x['status'] == 'busy'
            ? const Pill('working', color: Color(0xFFC88800))
            : x['status'] == 'idle'
                ? const Pill('idle', color: Color(0xFF26A269))
                : x['status'] == 'waiting'
                    ? const Pill('asks you', color: Color(0xFFE01B24))
                    : const Pill('?');

  Widget _tile(BuildContext context, Map x) {
    final frozen = x['frozen'] == true, idle = m.busy == null;
    return ExpansionTile(
      key: ValueKey(x['pid']),
      shape: const Border(),
      leading: Icon(x['where'] == 'VS Code' ? Icons.code_rounded : Icons.terminal_rounded),
      title: Text('${x['label'] ?? ''}', maxLines: 1, overflow: TextOverflow.ellipsis),
      subtitle: Text('${_home(x['cwd'])} · ${x['where']}', maxLines: 1, overflow: TextOverflow.ellipsis),
      trailing: _pill(x),
      childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
      expandedCrossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _kv(context, 'Model', '${x['model'] ?? '' }'.isEmpty ? '—' : '${x['model']}'),
        _kv(context, 'Context', '${tok(x['context'] as num?)} tokens · ${tok(x['tokens_out'] as num?)} written'),
        _kv(context, 'Started', ago(x['started'] as num?)),
        _kv(context, 'PID', '${x['pid']}'),
        if ('${x['last_prompt'] ?? ''}' != '')
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: Text('› ${x['last_prompt']}',
                style: const TextStyle(fontStyle: FontStyle.italic), maxLines: 4, overflow: TextOverflow.ellipsis),
          ),
        Row(mainAxisAlignment: MainAxisAlignment.end, children: [
          TextButton.icon(
            onPressed: idle
                ? () => run(context, m, frozen ? 'thaw' : 'freeze',
                    body: {'pid': x['pid']}, label: frozen ? 'Unfreezing' : 'Freezing')
                : null,
            icon: Icon(frozen ? Icons.play_arrow_rounded : Icons.pause_rounded),
            label: Text(frozen ? 'Unfreeze' : 'Freeze'),
          ),
          TextButton.icon(
            style: TextButton.styleFrom(foregroundColor: Theme.of(context).colorScheme.error),
            onPressed: idle
                ? () async {
                    if (await confirm(context, 'Kill only "${x['label']}"?',
                            body: 'It stays resumable.', yes: 'Kill', danger: true) &&
                        context.mounted) {
                      run(context, m, 'kill', body: {'pid': x['pid']}, label: 'Ending the session');
                    }
                  }
                : null,
            icon: const Icon(Icons.stop_circle_outlined),
            label: const Text('Kill'),
          ),
        ]),
      ],
    );
  }

  Widget _kv(BuildContext context, String k, String v) => Padding(
        padding: const EdgeInsets.symmetric(vertical: 2),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SizedBox(width: 80, child: Text(k, style: TextStyle(color: Theme.of(context).hintColor))),
          Expanded(child: Text(v)),
        ]),
      );
}
