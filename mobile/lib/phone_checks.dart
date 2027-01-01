// What can be tested from this phone itself: the route of each Claude domain, the VPN, the kill-switch.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';

class Exit {
  const Exit({this.ip, this.country, this.colo, this.error});
  final String? ip, country, colo, error;
  bool get reached => error == null;
}

class VpnApp {
  const VpnApp(this.name, this.package);
  final String name, package;
}

/// How the phone goes out: a VPN is on, it is Tailscale, it takes everything, and the computer it was last sent through.
typedef Way = ({bool vpn, bool tailscale, bool all, String via});

enum Leak { safe, leaks, vpnOn, noNetwork }

class PhoneChecks {
  const PhoneChecks();
  static const _system = MethodChannel('claudelock/system');

  /// Cloudflare's trace answers on the domain itself, so it shows the route that very domain takes.
  Future<Exit> exit(String domain) async {
    final c = HttpClient()..connectionTimeout = const Duration(seconds: 8);
    try {
      final req = await c.getUrl(Uri.https(domain, '/cdn-cgi/trace')).timeout(const Duration(seconds: 10));
      req.followRedirects = false; // a redirect would test some other domain
      final res = await req.close().timeout(const Duration(seconds: 10));
      final kv = <String, String>{};
      final text = await res.transform(const Utf8Decoder(allowMalformed: true)).join().timeout(const Duration(seconds: 10));
      if (res.statusCode == 200) {
        for (final line in const LineSplitter().convert(text)) {
          final i = line.indexOf('=');
          if (i > 0) kv[line.substring(0, i)] = line.substring(i + 1);
        }
      }
      return Exit(ip: kv['ip'], country: kv['loc'], colo: kv['colo']);
    } on TimeoutException {
      return const Exit(error: 'No answer in time');
    } on SocketException catch (e) {
      return Exit(error: e.osError?.message ?? 'No connection');
    } catch (_) {
      return const Exit(error: 'The connection was cut');
    } finally {
      c.close(force: true);
    }
  }

  Future<bool> vpnOn() async {
    try {
      return await _system.invokeMethod<bool>('vpnActive') ?? false;
    } on MissingPluginException {
      // iOS: a tunnel with a real address
      final l = await NetworkInterface.list();
      return l.any((i) => RegExp(r'^(utun|ipsec|ppp|tun|tap|wg)').hasMatch(i.name));
    }
  }

  Future<bool> _online() async {
    try {
      return await _system.invokeMethod<bool>('hasNetwork') ?? false;
    } on MissingPluginException {
      return (await NetworkInterface.list()).isNotEmpty;
    }
  }

  /// With the VPN off, nothing may get out. Three unrelated sites, so that one site being
  /// blocked in this country is not mistaken for a working kill-switch.
  Future<Leak> leak() async {
    if (await vpnOn()) return Leak.vpnOn;
    if (!await _online()) return Leak.noNetwork;
    final r = await Future.wait([exit('claude.ai'), exit('www.cloudflare.com'), exit('www.gstatic.com')]);
    return r.any((e) => e.reached) ? Leak.leaks : Leak.safe;
  }

  /// Only Android lets one app open another.
  bool get canOpenVpn => Platform.isAndroid;

  /// The installed apps that provide a VPN.
  Future<List<VpnApp>> vpnApps() async => [
        for (final a in await _system.invokeListMethod<Map>('vpnApps') ?? const <Map>[])
          VpnApp(a['name'].toString(), a['package'].toString()),
      ];

  /// Whether that VPN app is on this phone. Null: this phone does not tell (iOS).
  Future<bool?> hasApp(String package) async {
    try {
      return await _system.invokeMethod<bool>('hasApp', package);
    } on MissingPluginException {
      return null;
    }
  }

  /// Whether the VPN takes everything, or only its own network (Tailscale without an exit node). Null: no VPN, or iOS.
  Future<bool?> carriesAll() async {
    try {
      return await _system.invokeMethod<bool>('vpnCarriesAll');
    } on MissingPluginException {
      return null;
    }
  }

  /// Null: this phone does not tell (iOS).
  Future<Way?> way() async {
    try {
      final m = await _system.invokeMapMethod<String, Object>('way');
      return m == null ? null : (vpn: m['vpn'] == true, tailscale: m['tailscale'] == true, all: m['all'] == true, via: '${m['via'] ?? ''}');
    } on MissingPluginException {
      return null;
    }
  }

  /// The phone's own VPN app takes over from Tailscale: "on", "opened" (the rest is done there) or "" (it did not).
  Future<String> ownVpn(String package) async => await _system.invokeMethod<String>('ownVpn', package) ?? '';

  /// Switches Tailscale on if it is off, and changes its exit node; an empty [node] is the phone's own internet. False: Tailscale did not do it.
  Future<bool> exitNode(String node) async {
    try {
      return await _system.invokeMethod<bool>('exitNode', node) ?? false;
    } on MissingPluginException {
      return false;
    }
  }

  Future<void> openApp(String package) => _system.invokeMethod('openApp', package);

  Future<void> openVpnSettings() => _system.invokeMethod('openVpnSettings');
}
