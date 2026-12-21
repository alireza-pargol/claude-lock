import 'package:claude_lock/api.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('reads a pairing link from the computer', () {
    final c = Computer.fromPairLink(
        'claudelock://pair?v=1&n=desk&h=192.168.1.5,100.64.0.2&p=8743&t=TOKEN&f=${'ab' * 32}&d=dev1')!;
    expect(c.name, 'desk');
    expect(c.hosts, ['192.168.1.5', '100.64.0.2']);
    expect(c.port, 8743);
    expect(c.token, 'TOKEN');
    expect(c.fingerprint.length, 64);
    expect(c.deviceId, 'dev1');
  });

  test('rejects other QR codes', () {
    expect(Computer.fromPairLink('https://example.com'), isNull);
    expect(Computer.fromPairLink('claudelock://pair?h=1.2.3.4'), isNull);
  });

  test('saved details never include the token', () {
    final c = Computer.fromPairLink('claudelock://pair?h=1.2.3.4&t=SECRET&f=ff&d=x')!;
    expect(c.toJson().toString().contains('SECRET'), isFalse);
  });
}
