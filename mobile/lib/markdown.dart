// What Claude writes: the part of Markdown it uses, each paragraph in its own direction.
import 'package:flutter/material.dart';

final _rtl = RegExp(r'[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC]');
final _strong = RegExp(r'[A-Za-z\u00C0-\u02AF\u0370-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC\u3040-\u9FFF\uAC00-\uD7AF]');

final _rtlWord = RegExp(r'[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC\u200C]+');
final _ltrWord = RegExp(r'[A-Za-z\u00C0-\u02AF][\w\u00C0-\u02AF./:@-]*');
final _code = RegExp(r'`[^`]*`|\]\([^)]*\)');

/// Right to left when its first letter is. A sentence that only starts with a foreign name ("VPN …", "`git` …")
/// goes by most of its words.
TextDirection directionOf(String text) {
  final m = _strong.firstMatch(text);
  if (m == null) return TextDirection.ltr;
  if (_rtl.hasMatch(m[0]!)) return TextDirection.rtl;
  if (!_rtl.hasMatch(text)) return TextDirection.ltr;
  final prose = text.replaceAll(_code, ' ');
  final rtl = _rtlWord.allMatches(prose).length;
  return rtl > 0 && rtl >= _ltrWord.allMatches(prose).length ? TextDirection.rtl : TextDirection.ltr;
}

class Markdown extends StatelessWidget {
  const Markdown(this.text, {super.key});
  final String text;

  @override
  Widget build(BuildContext context) => SelectionArea(
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: _blocks(context)),
      );

  static final _fence = RegExp(r'^\s*(```+|~~~+)');
  static final _head = RegExp(r'^(#{1,6})\s+(.*)$');
  static final _item = RegExp(r'^(\s*)([-*+]|\d+[.)])\s+(.*)$');
  static final _table = RegExp(r'^\s*\|.*\|\s*$');
  static final _line = RegExp(r'^\s*([-*_])(\s*\1){2,}\s*$');

  List<Widget> _blocks(BuildContext context) {
    final t = Theme.of(context), base = t.textTheme.bodyMedium!.copyWith(height: 1.45);
    final out = <Widget>[], para = <String>[], lines = text.replaceAll('\r\n', '\n').split('\n');
    void add(Widget w, [double top = 8]) => out.add(Padding(padding: EdgeInsets.only(top: out.isEmpty ? 0 : top), child: w));
    void flush() {
      if (para.isEmpty) return;
      final p = para.join('\n');
      para.clear();
      add(Text.rich(inline(p, base, t), textDirection: directionOf(p)));
    }

    for (var i = 0; i < lines.length; i++) {
      final l = lines[i];
      final f = _fence.firstMatch(l);
      if (f != null) {
        flush();
        final code = <String>[];
        while (++i < lines.length && !lines[i].trimLeft().startsWith(f[1]!)) {
          code.add(lines[i]);
        }
        add(CodeBox(code.join('\n')));
        continue;
      }
      if (_table.hasMatch(l)) {
        flush();
        final rows = <List<String>>[];
        for (; i < lines.length && _table.hasMatch(lines[i]); i++) {
          final cells = lines[i].trim().replaceAll(RegExp(r'^\||\|$'), '').split(RegExp(r'(?<!\\)\|'));
          if (!cells.every((c) => RegExp(r'^\s*:?-+:?\s*$').hasMatch(c))) rows.add([for (final c in cells) c.trim().replaceAll(r'\|', '|')]);
        }
        i--;
        add(_tableOf(rows, base, t));
        continue;
      }
      final h = _head.firstMatch(l), it = _item.firstMatch(l);
      if (l.trim().isEmpty) {
        flush();
      } else if (h != null) {
        flush();
        final size = switch (h[1]!.length) { 1 => 20.0, 2 => 18.0, _ => 16.0 };
        add(Text.rich(inline(h[2]!, base.copyWith(fontSize: size, fontWeight: FontWeight.w700), t), textDirection: directionOf(h[2]!)), 14);
      } else if (_line.hasMatch(l)) {
        flush();
        add(const Divider(height: 1));
      } else if (it != null) {
        flush();
        final dir = directionOf(it[3]!);
        final mark = it[2]!.length > 1 ? it[2]! : '•';
        add(
            Padding(
              padding: EdgeInsetsDirectional.only(start: 4 + 8.0 * (it[1]!.length ~/ 2).clamp(0, 5)).resolve(dir),
              child: Row(textDirection: dir, crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('$mark  ', style: base, textDirection: dir),
                Expanded(child: Text.rich(inline(it[3]!, base, t), textDirection: dir)),
              ]),
            ),
            4);
      } else if (l.trimLeft().startsWith('>')) {
        flush();
        final q = l.trimLeft().substring(1).trim();
        add(
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10),
              decoration: BoxDecoration(border: BorderDirectional(start: BorderSide(color: t.dividerColor, width: 3))),
              child: Text.rich(inline(q, base.copyWith(color: t.hintColor), t), textDirection: directionOf(q)),
            ),
            4);
      } else {
        para.add(l.trim());
      }
    }
    flush();
    return out;
  }

  Widget _tableOf(List<List<String>> rows, TextStyle base, ThemeData t) {
    if (rows.isEmpty) return const SizedBox();
    final n = rows.map((r) => r.length).reduce((a, b) => a > b ? a : b);
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: Table(
        defaultColumnWidth: const _Fitting(260),
        border: TableBorder.all(color: t.dividerColor.withValues(alpha: .5), borderRadius: BorderRadius.circular(6)),
        children: [
          for (final (i, r) in rows.indexed)
            TableRow(children: [
              for (var c = 0; c < n; c++)
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
                  child: Text.rich(inline(c < r.length ? r[c] : '', i == 0 ? base.copyWith(fontWeight: FontWeight.w700) : base, t),
                      textDirection: directionOf(c < r.length ? r[c] : '')),
                ),
            ]),
        ],
      ),
    );
  }

  static final _inline = RegExp(r'`([^`\n]+)`|\*\*(.+?)\*\*|(?<![\w*])\*([^*\s][^*\n]*?)\*(?![\w*])|\[([^\]\n]+)\]\(([^)\s]+)\)', dotAll: true);

  static TextSpan inline(String s, TextStyle style, ThemeData t) {
    final spans = <InlineSpan>[];
    var at = 0;
    for (final m in _inline.allMatches(s)) {
      if (m.start > at) spans.add(TextSpan(text: s.substring(at, m.start)));
      if (m[1] != null) {
        spans.add(TextSpan(
            text: m[1],
            style: TextStyle(fontFamily: 'monospace', fontSize: (style.fontSize ?? 14) * .92, backgroundColor: t.colorScheme.onSurface.withValues(alpha: .08))));
      } else if (m[2] != null) {
        spans.add(inline(m[2]!, const TextStyle(fontWeight: FontWeight.w700), t));
      } else if (m[3] != null) {
        spans.add(inline(m[3]!, const TextStyle(fontStyle: FontStyle.italic), t));
      } else {
        spans.add(TextSpan(text: m[4], style: TextStyle(color: t.colorScheme.primary)));
      }
      at = m.end;
    }
    if (at < s.length) spans.add(TextSpan(text: s.substring(at)));
    return TextSpan(style: style, children: spans);
  }
}

