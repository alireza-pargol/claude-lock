import 'package:flutter/material.dart';

import 'api.dart';
import 'help.dart';
import 'model.dart';

const levelColors = {
  'ok': Color(0xFF2EC27E),
  'bad': Color(0xFFE01B24),
  'warn': Color(0xFFE5A50A),
  'off': Color(0xFF77767B),
  'busy': Color(0xFF3584E4),
};

Color levelColor(String? l) => levelColors[l] ?? levelColors['off']!;

IconData levelIcon(String? l) => switch (l) {
      'ok' => Icons.verified_user_rounded,
      'bad' => Icons.error_rounded,
      'warn' => Icons.warning_rounded,
      'busy' => Icons.sync_rounded,
      _ => Icons.shield_outlined,
    };

String ago(num? t) {
  if (t == null || t == 0) return '—';
  final d = DateTime.now().millisecondsSinceEpoch / 1000 - t;
  if (d < 5) return 'just now';
  if (d < 60) return '${d.toInt()} s ago';
  if (d < 3600) return '${d ~/ 60} min ago';
  if (d < 86400) return '${d ~/ 3600} h ago';
  final dt = DateTime.fromMillisecondsSinceEpoch((t * 1000).toInt());
  return '${dt.month}/${dt.day}';
}

String tok(num? n) {
  if (n == null) return '—';
  if (n >= 1e6) return '${(n / 1e6).toStringAsFixed(1)}M';
  if (n >= 1e3) return '${(n / 1e3).round()}k';
  return '$n';
}

class StatusHero extends StatelessWidget {
  const StatusHero({super.key, required this.level, required this.title, required this.detail, this.chips = const [], this.action, this.help});
  final String level, title, detail;
  final String? help; // its topic in help.json
  final List<String> chips;
  final Widget? action; // the one thing to do now, as a big button

  @override
  Widget build(BuildContext context) {
    final c = levelColor(level);
    return Container(
      padding: const EdgeInsets.fromLTRB(20, 20, 20, 16),
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(24),
        gradient: LinearGradient(
          colors: [Color.lerp(c, Colors.black, .28)!, c],
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
        ),
        boxShadow: [BoxShadow(color: c.withValues(alpha: .25), blurRadius: 18, offset: const Offset(0, 6))],
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Container(
            width: 56,
            height: 56,
            decoration: BoxDecoration(color: Colors.white.withValues(alpha: .18), shape: BoxShape.circle),
            child: Icon(levelIcon(level), color: Colors.white, size: 30),
          ),
          const SizedBox(width: 16),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text(title,
                  style: const TextStyle(color: Colors.white, fontSize: 24, fontWeight: FontWeight.w800)),
              if (detail.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.only(top: 2),
                  child: Text(detail, style: TextStyle(color: Colors.white.withValues(alpha: .92))),
                ),
            ]),
          ),
          if (help != null) HelpButton(help!, color: Colors.white),
        ]),
        if (action != null) ...[const SizedBox(height: 16), action!],
        if (chips.isNotEmpty) ...[
          const SizedBox(height: 14),
          Wrap(spacing: 6, runSpacing: 6, children: [
            for (final t in chips)
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 4),
                decoration: BoxDecoration(
                    color: Colors.white.withValues(alpha: .18), borderRadius: BorderRadius.circular(99)),
                child: Text(t,
                    style: const TextStyle(color: Colors.white, fontSize: 12.5, fontWeight: FontWeight.w600)),
              ),
          ]),
        ],
      ]),
    );
  }
}

/// The big white button inside a StatusHero.
class HeroButton extends StatelessWidget {
  const HeroButton(this.label, this.icon, this.onPressed, {super.key});
  final String label;
  final IconData icon;
  final VoidCallback? onPressed;
  @override
  Widget build(BuildContext context) => SizedBox(
        width: double.infinity,
        child: FilledButton.icon(
          style: FilledButton.styleFrom(
            backgroundColor: Colors.white,
            foregroundColor: const Color(0xFF1A5FB4),
            disabledBackgroundColor: Colors.white.withValues(alpha: .6),
            disabledForegroundColor: const Color(0xFF1A5FB4),
            minimumSize: const Size(0, 52),
            textStyle: Theme.of(context).textTheme.titleMedium!.copyWith(fontSize: 17, fontWeight: FontWeight.w800),
          ),
          onPressed: onPressed,
          icon: Icon(icon),
          label: Text(label),
        ),
      );
}

