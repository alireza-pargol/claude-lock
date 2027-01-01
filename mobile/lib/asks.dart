// A session waits for you: a question with choices, a plan, or a step that needs your yes.
import 'package:flutter/material.dart';

import 'api.dart';
import 'dictate.dart';
import 'guard.dart';
import 'markdown.dart';
import 'model.dart';
import 'widgets.dart';

/// Sends an answer; true when it has arrived.
typedef Answer = Future<bool> Function(Map<String, dynamic> body);

/// Everything open on this computer, for the overview and the list of sessions.
List<Widget> asks(BuildContext context, ComputerModel m, {void Function(Map ask)? onOpen}) => m.asks.isEmpty
    ? const []
    : [
        Section(help: 'approvals', title: 'Waiting for you', subtitle: 'Answer here or at the computer: the first answer counts', children: [
          for (final a in m.asks)
            AskCard(a,
                key: ValueKey(a['id']),
                label: '${a['label']}',
                onOpen: onOpen == null ? null : () => onOpen(a),
                onAnswer: m.busy != null
                    ? null
                    : (body) async => await run(context, m, 'session-answer', body: body, label: 'Answering') != null),
        ]),
      ];

class AskCard extends StatefulWidget {
  const AskCard(this.ask, {super.key, required this.onAnswer, this.label, this.onOpen});
  final Map ask;
  final Answer? onAnswer;
  final String? label;
  final VoidCallback? onOpen;
  @override
  State<AskCard> createState() => _AskCardState();
}

class _AskCardState extends State<AskCard> {
  final Map<String, Set<String>> picked = {};
  final Map<String, TextEditingController> own = {};
  bool sending = false;

  Map get a => widget.ask;
  List<Map> get questions => ((a['questions'] as List?) ?? const []).cast<Map>();

  @override
  void dispose() {
    for (final c in own.values) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _send(Map<String, dynamic> body) async {
    if (sending || widget.onAnswer == null || !await Guard.instance.pass(context) || !mounted) return;
    setState(() => sending = true);
    await widget.onAnswer!({'ask': a['id'], ...body});
    if (mounted) setState(() => sending = false);
  }

  /// Asks for a sentence to go with a no. Null: cancelled.
  Future<String?> _why(String title, String yes) => showDialog<String>(context: context, builder: (_) => _Why(title, yes));

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context), ready = widget.onAnswer != null && !sending;
    final kind = a['kind'];
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
        if (widget.label != null)
          Row(children: [
            Expanded(child: Text(widget.label!, style: TextStyle(color: t.hintColor), maxLines: 1, overflow: TextOverflow.ellipsis)),
            if (widget.onOpen != null) TextButton(onPressed: widget.onOpen, child: const Text('Open')),
          ]),
        ...switch (kind) {
          'question' => _question(t, ready),
          'plan' => _plan(t, ready),
          _ => _approval(t, ready),
        },
        if (sending) const Padding(padding: EdgeInsets.only(top: 8), child: LinearProgressIndicator(minHeight: 2)),
      ]),
    );
  }

  Widget _buttons(List<Widget> l) => Padding(
      padding: const EdgeInsets.only(top: 10), child: Wrap(alignment: WrapAlignment.end, spacing: 8, runSpacing: 4, children: l));

  // ---------- a question ----------
  String? _answer(Map q) {
    final k = '${q['question']}', typed = own[k]?.text.trim() ?? '';
    final l = [for (final o in (q['options'] as List? ?? const [])) if (picked[k]?.contains('${o['label']}') ?? false) '${o['label']}', if (typed.isNotEmpty) typed];
    return l.isEmpty ? null : l.join(', ');
  }

  List<Widget> _question(ThemeData t, bool ready) => [
        for (final q in questions) ..._one(t, q, ready),
        _buttons([
          TextButton(onPressed: ready ? () => _send({'yes': false}) : null, child: const Text('Close without an answer')),
          FilledButton(
              onPressed: ready && questions.every((q) => _answer(q) != null)
                  ? () => _send({'yes': true, 'answers': {for (final q in questions) '${q['question']}': _answer(q)!}})
                  : null,
              child: const Text('Answer')),
        ]),
      ];

  List<Widget> _one(ThemeData t, Map q, bool ready) {
    final k = '${q['question']}', many = q['multiSelect'] == true;
    final mine = picked.putIfAbsent(k, () => {});
    final text = own.putIfAbsent(k, TextEditingController.new);
    return [
      Padding(
        padding: const EdgeInsets.only(top: 6, bottom: 4),
        child: Text(k, textDirection: directionOf(k), style: t.textTheme.titleSmall!.copyWith(fontWeight: FontWeight.w700)),
      ),
      if (many) Text('Choose one or more', style: t.textTheme.bodySmall!.copyWith(color: t.hintColor)),
      for (final o in (q['options'] as List? ?? const []).cast<Map>())
        () {
          final l = '${o['label']}', on = mine.contains(l), sub = '${o['description'] ?? ''}', look = '${o['preview'] ?? ''}';
          return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            MergeSemantics(
              child: Semantics(
                checked: on,
                inMutuallyExclusiveGroup: !many,
                child: ListTile(
                  contentPadding: EdgeInsets.zero,
                  dense: true,
                  leading: Icon(
                      many
                          ? (on ? Icons.check_box_rounded : Icons.check_box_outline_blank_rounded)
                          : (on ? Icons.radio_button_checked_rounded : Icons.radio_button_off_rounded),
                      color: on ? t.colorScheme.primary : null),
                  title: Text(l, textDirection: directionOf(l), style: const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w600)),
                  subtitle: sub.isEmpty ? null : Text(sub, textDirection: directionOf(sub)),
                  onTap: !ready
                      ? null
                      : () => setState(() {
                            if (many) {
                              on ? mine.remove(l) : mine.add(l);
                            } else {
                              mine
                                ..clear()
                                ..add(l);
                              text.clear();
                            }
                          }),
                ),
              ),
            ),
            if (on && look.isNotEmpty) CodeBox(look),
          ]);
        }(),
      TextField(
        controller: text,
        enabled: ready,
        minLines: 1,
        maxLines: 4,
        decoration: InputDecoration(
            isDense: true,
            hintText: many ? 'Something else as well' : 'Something else',
            suffixIcon: DictateButton(text, enabled: ready, onChanged: () => setState(() => many || text.text.trim().isEmpty ? null : mine.clear()))),
        onChanged: (v) => setState(() {
          if (!many && v.trim().isNotEmpty) mine.clear();
        }),
      ),
      const SizedBox(height: 6),
    ];
  }

  // ---------- a plan ----------
  List<Widget> _plan(ThemeData t, bool ready) => [
        Text('Plan ready', style: t.textTheme.titleSmall!.copyWith(fontWeight: FontWeight.w700)),
        const SizedBox(height: 6),
        Markdown('${a['body']}'),
        if (a['cut'] == true) _cut(t),
        _buttons([
          OutlinedButton(
              onPressed: ready
                  ? () async {
                      final s = await _why('What should be different?', 'Send back');
                      if (s != null) await _send({'yes': false, 'say': s});
                    }
                  : null,
              child: const Text('Change it')),
          FilledButton(onPressed: ready ? () => _send({'yes': true}) : null, child: const Text('Approve the plan')),
        ]),
      ];

  // ---------- a step ----------
  Widget _cut(ThemeData t) => Padding(
        padding: const EdgeInsets.only(top: 6),
        child: Text('Too long to show completely. If you are not sure, look at it on the computer.',
            style: t.textTheme.bodySmall!.copyWith(color: t.colorScheme.error, fontWeight: FontWeight.w600)),
      );

  List<Widget> _approval(ThemeData t, bool ready) {
    final always = ((a['always'] as List?) ?? const []).cast<Map>();
    return [
      Text('${a['title']}', textDirection: directionOf('${a['title']}'), style: t.textTheme.titleSmall!.copyWith(fontWeight: FontWeight.w700)),
      ToolBody(a),
      if (a['cut'] == true) _cut(t),
      _buttons([
        TextButton(
            onPressed: ready
                ? () async {
                    final s = await _why('Why not? Claude reads it', 'Deny');
                    if (s != null) await _send({'yes': false, 'say': s});
                  }
                : null,
            child: const Text('Deny, because…')),
        OutlinedButton(onPressed: ready ? () => _send({'yes': false}) : null, child: const Text('Deny')),
        FilledButton(onPressed: ready ? () => _send({'yes': true}) : null, child: const Text('Approve')),
      ]),
      for (final r in always)
        Align(
          alignment: AlignmentDirectional.centerEnd,
          child: TextButton(
              onPressed: ready ? () => _send({'yes': true, 'always': r['n']}) : null,
              child: Text('Approve · ${r['label']}', textAlign: TextAlign.end)),
        ),
    ];
  }
}