/// As wide as its longest cell, up to a limit.
class _Fitting extends IntrinsicColumnWidth {
  const _Fitting(this.most);
  final double most;
  @override
  double maxIntrinsicWidth(Iterable<RenderBox> cells, double containerWidth) => super.maxIntrinsicWidth(cells, containerWidth).clamp(0, most);
  @override
  double minIntrinsicWidth(Iterable<RenderBox> cells, double containerWidth) => super.minIntrinsicWidth(cells, containerWidth).clamp(0, most);
}

/// Code, a command, a tool's answer: always left to right, scrolls sideways instead of breaking lines.
class CodeBox extends StatelessWidget {
  const CodeBox(this.text, {super.key, this.wrap = false, this.color});
  final String text;
  final bool wrap;
  final Color? color;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final body = Text(text, textDirection: TextDirection.ltr, softWrap: wrap, style: TextStyle(fontFamily: 'monospace', fontSize: 12.5, height: 1.4, color: t.colorScheme.onSurface));
    return Container(
      width: double.infinity,
      decoration: BoxDecoration(color: color ?? t.colorScheme.onSurface.withValues(alpha: .06), borderRadius: BorderRadius.circular(8)),
      child: wrap
          ? Padding(padding: const EdgeInsets.all(10), child: body)
          : SingleChildScrollView(scrollDirection: Axis.horizontal, padding: const EdgeInsets.all(10), child: body),
    );
  }
}
