// Pictures and files that go to the computer with a message.
import 'dart:io';
import 'dart:math';

import 'package:file_selector/file_selector.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:image_picker/image_picker.dart';

import 'api.dart';

/// The number of one message or file: trying again under the same one never does it twice.
String number() => List.generate(16, (_) => 'abcdefghijkmnpqrstuvwxyz23456789'[Random.secure().nextInt(32)]).join();

class Attachment {
  Attachment(this.name, this.path, this.size);

  /// One that is at the computer already: its message was taken back.
  Attachment.there(this.key, this.name)
      : path = '',
        size = 0,
        arrived = true;

  final String name, path; // a copy the system made for this app
  final int size;
  String key = number();
  bool arrived = false;
}

/// The phone's own pickers. They hand over what you choose and nothing else, so no permission to all your files is needed.
class Picker {
  const Picker();

  /// The one the app uses; tests put their own here.
  static Picker instance = const Picker();

  Future<List<Attachment>> photos() async => _all(await ImagePicker().pickMultiImage(imageQuality: 90));

  Future<List<Attachment>> camera() async {
    final x = await ImagePicker().pickImage(source: ImageSource.camera, imageQuality: 90);
    return _all([if (x != null) x]);
  }

  Future<List<Attachment>> files() async => _all(await openFiles());

  Future<List<Attachment>> _all(List<XFile> l) async => [for (final x in l) Attachment(x.name, x.path, await x.length())];
}

class Attachments extends ChangeNotifier {
  static const most = 10, mostBytes = 30 * 1024 * 1024; // as the computer has it (remote.py)
  final List<Attachment> list = [];
  bool _gone = false;

  /// What could not be taken, in words, or null.
  String? add(List<Attachment> l) {
    if (_gone) return null;
    String? why;
    for (final a in l) {
      if (a.size > mostBytes) {
        why = '${a.name} is too large (30 MB at most)';
      } else if (!a.arrived && a.size == 0) {
        why = '${a.name} is empty';
      } else if (list.length >= most) {
        why = '$most files at most with one message';
      } else {
        list.add(a);
      }
    }
    notifyListeners();
    return why;
  }

  void remove(Attachment a) {
    list.remove(a);
    notifyListeners();
  }

  void clear() {
    list.clear();
    if (!_gone) notifyListeners();
  }

  /// Sends what is not there yet; the keys that name them to the computer.
  Future<List<String>> send(Api api) async {
    final all = [...list];
    for (final a in all.where((a) => !a.arrived)) {
      await api.upload(File(a.path), a.name, a.key);
      a.arrived = true;
    }
    return [for (final a in all) a.key];
  }

  @override
  void dispose() {
    _gone = true;
    super.dispose();
  }
}

/// The paper clip: photos, camera or files.
class AttachButton extends StatelessWidget {
  const AttachButton(this.to, {super.key, this.enabled = true, required this.say});
  final Attachments to;
  final bool enabled;
  final void Function(String) say;

  Future<void> _pick(BuildContext context) async {
    const p = [
      (Icons.photo_library_outlined, 'Photos'),
      (Icons.photo_camera_outlined, 'Camera'),
      (Icons.insert_drive_file_outlined, 'Files'),
    ];
    final what = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (context) => SafeArea(
        child: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            for (final (icon, name) in p) ListTile(leading: Icon(icon), title: Text(name), onTap: () => Navigator.pop(context, name)),
          ]),
        ),
      ),
    );
    if (what == null) return;
    try {
      final got = await switch (what) { 'Photos' => Picker.instance.photos(), 'Camera' => Picker.instance.camera(), _ => Picker.instance.files() };
      final why = to.add(got);
      if (why != null) say('✗ $why');
    } on PlatformException catch (e) {
      say(e.code == 'camera_access_denied' ? '✗ The camera is not allowed for this app' : '✗ That could not be opened (${e.code})');
    } on FileSystemException {
      say('✗ That file could not be read');
    }
  }

  @override
  Widget build(BuildContext context) =>
      IconButton(tooltip: 'Attach', icon: const Icon(Icons.attach_file_rounded), onPressed: enabled ? () => _pick(context) : null);
}

/// What is attached, to look over and take off again.
class AttachedFiles extends StatelessWidget {
  const AttachedFiles(this.of, {super.key, this.enabled = true});
  final Attachments of;
  final bool enabled;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
        listenable: of,
        builder: (context, _) => of.list.isEmpty
            ? const SizedBox()
            : Padding(
                padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
                child: Align(
                  alignment: AlignmentDirectional.centerStart,
                  child: Wrap(spacing: 6, runSpacing: 4, children: [
                    for (final a in of.list)
                      InputChip(
                        avatar: const Icon(Icons.attach_file_rounded, size: 16),
                        label: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 160), child: Text(a.name, maxLines: 1, overflow: TextOverflow.ellipsis)),
                        deleteButtonTooltipMessage: 'Remove',
                        onDeleted: enabled ? () => of.remove(a) : null,
                      ),
                  ]),
                ),
              ),
      );
}
