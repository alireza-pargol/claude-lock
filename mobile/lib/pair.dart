// Pairing: scan the QR code that "Pair a phone" shows on the computer (or paste its link).
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import 'api.dart';
import 'help.dart';
import 'widgets.dart';

class PairScreen extends StatefulWidget {
  const PairScreen({super.key});
  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  final scanner = MobileScannerController(formats: const [BarcodeFormat.qrCode]);
  bool checking = false;
  String? error;
  Computer? tried; // a good code whose computer did not answer: test its addresses here

  @override
  void dispose() {
    scanner.dispose();
    super.dispose();
  }

  Future<void> _try(String text) async {
    if (checking) return;
    final c = Computer.fromPairLink(text);
    if (c == null) {
      setState(() => error = 'That is not a Claude Lock pairing code.');
      return;
    }
    await _connect(c);
  }

  Future<void> _connect(Computer c) async {
    if (checking) return;
    setState(() {
      checking = true;
      error = null;
      tried = null;
    });
    await scanner.stop();
    final api = Api(c);
    try {
      final st = await api.get('/v1/status') as Map; // proves address, certificate and token in one go
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('✓ Paired with ${c.name}: ${(st['health'] as Map)['title']}')));
      Navigator.pop(context, c);
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() {
        checking = false;
        error = e.message;
        if (!e.unpaired) tried = c;
      });
      await scanner.start();
    } finally {
      api.close();
    }
  }

  Future<void> _paste() async {
    final d = await Clipboard.getData('text/plain');
    if ((d?.text ?? '').trim().isEmpty) {
      if (mounted) say(context, 'The clipboard is empty: copy the link first');
      return;
    }
    _try(d!.text!);
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Pair with a computer'), actions: const [HelpButton('computers')]),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Text('On the computer: Claude Lock → Phone → Pair a phone (or run claude-lock phone pair), '
            'then point the camera at the QR code.',
            style: t.textTheme.bodyMedium),
        const SizedBox(height: 16),
        ClipRRect(
          borderRadius: BorderRadius.circular(20),
          child: AspectRatio(
            aspectRatio: 1,
            child: Stack(fit: StackFit.expand, children: [
              MobileScanner(
                controller: scanner,
                onDetect: (cap) {
                  final v = cap.barcodes.firstOrNull?.rawValue;
                  if (v != null) _try(v);
                },
              ),
              if (checking)
                Container(
                  color: Colors.black54,
                  child: const Center(
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      CircularProgressIndicator(),
                      SizedBox(height: 12),
                      Text('Connecting…', style: TextStyle(color: Colors.white)),
                    ]),
                  ),
                ),
            ]),
          ),
        ),
        if (error != null)
          Card(
            color: t.colorScheme.errorContainer,
            margin: const EdgeInsets.only(top: 16),
            child: ListTile(leading: const Icon(Icons.error_outline_rounded), title: Text(error!)),
          ),
        if (tried != null) ConnectionCheck(Api(tried!), key: ValueKey(tried!.deviceId)),
        if (tried != null)
          TextButton.icon(
            onPressed: checking ? null : () => _connect(tried!),
            icon: const Icon(Icons.refresh_rounded),
            label: const Text('Try pairing again'),
          ),
        const SizedBox(height: 16),
        OutlinedButton.icon(
          onPressed: checking ? null : _paste,
          icon: const Icon(Icons.content_paste_rounded),
          label: const Text('Paste a pairing link instead'),
        ),
        const SizedBox(height: 16),
        Text('The phone and the computer need to reach each other: the same Wi-Fi at home, '
            'or Tailscale on both when you are out.',
            style: t.textTheme.bodySmall!.copyWith(color: t.hintColor)),
      ]),
    );
  }
}
