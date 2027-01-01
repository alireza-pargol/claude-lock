// Judging what a task did: accept it into the project, send it back with words, or turn it down.
import 'package:flutter/material.dart';

import 'api.dart';
import 'asks.dart';
import 'attach.dart';
import 'changes.dart';
import 'dictate.dart';
import 'guard.dart';
import 'markdown.dart';
import 'model.dart';
import 'widgets.dart';

/// It is done, and nobody has said yet whether it is good.
bool toReview(Map t) => t['review'] == 'open';

const _tests = {
  'ok': ('Tests passed', 'ok', Icons.verified_outlined),
  'failed': ('Tests failed', 'bad', Icons.error_outline_rounded),
  'unclear': ('Tests ran, the result is not clear', 'warn', Icons.help_outline_rounded),
  'running': ('Tests were started, no end is known', 'warn', Icons.help_outline_rounded),
};

/// Everything about one finished task that has to be known to judge it, on its screen. [next] shows another one.
class ReviewSection extends StatefulWidget {
  const ReviewSection(this.m, this.task, {super.key, this.next});
  final ComputerModel m;
  final Map task;
  final VoidCallback? next;
  @override
  State<ReviewSection> createState() => _ReviewSectionState();
}

class _ReviewSectionState extends State<ReviewSection> {
  late final Api api = widget.m.api.fork();
  final text = TextEditingController();
  String nonce = number();
  Map? d;
  String? error, doing;
  bool all = false, writing = false;

  Map<String, String> get place => {'task': '${widget.task['id']}'};

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void didUpdateWidget(ReviewSection old) {
    super.didUpdateWidget(old);
    if (['review', 'head', 'loose', 'commits'].any((k) => old.task[k] != widget.task[k])) _load();
  }