class _Why extends StatefulWidget {
  const _Why(this.title, this.yes);
  final String title, yes;
  @override
  State<_Why> createState() => _WhyState();
}

class _WhyState extends State<_Why> {
  final c = TextEditingController();
  @override
  void dispose() {
    c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
        title: Text(widget.title),
        content: TextField(controller: c, autofocus: true, minLines: 1, maxLines: 6, onChanged: (_) => setState(() {}), decoration: InputDecoration(suffixIcon: DictateButton(c, onChanged: () => setState(() {})))),
        actions: [
          TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
          FilledButton(onPressed: c.text.trim().isEmpty ? null : () => Navigator.pop(context, c.text.trim()), child: Text(widget.yes)),
        ],
      );
}

/// What a tool does: where, the command or text, and changes as removed and added lines.
class ToolBody extends StatelessWidget {
  const ToolBody(this.d, {super.key});
  final Map d;
  @override
  Widget build(BuildContext context) {
    final detail = '${d['detail'] ?? ''}', body = '${d['body'] ?? ''}';
    final small = Theme.of(context).textTheme.bodySmall!.copyWith(color: Theme.of(context).hintColor);
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      if (detail.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 2), child: Text(detail, textDirection: TextDirection.ltr, style: small)),
      if (body.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 6), child: _tall(CodeBox(body, wrap: true))),
      for (final e in ((d['edits'] as List?) ?? const []).cast<Map>()) ...[
        const SizedBox(height: 6),
        if ('${e['old']}' != '') _tall(CodeBox(_mark('${e['old']}', '−'), color: levelColor('bad').withValues(alpha: .13))),
        if ('${e['new']}' != '') _tall(CodeBox(_mark('${e['new']}', '+'), color: levelColor('ok').withValues(alpha: .15))),
      ],
    ]);
  }

  static String _mark(String s, String sign) => s.split('\n').map((l) => '$sign $l').join('\n');
  static Widget _tall(Widget w) => ConstrainedBox(constraints: const BoxConstraints(maxHeight: 320), child: SingleChildScrollView(primary: false, child: w));
}

/// Says why something failed, the way [run] does, for screens with their own connection. [say]: where to.
Future<Map?> attempt(BuildContext context, Future<Map> Function() go, {bool quiet = false, void Function(String)? say}) async {
  final bar = ScaffoldMessenger.of(context);
  final tell = say ??
      (String t) => bar
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(content: Text(t)));
  try {
    final r = await go();
    if (!quiet) tell('✓ ${r['message'] ?? 'Done'}');
    return r;
  } on ApiError catch (e) {
    tell('✗ ${e.message}');
    return null;
  }
}
