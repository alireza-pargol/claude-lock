// Paired computers: details in preferences, tokens in the Android Keystore / iOS Keychain.
import 'dart:convert';

import 'package:flutter/services.dart' show rootBundle;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';

class Store {
  static const _secure = FlutterSecureStorage(aOptions: AndroidOptions(encryptedSharedPreferences: true));
  static const _key = 'computers';

  static Future<List<Computer>> load() async {
    final p = await SharedPreferences.getInstance();
    final raw = p.getString(_key);
    if (raw == null) return [];
    final res = <Computer>[];
    for (final j in (jsonDecode(raw) as List).cast<Map<String, dynamic>>()) {
      final tok = await _secure.read(key: 'token-${j['deviceId']}');
      if (tok != null) res.add(Computer.fromJson(j, tok));
    }
    return res;
  }

  static Future<void> save(List<Computer> list) async {
    final p = await SharedPreferences.getInstance();
    for (final c in list) {
      await _secure.write(key: 'token-${c.deviceId}', value: c.token);
    }
    await p.setString(_key, jsonEncode(list.map((c) => c.toJson()).toList()));
  }

  static Future<void> remove(List<Computer> list, Computer c) async {
    list.removeWhere((x) => x.deviceId == c.deviceId);
    await _secure.delete(key: 'token-${c.deviceId}');
    await save(list);
  }

  /// The rules bundled with this build (the computer sends fresher ones when it is reachable).
  static Future<Map<String, dynamic>> bundledRules() async =>
      jsonDecode(await rootBundle.loadString('assets/rules.json')) as Map<String, dynamic>;
}
