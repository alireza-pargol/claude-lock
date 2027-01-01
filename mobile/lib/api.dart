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
    this.node = '',
  });

  final String deviceId; // our id on that computer
  String name; // the computer's hostname
  List<String> hosts;
  int port;
  String token; // kept in secure storage, never in plain preferences
  String fingerprint; // sha256 of the computer's certificate
  String? lastHost; // the address that answered last time
  String node; // what Tailscale calls it, when it lets this phone out through it; known also while it cannot be asked

  Map<String, dynamic> toJson() => {
        'deviceId': deviceId,
        'name': name,
        'hosts': hosts,
        'port': port,
        'fingerprint': fingerprint,
        'lastHost': lastHost,
        'node': node,
      };

  static Computer fromJson(Map<String, dynamic> j, String token) => Computer(
        deviceId: j['deviceId'],
        name: j['name'],
        hosts: List<String>.from(j['hosts']),
        port: j['port'],
        token: token,
        fingerprint: j['fingerprint'],
        lastHost: j['lastHost'],
        node: j['node'] ?? '',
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
  HttpClient? _http; // one client, kept alive between polls (no new TLS handshake every few seconds)

  HttpClient get _client => _http ??= _newClient();

  bool _stranger = false; // somebody else's certificate was shown, not only a connection that broke off

  HttpClient _newClient() => HttpClient(context: SecurityContext(withTrustedRoots: false))
    ..connectionTimeout = const Duration(seconds: 6)
    ..idleTimeout = const Duration(seconds: 30)
    // The computer's certificate is self-signed; trust exactly the one from the QR code and nothing else.
    ..badCertificateCallback = (cert, host, port) {
      final ours = sha256.convert(cert.der).toString() == computer.fingerprint;
      if (!ours) _stranger = true;
      return ours;
    };

  void close() {
    _http?.close(force: true);
    _http = null;
  }

  List<String> get _order {
    final l = [...computer.hosts];
    final last = computer.lastHost;
    if (last != null && l.remove(last)) l.insert(0, last);
    return l;
  }

  Future<dynamic> get(String path, {Duration timeout = const Duration(seconds: 20)}) => _request('GET', path, timeout: timeout);

  /// Connections of its own to the same computer: a request that waits there must not be cut when another one fails.
  Api fork() => Api(computer);

  /// {"message": …} and, for a few actions, more.
  Future<Map> action(String name, [Map<String, dynamic> body = const {}]) async =>
      (await _request('POST', '/v1/actions/$name', body: body, timeout: const Duration(seconds: 120))) as Map;

  /// A file for a message, as it is. [key] names it in the message; the same one again never stores it twice.
  Future<Map> upload(File file, String name, String key) async {
    final int size;
    try {
      size = await file.length();
    } on FileSystemException {
      throw ApiError('$name is not on this phone any more. Attach it again');
    }
    return await _request('POST', '/v1/session/file?${Uri(queryParameters: {'name': name, 'key': key}).query}',
        file: file, size: size, timeout: const Duration(minutes: 10)) as Map;
  }

  /// Tries one address: how long it took, or why it did not answer.
  Future<Probe> probe(String host) async {
    final c = _newClient();
    final t0 = DateTime.now();
    _stranger = false;
    try {
      final req = await c.getUrl(uri(host, '/v1/ping')).timeout(const Duration(seconds: 6));
      final res = await req.close().timeout(const Duration(seconds: 6));
      await res.drain<void>();
      return Probe(host, ms: DateTime.now().difference(t0).inMilliseconds);
    } on HandshakeException {
      return Probe(host, why: _stranger ? 'Another certificate than when you paired' : 'No answer');
    } catch (e) {
      final s = '$e'.toLowerCase();
      return Probe(host,
          why: s.contains('refused')
              ? 'Refused: is Phone access on there?'
              : s.contains('unreachable') || s.contains('no route')
                  ? 'No route from this network'
                  : 'No answer');
    } finally {
      c.close(force: true);
    }
  }

  /// The computer's current addresses (sent with every status): keep the list fresh when its IP changes.
  bool learnAddresses(List<dynamic>? addrs) {
    if (addrs == null || addrs.isEmpty) return false;
    final fresh = addrs.map((e) => e.toString()).toList();
    final merged = [...fresh, ...computer.hosts.where((h) => !fresh.contains(h))].take(8).toList();
    if (merged.join(',') == computer.hosts.join(',')) return false;
    computer.hosts = merged;
    return true;
  }

  /// [path] with its "?a=b": Uri.https would turn the question mark into a part of the path.
  Uri uri(String host, String path) {
    final p = Uri.parse(path);
    return Uri(scheme: 'https', host: host, port: computer.port, path: p.path, query: p.hasQuery ? p.query : null);
  }

  Future<dynamic> _request(String method, String path,
      {Map<String, dynamic>? body, File? file, int size = 0, Duration timeout = const Duration(seconds: 20)}) async {
    Object? lastErr;
    String? stranger;
    for (final host in _order) {
      _stranger = false;
      try {
        final req = await _client.openUrl(method, uri(host, path));
        req.headers.set('Authorization', 'Bearer ${computer.token}');
        if (body != null) {
          final bytes = utf8.encode(jsonEncode(body));
          req.headers.contentType = ContentType.json;
          req.contentLength = bytes.length; // not chunked: the body must arrive whole
          req.add(bytes);
        }
        if (file != null) {
          req.headers.contentType = ContentType.binary;
          req.contentLength = size;
          await req.addStream(file.openRead()).timeout(timeout);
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
        // the token was not sent. Another VPN or network may have something else at this address: try the next one
        close();
        if (_stranger) stranger ??= host;
        lastErr = 'timed out';
      } on TimeoutException {
        close();
        // it has arrived and may still run there: sending it to the next address would do it twice
        if (method == 'POST' && file == null) throw ApiError('${computer.name} is still working on it. The result shows here when it is done.');
        lastErr = 'timeout';
      } catch (e) {
        lastErr = e; // unreachable at this address: try the next one
        close(); // a broken kept-alive connection must not poison the next try
      }
    }
    if (stranger != null) {
      throw ApiError('The computer at $stranger has a different certificate than when you paired. '
          'If you reinstalled Claude Lock there, pair again.');
    }
    throw ApiError(_explain(lastErr));
  }

  String _explain(Object? e) {
    final s = '$e'.toLowerCase();
    final where = '${computer.name} (${computer.hosts.join(', ')})';
    if (s.contains('no route') || s.contains('unreachable')) {
      return 'No route to $where. If a VPN (Throne) is on, let it bypass local addresses: '
          'Settings → TUN / VPN → Bypass private ranges (off if Android blocks connections without VPN).';
    }
    if (s.contains('refused')) {
      return '$where refused the connection: is Phone access on in Claude Lock on the computer?';
    }
    if (s.contains('timeout') || s.contains('timed out')) {
      return '$where did not answer in time. Same network? Outside home use Tailscale on both.';
    }
    return 'Cannot reach $where. Same network? Outside home use Tailscale on both.';
  }
}

class Probe {
  Probe(this.host, {this.ms, this.why});
  final String host;
  final int? ms;
  final String? why;
  bool get ok => ms != null;
}
