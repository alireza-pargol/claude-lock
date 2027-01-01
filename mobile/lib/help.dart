// The help behind every "?": what a section is, what it shows, what its switches do. The words are in
// assets/help.json, the same file the computer apps use (scripts/version.sh copies it).
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart' show rootBundle;
import 'package:url_launcher/url_launcher.dart';

Future<Map<String, dynamic>> _load() async => jsonDecode(await rootBundle.loadString('assets/help.json')) as Map<String, dynamic>;

Future<void> openLink(String url) => launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);

/// Opens one of the download pages: throne_android, tailscale, app.
Future<void> openDownload(String name) async => openLink('${(await _load())['links'][name]}');

Future<void> openGuide([String page = 'start/quick-start.md']) async => openLink('${(await _load())['docs']}$page');

Future<void> showHelp(BuildContext context, String topic) async {
  final h = await _load();
  final t = (h['topics'] as Map)[topic] as Map;
  final elsewhere = (t['not_on_phone'] as List?) ?? const []; // in another section here, or only at the computer
  final items = (t['items'] as List).cast<List>().where((i) => !elsewhere.contains(i[0]));
  if (!context.mounted) return;
  await showModalBottomSheet<void>(
    context: context,
    showDragHandle: true,
    isScrollControlled: true,
    useSafeArea: true,
    builder: (c) {
      final s = Theme.of(c).textTheme;
      return SafeArea(
        child: ListView(shrinkWrap: true, padding: const EdgeInsets.fromLTRB(20, 0, 20, 16), children: [
          Text('${t['title']}', style: s.titleLarge!.copyWith(fontWeight: FontWeight.w700)),
          const SizedBox(height: 8),
          Text('${t['what']}', style: s.bodyLarge),
          for (final i in items) ...[
            const SizedBox(height: 14),
            Text('${i[0]}', style: s.titleSmall!.copyWith(fontWeight: FontWeight.w700)),
            Text('${i[1]}', style: s.bodyMedium),
          ],
          const SizedBox(height: 16),
          OutlinedButton.icon(
              onPressed: () => openLink('${h['docs']}${t['doc']}'),
              icon: const Icon(Icons.menu_book_rounded),
              label: const Text('Read more in the guide')),
        ]),
      );
    },
  );
}

class HelpButton extends StatelessWidget {
  const HelpButton(this.topic, {super.key, this.color});
  final String topic;
  final Color? color;
  @override
  Widget build(BuildContext context) => IconButton(
      tooltip: 'What is this?',
      visualDensity: VisualDensity.compact,
      color: color ?? Theme.of(context).hintColor, icon: const Icon(Icons.help_outline_rounded), onPressed: () => showHelp(context, topic));
}
