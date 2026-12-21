// Talking to Claude Lock on a computer: HTTPS straight to it, certificate pinned from the QR code.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';

class Computer {
  Computer({
    required this.deviceId,
    required this.name,
    required this.hosts,
    required this.port,
    required this.token,
    required this.fingerprint,
    this.lastHost,
  });

  final String deviceId; // our id on that computer
  String name; // the computer's hostname
  List<String> hosts;
  int port;
  String token; // kept in secure storage, never in plain preferences
  String fingerprint; // sha256 of the computer's certificate
  String? lastHost; // the address that answered last time

  Map<String, dynamic> toJson() => {
        'deviceId': deviceId,
        'name': name,
        'hosts': hosts,
        'port': port,
        'fingerprint': fingerprint,
        'lastHost': lastHost,
      };

  static Computer fromJson(Map<String, dynamic> j, String token) => Computer(
        deviceId: j['deviceId'],
        name: j['name'],
        hosts: List<String>.from(j['hosts']),
        port: j['port'],
        token: token,
        fingerprint: j['fingerprint'],
        lastHost: j['lastHost'],
      );

  /// claudelock://pair?v=1&n=host&h=ip1,ip2&p=8743&t=TOKEN&f=FINGERPRINT&d=DEVICE
  static Computer? fromPairLink(String text) {
    final uri = Uri.tryParse(text.trim());
    if (uri == null || uri.scheme != 'claudelock' || uri.host != 'pair') return null;
    final q = uri.queryParameters;
    final hosts = (q['h'] ?? '').split(',').where((h) => h.isNotEmpty).toList();
    if (hosts.isEmpty || q['t'] == null || q['f'] == null || q['d'] == null) return null;
    return Computer(
      deviceId: q['d']!,
      name: q['n'] ?? 'Computer',
      hosts: hosts,
      port: int.tryParse(q['p'] ?? '') ?? 8743,
      token: q['t']!,
      fingerprint: q['f']!.toLowerCase(),
    );
  }
}

class ApiError implements Exception {
  ApiError(this.message, {this.code});
  final String message;
  final int? code;
  bool get unpaired => code == 401;
  @override
  String toString() => message;
}

class Api {
  Api(this.computer);
  final Computer computer;

  HttpClient _client(Duration connect) {
    final c = HttpClient(context: SecurityContext(withTrustedRoots: false))
      ..connectionTimeout = connect
      ..idleTimeout = const Duration(seconds: 5);
    // The computer's certificate is self-signed; trust exactly the one from the QR code and nothing else.
    c.badCertificateCallback =
        (cert, host, port) => sha256.convert(cert.der).toString() == computer.fingerprint;
    return c;
  }

  List<String> get _order {
    final l = [...computer.hosts];
    final last = computer.lastHost;
    if (last != null && l.remove(last)) l.insert(0, last);
    return l;
  }

  Future<dynamic> get(String path) => _request('GET', path);

  Future<String> action(String name, [Map<String, dynamic> body = const {}]) async {
    final r = await _request('POST', '/v1/actions/$name', body: body, timeout: const Duration(seconds: 120));
    return (r as Map)['message']?.toString() ?? 'Done';
  }

  Future<dynamic> _request(String method, String path,
      {Map<String, dynamic>? body, Duration timeout = const Duration(seconds: 25)}) async {
    Object? lastErr;
    for (final host in _order) {
      final client = _client(const Duration(seconds: 4));
      try {
        final req = await client.openUrl(method, Uri.https('$host:${computer.port}', path));
        req.headers.set('Authorization', 'Bearer ${computer.token}');
        if (body != null) {
          req.headers.contentType = ContentType.json;
          req.write(jsonEncode(body));
        }
        final res = await req.close().timeout(timeout);
        final text = await res.transform(utf8.decoder).join().timeout(timeout);
        computer.lastHost = host;
        final data = text.isEmpty ? null : jsonDecode(text);
        if (res.statusCode == 401) {
          throw ApiError('This phone is no longer paired with ${computer.name}. Pair it again.', code: 401);
        }
        if (res.statusCode >= 400) {
          final msg = data is Map ? (data['message'] ?? data['error']) : null;
          throw ApiError(msg?.toString() ?? 'Error ${res.statusCode}', code: res.statusCode);
        }
        return data;
      } on ApiError {
        rethrow;
      } on HandshakeException {
        throw ApiError('The computer at $host has a different certificate than when you paired. '
            'If you reinstalled Claude Lock there, pair again.');
      } catch (e) {
        lastErr = e; // unreachable at this address: try the next one
      } finally {
        client.close(force: true);
      }
    }
    throw ApiError('Cannot reach ${computer.name} (${computer.hosts.join(', ')}). '
        'Same Wi-Fi? Outside home you need Tailscale on both. ${lastErr is TimeoutException ? '(timed out)' : ''}'
            .trim());
  }
}

/// What Claude apps on THIS phone look like from outside (Cloudflare trace via claude.ai itself).
class PhoneExit {
  PhoneExit(this.ip, this.country, this.colo);
  final String ip, country, colo;

  static Future<PhoneExit> check() async {
    final c = HttpClient()..connectionTimeout = const Duration(seconds: 8);
    try {
      final req = await c.getUrl(Uri.parse('https://claude.ai/cdn-cgi/trace'));
      final res = await req.close().timeout(const Duration(seconds: 12));
      final text = await res.transform(utf8.decoder).join();
      final kv = <String, String>{};
      for (final line in const LineSplitter().convert(text)) {
        final i = line.indexOf('=');
        if (i > 0) kv[line.substring(0, i)] = line.substring(i + 1);
      }
      if (kv['ip'] == null) throw ApiError('No answer from claude.ai');
      return PhoneExit(kv['ip']!, kv['loc'] ?? '?', kv['colo'] ?? '');
    } on ApiError {
      rethrow;
    } catch (e) {
      throw ApiError('claude.ai cannot be reached from this phone right now ($e)');
    } finally {
      c.close(force: true);
    }
  }
}