  @override
  void dispose() {
    api.close();
    text.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final r = await api.get('/v1/review?id=${widget.task['id']}', timeout: const Duration(seconds: 90)) as Map;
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

  Future<bool> _do(String action, String label, [Map<String, dynamic> body = const {}]) async {
    if (doing != null || !await Guard.instance.pass(context) || !mounted) return false;
    setState(() => doing = label);
    final r = await attempt(context, () => api.action(action, {'id': widget.task['id'], ...body}));
    await widget.m.refresh();
    await _load();
    if (mounted) setState(() => doing = null);
    return r != null;
  }

  Future<void> _accept() async {
    final d = this.d!, own = d['own'] == true;
    if (own &&
        !await confirm(context, 'Merge into ${d['into']}?', body: 'Its commits go into the project on ${widget.m.computer.name}. Nothing is pushed, and you can take it back.', yes: 'Merge')) {
      return;
    }
    await _do('task-accept', own ? 'Merging' : 'Saving', {'head': d['head'], 'into': d['into']});
  }

  Future<void> _back() async {
    FocusScope.of(context).unfocus();
    // the same number until it has arrived: trying again never sends it twice
    if (await _do('task-back', 'Sending back', {'text': text.text.trim(), 'nonce': nonce})) {
      nonce = number();
      text.clear();
      writing = false;
    }
  }

  void _say(String words) => setState(() {
        writing = true;
        text.text = words;
      });

  Widget _testRow(Map? t, bool open) {
    if (t == null) {
      return ListTile(
        leading: const Icon(Icons.science_outlined),
        title: const Text('Claude ran no tests'),
        trailing: open ? TextButton(onPressed: () => _say('Run the tests, and fix what fails.'), child: const Text('Ask for them')) : null,
      );
    }
    final (words, level, icon) = _tests['${t['state']}'] ?? _tests['unclear']!;
    final output = '${t['output'] ?? ''}', stale = t['stale'] == true;
    return ExpansionTile(
      leading: Icon(icon, color: levelColor(stale && level == 'ok' ? 'warn' : level)),
      title: Text(words),
      subtitle: Text([if (stale) 'Files were edited after that', '${t['command']}'.split('\n').first].join('\n'), maxLines: 3, overflow: TextOverflow.ellipsis),
      shape: const Border(),
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
          child: SizedBox(
              width: double.infinity,
              child: SelectableText(output.isEmpty ? 'It said nothing' : output,
                  textDirection: TextDirection.ltr, style: const TextStyle(fontFamily: 'monospace', fontSize: 12, height: 1.4))),
        ),
        if (open && (stale || level != 'ok'))
          Align(alignment: AlignmentDirectional.centerEnd, child: TextButton(onPressed: () => _say('Run the tests again, and fix what fails.'), child: const Text('Ask for them again'))),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final d = this.d, t = Theme.of(context), idle = doing == null && widget.m.busy == null;
    if (d == null) {
      return Section(help: 'review', title: 'Review', children: [
        if (error == null)
          const ListTile(leading: SizedBox.square(dimension: 20, child: CircularProgressIndicator(strokeWidth: 2)), title: Text('Looking at its work…'))
        else
          ListTile(title: Text(error!), trailing: TextButton(onPressed: _load, child: const Text('Try again'))),
      ]);
    }
    final own = d['own'] == true, state = '${d['review']}', open = state == 'open', into = '${d['into'] ?? ''}';
    final why = '${d['why'] ?? ''}', undo = '${d['undo'] ?? ''}';
    final files = ((d['files'] as Map?)?['list'] as List? ?? const []).cast<Map>(), hidden = (d['files'] as Map?)?['hidden'] as int? ?? 0;
    final n = files.length + hidden, commits = (d['commits'] as List).cast<Map>();
    int sum(String k) => files.fold(0, (s, f) => s + (f[k] as int? ?? 0));
    final shown = all ? files : files.take(6).toList();
    return Section(
      help: 'review',
      title: switch (state) { 'accepted' => 'Accepted', 'rejected' => 'Rejected', _ => 'Review' },
      subtitle: !own ? null : '$n file${n == 1 ? '' : 's'} · +${sum('add')} −${sum('del')} · ${commits.length} commit${commits.length == 1 ? '' : 's'}',
      children: [
        if (doing != null) const LinearProgressIndicator(minHeight: 2),
        if (error != null) ListTile(leading: const Icon(Icons.cloud_off_rounded), title: Text(error!), trailing: TextButton(onPressed: _load, child: const Text('Try again'))),
        _testRow(d['tests'] as Map?, open),
        if (!own)
          ListTile(
              leading: const Icon(Icons.folder_open_rounded),
              title: const Text('It worked in the project itself'),
              subtitle: const Text('What it changed is there already. To take something back: See the changes')),
        for (final f in shown)
          FileRow(f, onTap: () => Navigator.push(context, MaterialPageRoute(builder: (_) => FileScreen(widget.m, place, '${f['path']}', commit: 'all')))),
        if (files.length > shown.length || hidden > 0)
          ListTile(
              dense: true,
              title: Text(all ? '$hidden more are not shown' : 'Show ${n - shown.length} more'),
              onTap: all ? null : () => setState(() => all = true)),
        if (open && why.isNotEmpty)
          ListTile(
            leading: Icon(Icons.block_rounded, color: levelColor('warn')),
            title: Text(why),
            trailing: why.contains('fit the project')
                ? TextButton(onPressed: () => _say('The project changed in the meantime. Merge $into into your branch, resolve the conflicts so that both changes stay, run the tests, and commit.'), child: const Text('Ask for it'))
                : null,
          ),
        if (open)
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 12, 16, 14),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              if (!writing) ...[
                FilledButton.icon(
                    onPressed: idle && why.isEmpty ? _accept : null,
                    icon: Icon(own ? Icons.merge_rounded : Icons.check_rounded),
                    label: Text(own ? 'Accept and merge${into.isEmpty ? '' : ' into $into'}' : 'Accept', overflow: TextOverflow.ellipsis)),
                const SizedBox(height: 8),
                Row(children: [
                  Expanded(child: OutlinedButton.icon(onPressed: idle ? () => setState(() => writing = true) : null, icon: const Icon(Icons.reply_rounded), label: const Text('Send back'))),
                  const SizedBox(width: 8),
                  Expanded(
                      child: OutlinedButton.icon(
                          style: OutlinedButton.styleFrom(foregroundColor: t.colorScheme.error),
                          onPressed: idle ? () => _do('task-reject', 'Rejecting') : null,
                          icon: const Icon(Icons.close_rounded),
                          label: const Text('Reject'))),
                ]),
              ] else ...[
                TextField(
                    controller: text,
                    enabled: idle,
                    autofocus: text.text.isEmpty,
                    minLines: 2,
                    maxLines: 8,
                    onChanged: (_) => setState(() {}),
                    textDirection: text.text.isEmpty ? null : directionOf(text.text),
                    textCapitalization: TextCapitalization.sentences,
                    decoration: InputDecoration(
                        hintText: 'What should be different?', border: const OutlineInputBorder(), suffixIcon: DictateButton(text, enabled: idle, onChanged: () => setState(() {})))),
                const SizedBox(height: 8),
                Row(mainAxisAlignment: MainAxisAlignment.end, children: [
                  TextButton(onPressed: idle ? () => setState(() => writing = false) : null, child: const Text('Cancel')),
                  const SizedBox(width: 8),
                  FilledButton.icon(onPressed: idle && text.text.trim().isNotEmpty ? _back : null, icon: const Icon(Icons.reply_rounded), label: const Text('Send back')),
                ]),
                const SizedBox(height: 4),
                Text('The same Claude goes on${own ? ', in the same copy' : ''}', textAlign: TextAlign.center, style: t.textTheme.bodySmall!.copyWith(color: t.hintColor)),
              ],
            ]),
          )
        else ...[
          ListTile(
            leading: Icon(state == 'accepted' ? Icons.task_alt_rounded : Icons.do_not_disturb_on_outlined, color: levelColor(state == 'accepted' ? 'ok' : 'off')),
            title: Text(state == 'rejected'
                ? own ? 'Nothing was merged. Its work stays on its branch' : 'What it changed is still in the project'
                : into.isEmpty ? 'You have seen it' : 'Merged into $into'),
            subtitle: undo.isEmpty ? null : Text(undo),
            trailing: undo.isEmpty ? TextButton(onPressed: idle ? () => _do('task-reopen', 'Taking it back') : null, child: const Text('Take it back')) : null,
          ),
          if (widget.next != null)
            Padding(
                padding: const EdgeInsets.fromLTRB(16, 4, 16, 14),
                child: FilledButton.tonalIcon(onPressed: widget.next, icon: const Icon(Icons.arrow_forward_rounded), label: const Text('Next to review'))),
        ],
      ],
    );
  }
}
