// Claude's sessions on the computer: running, waiting for an answer, interrupted.
import 'package:flutter/material.dart';

import 'model.dart';
import 'overview.dart';
import 'widgets.dart';

class SessionsScreen extends StatelessWidget {
  const SessionsScreen(this.m, {super.key});
  final ComputerModel m;

  @override
  Widget build(BuildContext context) {
    final idle = m.busy == null, live = m.sessions, rest = m.stopped;
    return ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
      ...prompts(context, m),
      Section(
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
            : [for (final x in live) _tile(context, x)],
      ),
      if (rest.isNotEmpty)
        Section(
          title: 'Interrupted',
          subtitle: 'Resume reopens the conversation on the computer and tells Claude to continue',
          trailing: rest.length < 2
              ? null
              : TextButton(
                  onPressed: !idle
                      ? null
                      : () async {
                          if (await confirm(context, 'Resume all ${rest.length} sessions?', yes: 'Resume') && context.mounted) {
                            run(context, m, 'resume', body: {'all': true}, label: 'Resuming');
                          }
                        },
                  child: const Text('Resume all')),
          children: [
            for (final d in rest)
              ListTile(
                leading: const Icon(Icons.pause_circle_outline_rounded),
                title: Text('${d['label'] ?? d['title'] ?? d['id']}', maxLines: 2, overflow: TextOverflow.ellipsis),
                subtitle: Text([if ('${d['why'] ?? ''}' != '') d['why'], ago(d['killed'] as num?)].join(' · ')),
                trailing: FilledButton.tonal(
                    onPressed: idle ? () => run(context, m, 'resume', body: {'id': d['id']}, label: 'Resuming') : null,
                    child: const Text('Resume')),
              ),
          ],
        ),
    ]);
  }

  static String _home(Object? cwd) =>
      '${cwd ?? ''}'.replaceFirst(RegExp(r'^(/home/[^/]+|/Users/[^/]+|[A-Za-z]:\\Users\\[^\\]+)'), '~');

  Widget _tile(BuildContext context, Map x) {
    final frozen = x['frozen'] == true, idle = m.busy == null;
    final pill = frozen
        ? const Pill('frozen', color: Color(0xFF3584E4))
        : x['status'] == 'busy'
            ? const Pill('working', color: Color(0xFFC88800))
            : x['status'] == 'idle'
                ? const Pill('idle', color: Color(0xFF26A269))
                : const Pill('?');
    return ExpansionTile(
      key: ValueKey(x['pid']),
      shape: const Border(),
      leading: Icon(x['where'] == 'VS Code' ? Icons.code_rounded : Icons.terminal_rounded),
      title: Text('${x['label'] ?? ''}', maxLines: 1, overflow: TextOverflow.ellipsis),
      subtitle: Text('${_home(x['cwd'])} · ${x['where']}', maxLines: 1, overflow: TextOverflow.ellipsis),
      trailing: pill,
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
