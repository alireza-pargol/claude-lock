// Ready-made prompts: your own, kept on the computer, and a few to start from.
import 'package:flutter/material.dart';

import 'api.dart';
import 'asks.dart';
import 'dictate.dart';
import 'guard.dart';
import 'markdown.dart';
import 'model.dart';
import 'widgets.dart';

/// To start from; the text can be changed before it is given.
const templates = {
  'Fix the tests': 'Run the tests. Find out why the failing ones fail, fix the cause, not the test, and run them again until all pass.',
  'Find bugs': 'Look for real bugs in the parts of this project that changed last. Fix those you are sure of, with a test for each, and list the rest.',
  'Review changes': 'Review the changes that are not committed yet: mistakes, missing cases, leftovers. Change nothing; tell me what you found, most important first.',
  'Update packages': 'Update the dependencies to their newest compatible versions, run the tests, and tell me what changed and what I should look at.',
  'Explain': 'Explain this project to me: what it does, how it is built, how to run it, and what is unfinished. Change nothing.',
};

/// Choose one, or look after your own. Comes back with the text of the one you tapped.
class PromptsScreen extends StatefulWidget {
  const PromptsScreen(this.m, {super.key, this.draft = ''});
  final ComputerModel m;
  final String draft; // what is written already: a new prompt starts with it

  static Future<String?> open(BuildContext context, ComputerModel m, {String draft = ''}) =>
      Navigator.push<String>(context, MaterialPageRoute(builder: (_) => PromptsScreen(m, draft: draft)));

  @override
  State<PromptsScreen> createState() => _PromptsScreenState();
}

class _PromptsScreenState extends State<PromptsScreen> {
  late final Api api = widget.m.api.fork();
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
    try {
      await widget.m.loadPrompts();
      if (mounted) setState(() => error = null);
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    }
  }

  Future<bool> _do(String action, Map<String, dynamic> body) async {
    if (busy || !await Guard.instance.pass(context) || !mounted) return false;
    setState(() => busy = true);
    final r = await attempt(context, () => api.action(action, body));
    await _load();
    if (mounted) setState(() => busy = false);
    return r != null;
  }

  Future<void> _edit([Map? p]) => Navigator.push(
      context, MaterialPageRoute(builder: (_) => _Edit(p, draft: widget.draft, save: (name, text) => _do('prompt-save', {if (p != null) 'id': p['id'], 'name': name, 'text': text}))));

  Widget _tile(String name, String text, {Widget? trailing, Key? key}) => ListTile(
        key: key,
        title: Text(name, textDirection: directionOf(name), style: const TextStyle(fontWeight: FontWeight.w600)),
        subtitle: Text(text.replaceAll(RegExp(r'\s+'), ' '), maxLines: 2, overflow: TextOverflow.ellipsis, textDirection: directionOf(text)),
        trailing: trailing,
        onTap: () => Navigator.pop(context, text),
      );

  @override
  Widget build(BuildContext context) {
    final l = widget.m.myPrompts;
    return Scaffold(
      appBar: AppBar(title: const Text('Ready-made prompts')),
      body: ListView(padding: const EdgeInsets.fromLTRB(14, 0, 14, 32), children: [
        if (busy) const LinearProgressIndicator(minHeight: 2),
        Section(
          help: 'prompts',
          title: 'Yours',
          subtitle: 'Kept on ${widget.m.computer.name}, the same on every phone',
          trailing: TextButton.icon(onPressed: busy ? null : _edit, icon: const Icon(Icons.add_rounded), label: const Text('New')),
          children: [
            if (error != null)
              ListTile(title: Text(error!), trailing: TextButton(onPressed: _load, child: const Text('Try again')))
            else if (l == null)
              const Padding(padding: EdgeInsets.all(20), child: Center(child: CircularProgressIndicator()))
            else if (l.isEmpty)
              ListTile(
                  leading: const Icon(Icons.bookmark_add_outlined),
                  title: Text(widget.draft.trim().isEmpty ? 'Save what you ask for often' : 'Save what you just wrote'),
                  subtitle: const Text('Then it is one tap, for tasks and for messages'),
                  onTap: _edit)
            else
              for (final p in l)
                _tile('${p['name']}', '${p['text']}',
                    key: ValueKey(p['id']),
                    trailing: PopupMenuButton<VoidCallback>(
                      tooltip: 'More',
                      onSelected: (f) => f(),
                      itemBuilder: (_) => [
                        PopupMenuItem(value: () => _edit(p), child: const Text('Change')),
                        if (p != l.first) PopupMenuItem(value: () => _do('prompt-first', {'id': p['id']}), child: const Text('To the top')),
                        PopupMenuItem(
                            value: () async {
                              if (await confirm(context, 'Remove “${p['name']}”?', yes: 'Remove', danger: true)) await _do('prompt-remove', {'id': p['id']});
                            },
                            child: const Text('Remove')),
                      ],
                    )),
          ],
        ),
        Section(title: 'To start from', children: [for (final t in templates.entries) _tile(t.key, t.value)]),
      ]),
    );
  }
}

class _Edit extends StatefulWidget {
  const _Edit(this.prompt, {required this.save, this.draft = ''});
  final Map? prompt;
  final String draft;
  final Future<bool> Function(String name, String text) save;
  @override
  State<_Edit> createState() => _EditState();
}

class _EditState extends State<_Edit> {
  late final name = TextEditingController(text: '${widget.prompt?['name'] ?? ''}');
  late final text = TextEditingController(text: '${widget.prompt?['text'] ?? widget.draft}');
  bool busy = false;

  @override
  void dispose() {
    name.dispose();
    text.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    setState(() => busy = true);
    final ok = await widget.save(name.text.trim(), text.text.trim());
    if (!mounted) return;
    setState(() => busy = false);
    if (ok) Navigator.pop(context);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: Text(widget.prompt == null ? 'New prompt' : 'Change the prompt')),
        body: ListView(padding: const EdgeInsets.fromLTRB(14, 14, 14, 32), children: [
          TextField(
              controller: name,
              maxLength: 40,
              onChanged: (_) => setState(() {}),
              textCapitalization: TextCapitalization.sentences,
              decoration: const InputDecoration(labelText: 'Name', border: OutlineInputBorder())),
          const SizedBox(height: 10),
          TextField(
              controller: text,
              minLines: 5,
              maxLines: 16,
              onChanged: (_) => setState(() {}),
              textDirection: text.text.isEmpty ? null : directionOf(text.text),
              textCapitalization: TextCapitalization.sentences,
              decoration: InputDecoration(
                  labelText: 'What Claude is told',
                  alignLabelWithHint: true,
                  border: const OutlineInputBorder(),
                  suffixIcon: DictateButton(text, enabled: !busy, onChanged: () => setState(() {})))),
          const SizedBox(height: 14),
          FilledButton(onPressed: busy || name.text.trim().isEmpty || text.text.trim().isEmpty ? null : _save, child: const Text('Save')),
        ]),
      );
}
