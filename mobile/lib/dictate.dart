// Speak instead of typing: the phone's own speech recognition writes where the cursor is. Nothing is sent by itself.
import 'dart:io';
import 'dart:ui' show PlatformDispatcher;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'widgets.dart';

/// The recognizer of the phone (Dictation.kt). On an iPhone the keyboard has a microphone of its own.
class Dictation {
  static Dictation instance = Dictation(); // tests put their own here
  static const _native = MethodChannel('claudelock/dictation');
  static const _key = 'dictation';

  Future<bool>? _there;
  Future<bool> available() => _there ??= _ask();
  Future<bool> _ask() async {
    try {
      return Platform.isAndroid && await _native.invokeMethod<bool>('available') == true;
    } on MissingPluginException {
      return false;
    }
  }

  void Function(String text, bool done)? _onText;
  void Function(String why)? _onEnd;

  /// Null when it listens, otherwise why not. [onEnd] comes once: '' is an ordinary end, 'language' one it does not know.
  Future<String?> start(String language, {required void Function(String text, bool done) onText, required void Function(String why) onEnd}) {
    _onEnd?.call(''); // one at a time
    _onText = onText;
    _onEnd = onEnd;
    _native.setMethodCallHandler((c) async {
      if (c.method == 'text') _onText?.call('${(c.arguments as Map)['text']}', (c.arguments as Map)['done'] == true);
      if (c.method == 'end') {
        final end = _onEnd;
        _onText = _onEnd = null;
        end?.call('${c.arguments}');
      }
    });
    return _native.invokeMethod<String>('start', language);
  }

  Future<void> stop() => _native.invokeMethod('stop');
  Future<void> cancel() {
    _onText = _onEnd = null;
    return _native.invokeMethod('cancel');
  }

  Future<String?> language() async => (await SharedPreferences.getInstance()).getString(_key);
  Future<void> setLanguage(String l) async => (await SharedPreferences.getInstance()).setString(_key, l);
}

/// A recognizer does not tell reliably what it knows; one it does not know, it refuses, and that is said.
const _languages = {
  'ar-EG': 'العربية', 'de-DE': 'Deutsch', 'en-US': 'English (US)', 'en-GB': 'English (UK)', 'es-ES': 'Español', 'fa-IR': 'فارسی', 'fr-FR': 'Français', 'hi-IN': 'हिन्दी',
  'it-IT': 'Italiano', 'ja-JP': '日本語', 'ko-KR': '한국어', 'nl-NL': 'Nederlands', 'pl-PL': 'Polski', 'pt-BR': 'Português (BR)', 'pt-PT': 'Português (PT)', 'ru-RU': 'Русский',
  'sv-SE': 'Svenska', 'tr-TR': 'Türkçe', 'uk-UA': 'Українська', 'cmn-Hans-CN': '中文',
};
String languageName(String tag) => _languages[tag] ?? tag;

/// The microphone next to a text field. A tap starts and stops it; holding it changes the language.
class DictateButton extends StatefulWidget {
  const DictateButton(this.text, {super.key, this.enabled = true, this.onChanged});
  final TextEditingController text;
  final bool enabled;
  final VoidCallback? onChanged; // for fields that look at their text only when it is typed
  @override
  State<DictateButton> createState() => _DictateButtonState();
}

class _DictateButtonState extends State<DictateButton> with WidgetsBindingObserver {
  bool there = false, on = false, starting = false;
  String before = '', after = '', said = '', mine = '';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.text.addListener(_typed);
    Dictation.instance.available().then((v) => mounted && v ? setState(() => there = true) : null);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    widget.text.removeListener(_typed);
    if (on) Dictation.instance.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState s) {
    if (s == AppLifecycleState.paused) _cancel();
  }

  void _cancel() {
    if (!on) return;
    Dictation.instance.cancel();
    if (mounted) setState(() => on = false);
  }

  /// Sent, or emptied: what is still on its way belongs to the old text.
  void _typed() {
    if (on && widget.text.text.isEmpty && mine.isNotEmpty) WidgetsBinding.instance.addPostFrameCallback((_) => _cancel());
  }

  void _here() {
    final v = widget.text.value, s = v.selection;
    before = s.isValid ? s.textBefore(v.text) : v.text;
    after = s.isValid ? s.textAfter(v.text) : '';
    said = '';
    mine = v.text;
  }

  static String _join(String a, String b) => a.isEmpty || b.isEmpty || RegExp(r'\s$').hasMatch(a) || RegExp(r'^[\s.,;:!?،؛؟)]').hasMatch(b) ? a + b : '$a $b';

  void _heard(String t, bool done) {
    if (!mounted || !on) return;
    if (widget.text.text != mine) _here(); // changed by hand meanwhile: go on where the cursor is now
    final words = _join(said, t), front = _join(before, words);
    mine = _join(front, after);
    widget.text.value = TextEditingValue(text: mine, selection: TextSelection.collapsed(offset: front.length));
    if (done) said = words;
    widget.onChanged?.call();
  }

  void _ended(String why, String language) {
    if (!mounted || !on) return;
    setState(() => on = false);
    if (why.isEmpty) return;
    _say(why == 'language'
        ? 'This phone cannot write down ${languageName(language)}. Hold the button to choose another language, or use the microphone of your keyboard'
        : why);
  }

  void _say(String t) => ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(t)));

  Future<void> _tap() async {
    if (starting) return;
    if (on) return Dictation.instance.stop();
    starting = true;
    try {
      final l = await Dictation.instance.language() ?? await _choose();
      if (l == null || !mounted) return;
      _here();
      setState(() => on = true);
      final why = await Dictation.instance.start(l, onText: _heard, onEnd: (w) => _ended(w, l));
      if (why != null) _ended(why, l);
    } on PlatformException catch (e) {
      _ended(e.message ?? 'The speech recognition did not start', '');
    } finally {
      starting = false;
    }
  }

  Future<String?> _choose() async {
    final now = await Dictation.instance.language();
    if (!mounted) return null;
    final phone = [for (final l in PlatformDispatcher.instance.locales) if (l.countryCode != null) '${l.languageCode}-${l.countryCode}'];
    final first = {if (now != null) now, ...phone};
    final l = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      builder: (c) => SafeArea(
        child: ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(c).height * .7),
          child: ListView(shrinkWrap: true, children: [
            const ListTile(
                title: Text('What do you speak?', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700)),
                subtitle: Text('Your phone writes it down, with its own speech recognition. Hold the microphone to change this')),
            for (final t in {...first, ..._languages.keys})
              ListTile(title: Text(languageName(t)), trailing: t == now ? const Icon(Icons.check_rounded) : null, onTap: () => Navigator.pop(c, t)),
          ]),
        ),
      ),
    );
    if (l != null) await Dictation.instance.setLanguage(l);
    return l;
  }

  @override
  Widget build(BuildContext context) => !there
      ? const SizedBox()
      : GestureDetector(
          onLongPress: widget.enabled && !on ? _choose : null,
          child: IconButton(
            tooltip: null, // its own long press would take ours
            onPressed: widget.enabled || on ? _tap : null,
            icon: Icon(on ? Icons.stop_circle_rounded : Icons.mic_none_rounded, semanticLabel: on ? 'Stop dictating' : 'Dictate', color: on ? levelColor('bad') : null),
          ),
        );
}