class Section extends StatelessWidget {
  const Section({super.key, required this.title, required this.children, this.trailing, this.subtitle, this.help});
  final String? help; // its topic in help.json: shows a "?" beside the title
  final String title;
  final String? subtitle;
  final Widget? trailing;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 22),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(4, 0, 4, 8),
          child: Row(children: [
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(title, style: t.textTheme.titleMedium!.copyWith(fontWeight: FontWeight.w700)),
                if (subtitle != null)
                  Text(subtitle!, style: t.textTheme.bodySmall!.copyWith(color: t.hintColor)),
              ]),
            ),
            if (trailing != null) trailing!,
            if (help != null) HelpButton(help!),
          ]),
        ),
        Card(
          margin: EdgeInsets.zero,
          clipBehavior: Clip.antiAlias,
          child: Column(children: _divided(children, t)),
        ),
      ]),
    );
  }

  static List<Widget> _divided(List<Widget> items, ThemeData t) {
    final res = <Widget>[];
    for (var i = 0; i < items.length; i++) {
      if (i > 0) res.add(Divider(height: 1, indent: 16, endIndent: 16, color: t.dividerColor.withValues(alpha: .4)));
      res.add(items[i]);
    }
    return res;
  }
}

class Dot extends StatelessWidget {
  const Dot(this.level, {super.key});
  final String? level;
  @override
  Widget build(BuildContext context) {
    final c = levelColor(level);
    return Container(
      width: 10,
      height: 10,
      decoration: BoxDecoration(
        color: level == 'off' ? c.withValues(alpha: .4) : c,
        shape: BoxShape.circle,
        boxShadow: level == 'off' ? null : [BoxShadow(color: c.withValues(alpha: .6), blurRadius: 6)],
      ),
    );
  }
}

class StatusRow extends StatelessWidget {
  const StatusRow(this.icon, this.title, this.subtitle, this.level, {super.key, this.onTap});
  final IconData icon;
  final String title, subtitle;
  final String? level;
  final VoidCallback? onTap;
  @override
  Widget build(BuildContext context) => ListTile(
        leading: Icon(icon),
        title: Text(title),
        subtitle: subtitle.isEmpty ? null : Text(subtitle),
        trailing: level == null ? null : Dot(level),
        onTap: onTap,
      );
}

class Pill extends StatelessWidget {
  const Pill(this.text, {super.key, this.color});
  final String text;
  final Color? color;
  @override
  Widget build(BuildContext context) {
    final c = color ?? Theme.of(context).colorScheme.primary;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(color: c.withValues(alpha: .16), borderRadius: BorderRadius.circular(6)),
      child: Text(text, style: TextStyle(color: c, fontSize: 11.5, fontWeight: FontWeight.w700)),
    );
  }
}

class StatTile extends StatelessWidget {
  const StatTile(this.value, this.label, {super.key, this.level});
  final String value, label;
  final String? level;
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Expanded(
      child: Card(
        margin: EdgeInsets.zero,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            FittedBox(
              child: Text(value,
                  style: TextStyle(
                      fontSize: 19,
                      fontWeight: FontWeight.w800,
                      color: level == null ? null : levelColor(level),
                      fontFeatures: const [FontFeature.tabularFigures()])),
            ),
            Text(label, style: t.textTheme.bodySmall!.copyWith(color: t.hintColor), maxLines: 1),
          ]),
        ),
      ),
    );
  }
}

/// 24 bars: height and color = uptime of that hour; the blue line = latency.
class UptimeBars extends StatelessWidget {
  const UptimeBars(this.hours, {super.key});
  final List<dynamic> hours;
  @override
  Widget build(BuildContext context) =>
      CustomPaint(size: const Size(double.infinity, 84), painter: _BarsPainter(hours, Theme.of(context)));
}

class _BarsPainter extends CustomPainter {
  _BarsPainter(this.hours, this.theme);
  final List<dynamic> hours;
  final ThemeData theme;

