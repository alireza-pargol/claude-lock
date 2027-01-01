// Whoever holds this phone can make Claude run things on the computer: before that, the phone asks for its
// own lock (fingerprint, face or PIN).
import 'package:flutter/material.dart';
import 'package:local_auth/local_auth.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'widgets.dart';

class Guard {
  Guard({this.keep = const Duration(minutes: 10)});

  /// The one the app uses; tests put their own here.
  static Guard instance = Guard();

  final Duration keep; // not asked again for this long, while the app stays open
  DateTime? _passed;
  Future<String?>? _asking;
  static const _key = 'guard';

  Future<bool> enabled() async => (await SharedPreferences.getInstance()).getBool(_key) ?? true;

  /// Switching it off asks first, or the lock would be no lock.
  Future<bool> set(BuildContext context, bool on) async {
    if (!on && !await pass(context, fresh: true)) return false;
    await (await SharedPreferences.getInstance()).setBool(_key, on);
    return true;
  }

  /// The app went to the background: ask again when it comes back.
  void lock() => _passed = null;

  Future<bool> pass(BuildContext context, {bool fresh = false}) async {
    final bar = ScaffoldMessenger.of(context);
    if (!await enabled()) return true;
    final at = _passed;
    if (!fresh && at != null && DateTime.now().difference(at) < keep) return true;
    final why = await (_asking ??= ask().whenComplete(() => _asking = null)); // two taps, one dialog
    if (why == null) {
      _passed = DateTime.now();
      return true;
    }
    if (why.isNotEmpty) bar.showSnackBar(SnackBar(content: Text('✗ $why')));
    return false;
  }

  /// Null: it is you. Otherwise why not; empty when you cancelled.
  @protected
  Future<String?> ask() async {
    final auth = LocalAuthentication();
    try {
      if (!await auth.isDeviceSupported()) return null; // a phone without any lock has nothing to ask for
      return await auth.authenticate(localizedReason: 'Control Claude on your computer', persistAcrossBackgrounding: true) ? null : '';
    } on LocalAuthException catch (e) {
      return switch (e.code) {
        LocalAuthExceptionCode.noCredentialsSet => null,
        LocalAuthExceptionCode.userCanceled || LocalAuthExceptionCode.systemCanceled => '',
        LocalAuthExceptionCode.temporaryLockout || LocalAuthExceptionCode.biometricLockout => 'Too many tries. Unlock the phone once, then try again',
        _ => 'The phone could not check that it is you (${e.code.name})',
      };
    }
  }
}

class GuardSection extends StatefulWidget {
  const GuardSection({super.key});
  @override
  State<GuardSection> createState() => _GuardSectionState();
}

class _GuardSectionState extends State<GuardSection> {
  bool? on;

  @override
  void initState() {
    super.initState();
    Guard.instance.enabled().then((v) => mounted ? setState(() => on = v) : null);
  }

  @override
  Widget build(BuildContext context) => on == null
      ? const SizedBox()
      : Section(help: 'guard', title: 'Session control', children: [
          Toggle(Icons.fingerprint_rounded, 'Ask who you are', 'Fingerprint, face or PIN before you read or control a session', on!, (v) async {
            if (await Guard.instance.set(context, v) && mounted) setState(() => on = v);
          }),
        ]);
}
