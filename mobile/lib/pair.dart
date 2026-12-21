// Pairing: scan the QR code that "Pair a phone" shows on the computer (or paste its link).
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:mobile_scanner/mobile_scanner.dart';

import 'api.dart';

class PairScreen extends StatefulWidget {
  const PairScreen({super.key});
  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  final scanner = MobileScannerController(formats: const [BarcodeFormat.qrCode]);
  bool checking = false;
  String? error;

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
    setState(() {
      checking = true;
      error = null;
    });
    await scanner.stop();
    try {
      final st = await Api(c).get('/v1/status') as Map; // proves address, certificate and token in one go
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('✓ Paired with ${c.name}: ${(st['health'] as Map)['title']}')));
      Navigator.pop(context, c);
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() {
        checking = false;
        error = e.message;
      });
      await scanner.start();
    }
  }

  Future<void> _paste() async {
    final d = await Clipboard.getData('text/plain');
    if (d?.text != null) _try(d!.text!);
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Pair with a computer')),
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