  @override
  void paint(Canvas canvas, Size size) {
    final n = hours.isEmpty ? 24 : hours.length;
    const gap = 3.0;
    final bw = (size.width - gap * (n - 1)) / n;
    final base = size.height - 2, top = 6.0;
    final fg = theme.colorScheme.onSurface;
    final guide = Paint()..color = fg.withValues(alpha: .08);
    canvas.drawRect(Rect.fromLTWH(0, top, size.width, 1), guide);
    canvas.drawRect(Rect.fromLTWH(0, (top + base) / 2, size.width, 1), guide);
    final pts = <Offset>[];
    var hi = 300.0;
    for (final h in hours) {
      final ms = (h['ms'] as num?)?.toDouble();
      if (ms != null && ms * 1.2 > hi) hi = ms * 1.2;
    }
    for (var i = 0; i < hours.length; i++) {
      final h = hours[i];
      final x = i * (bw + gap);
      final up = (h['up'] as num?)?.toDouble();
      final p = Paint();
      if (up == null) {
        p.color = fg.withValues(alpha: .10);
        canvas.drawRRect(RRect.fromRectAndRadius(Rect.fromLTWH(x, base - 4, bw, 4), const Radius.circular(2)), p);
      } else {
        p.color = levelColor(up >= .99 ? 'ok' : up >= .9 ? 'warn' : 'bad').withValues(alpha: .88);
        final bh = (base - top) * (.12 + .88 * ((up - .8) / .2).clamp(0, 1));
        canvas.drawRRect(
            RRect.fromRectAndRadius(Rect.fromLTWH(x, base - bh, bw, bh), Radius.circular(bw / 2 > 4 ? 4 : bw / 2)), p);
      }
      final ms = (h['ms'] as num?)?.toDouble();
      if (ms != null) pts.add(Offset(x + bw / 2, base - (base - top) * (ms / hi).clamp(0, 1)));
    }
    if (pts.isNotEmpty) {
      final line = Paint()
        ..color = levelColors['busy']!
        ..strokeWidth = 2
        ..style = PaintingStyle.stroke;
      final path = Path()..moveTo(pts.first.dx, pts.first.dy);
      for (final p in pts.skip(1)) {
        path.lineTo(p.dx, p.dy);
      }
      canvas.drawPath(path, line);
      for (final p in pts) {
        canvas.drawCircle(p, 2.6, Paint()..color = levelColors['busy']!);
      }
    }
  }

  @override
  bool shouldRepaint(covariant _BarsPainter old) => old.hours != hours;
}

/// Tokens per day, one bar each. Tap a day for its number.
class DayBars extends StatefulWidget {
  const DayBars(this.days, this.values, {super.key});
  final List<String> days;
  final List<num> values;
  @override
  State<DayBars> createState() => _DayBarsState();
}

class _DayBarsState extends State<DayBars> {
  int? picked;

  static const _names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  String _name(int i) => _names[DateTime.parse(widget.days[i]).weekday - 1];

  @override
  Widget build(BuildContext context) {
    final c = Theme.of(context).colorScheme;
    final hi = widget.values.fold<num>(1, (a, b) => a > b ? a : b);
    final small = TextStyle(fontSize: 11, color: Theme.of(context).hintColor);
    return Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
      for (var i = 0; i < widget.values.length; i++)
        Expanded(
          child: Semantics(
            label: '${_name(i)}: ${tok(widget.values[i])} tokens',
            excludeSemantics: true,
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () => setState(() => picked = picked == i ? null : i),
              child: Column(children: [
                Text(picked == i ? tok(widget.values[i]) : '', style: small.copyWith(color: c.onSurface, fontWeight: FontWeight.w700), maxLines: 1),
                const SizedBox(height: 2),
                Container(
                  height: widget.values[i] == 0 ? 3 : 4 + 72 * widget.values[i] / hi,
                  width: 24,
                  decoration: BoxDecoration(
                    color: widget.values[i] == 0 ? c.onSurface.withValues(alpha: .10) : levelColors['busy'],
                    borderRadius: const BorderRadius.vertical(top: Radius.circular(4)),
                  ),
                ),
                const SizedBox(height: 6),
                Text(_name(i), style: small, maxLines: 1),
              ]),
            ),
          ),
        ),
    ]);
  }
}

// ---------- acting on the computer ----------
void say(BuildContext context, String text) => ScaffoldMessenger.of(context)
  ..hideCurrentSnackBar()
  ..showSnackBar(SnackBar(content: Text(text)));

Future<bool> confirm(BuildContext context, String title, {String? body, String yes = 'Yes', bool danger = false}) async {
  final c = Theme.of(context).colorScheme;
  return await showDialog<bool>(
        context: context,
        builder: (d) => AlertDialog(
          title: Text(title),
          content: body == null ? null : Text(body),
          actions: [
            TextButton(onPressed: () => Navigator.pop(d, false), child: const Text('Cancel')),
            FilledButton(
              style: danger ? FilledButton.styleFrom(backgroundColor: c.error, foregroundColor: c.onError) : null,
              onPressed: () => Navigator.pop(d, true),
              child: Text(yes),
            ),
          ],
        ),
      ) ??
      false;
}

/// Runs an action on the computer and says how it went. Null when it failed.
Future<Map?> run(BuildContext context, ComputerModel m, String name,
    {Map<String, dynamic> body = const {}, String? label, Map<String, Object?> show = const {}, bool quiet = false}) async {
  final bar = ScaffoldMessenger.of(context);
  void tell(String t) => bar
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(t)));
  try {
    final r = await m.act(name, body: body, label: label, show: show);
    if (!quiet) tell('✓ ${r['message'] ?? 'Done'}');
    return r;
  } on ApiError catch (e) {
    tell('✗ ${e.message}');
    return null;
  }
}

class Toggle extends StatelessWidget {
  const Toggle(this.icon, this.title, this.subtitle, this.value, this.onChanged, {super.key});
  final IconData icon;
  final String title;
  final String? subtitle;
  final bool value;
  final ValueChanged<bool>? onChanged;
  @override
  Widget build(BuildContext context) => SwitchListTile(
        secondary: Icon(icon),
        title: Text(title),
        subtitle: subtitle == null ? null : Text(subtitle!),
        value: value,
        onChanged: onChanged,
      );
}

/// A row that opens a short list of choices.
class Choice<T> extends StatelessWidget {
  const Choice(this.icon, this.title, this.value, this.options, this.onPicked, {super.key, this.help = const {}});
  final IconData icon;
  final String title;
  final T value;
  final Map<T, String> options;
  final Map<T, String> help;
  final ValueChanged<T>? onPicked;
  @override
  Widget build(BuildContext context) => ListTile(
        leading: Icon(icon),
        title: Text(title),
        subtitle: Text([options[value] ?? '$value', if (help[value] != null) help[value]!].join(' · ')),
        trailing: const Icon(Icons.expand_more_rounded),
        enabled: onPicked != null,
        onTap: () async {
          final v = await showModalBottomSheet<T>(
            context: context,
            showDragHandle: true,
            isScrollControlled: true,
            builder: (c) => SafeArea(
              child: ListView(shrinkWrap: true, children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
                  child: Text(title, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
                ),
                for (final o in options.entries)
                  ListTile(
                    title: Text(o.value),
                    subtitle: help[o.key] == null ? null : Text(help[o.key]!),
                    trailing: o.key == value ? const Icon(Icons.check_rounded) : null,
                    onTap: () => Navigator.pop(c, o.key),
                  ),
              ]),
            ),
          );
          if (v != null && v != value) onPicked!(v);
        },
      );
}

class CheckRow extends StatelessWidget {
  const CheckRow(this.check, {super.key, this.onFix});
  final Check check;
  final VoidCallback? onFix;
  @override
  Widget build(BuildContext context) => ListTile(
        leading: Icon(check.icon),
        title: Text(check.title),
        subtitle: Text(check.detail),
        trailing: Row(mainAxisSize: MainAxisSize.min, children: [
          if (check.fix != null) ...[
            FilledButton.tonal(onPressed: onFix, child: Text(check.fix!.label)),
            const SizedBox(width: 12),
          ],
          check.level == 'busy'
              ? const SizedBox(width: 12, height: 12, child: CircularProgressIndicator(strokeWidth: 2))
              : Dot(check.level),
        ]),
      );
}

/// Shown instead of a computer that never answered, and on the pairing screen: tests every address.
class ConnectionCheck extends StatefulWidget {
  const ConnectionCheck(this.api, {super.key});
  final Api api;
  @override
  State<ConnectionCheck> createState() => _ConnectionCheckState();
}

class _ConnectionCheckState extends State<ConnectionCheck> {
  List<Probe>? found;
  bool running = false;

  Future<void> _run() async {
    setState(() => running = true);
    final r = await Future.wait(widget.api.computer.hosts.map(widget.api.probe));
    if (mounted) {
      setState(() {
        found = r;
        running = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) => Section(
        help: 'connection',
        title: 'Connection to ${widget.api.computer.name}',
        subtitle: 'Same Wi-Fi at home, or Tailscale on both when you are out',
        trailing: FilledButton.tonal(onPressed: running ? null : _run, child: Text(running ? 'Checking…' : 'Check')),
        children: [
          for (final h in widget.api.computer.hosts)
            () {
              final p = found?.where((x) => x.host == h).firstOrNull;
              return StatusRow(Icons.lan_rounded, h, running || p == null ? 'Port ${widget.api.computer.port}' : p.ok ? 'Answers · ${p.ms} ms' : p.why!,
                  running ? 'busy' : p == null ? 'off' : p.ok ? 'ok' : 'bad');
            }(),
          if (found != null && !running && found!.every((p) => !p.ok))
            const ListTile(
              leading: Icon(Icons.lightbulb_outline_rounded),
              title: Text('What to look at'),
              subtitle: Text('1. The computer is on, and Claude Lock → Phone → Phone access is on.\n'
                  '2. The phone is on the same network, or Tailscale runs on both.\n'
                  '3. A VPN on this phone lets local addresses pass. Throne: Settings → TUN / VPN → Bypass private ranges on. '
                  'If Android blocks connections without VPN, turn it off instead: Throne then passes them on itself.'),
            ),
        ],
      );
}
