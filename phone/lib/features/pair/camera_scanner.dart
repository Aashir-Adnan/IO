import 'dart:async';
import 'package:camera/camera.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../../core/pairing.dart';

/// A live camera preview that reports every QR code it reads. Decoding is
/// zxing2 (pure Dart) on a background isolate, one frame at a time — nothing
/// leaves the phone (no ML Kit / Play services). [onError] gets a sentence a
/// person can act on (no camera, permission denied).
class CameraQrScanner extends StatefulWidget {
  final void Function(String code) onCode;
  final void Function(String message) onError;
  const CameraQrScanner({super.key, required this.onCode, required this.onError});

  @override
  State<CameraQrScanner> createState() => _CameraQrScannerState();
}

class _Frame {
  final Uint8List y;
  final int width, height, stride;
  const _Frame(this.y, this.width, this.height, this.stride);
}

String? _decode(_Frame f) => decodeQrLuminance(f.y, f.width, f.height, rowStride: f.stride);

class _CameraQrScannerState extends State<CameraQrScanner> with WidgetsBindingObserver {
  CameraController? _cam;
  bool _busy = false;
  bool _done = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _start();
  }

  Future<void> _start() async {
    try {
      final cams = await availableCameras();
      if (cams.isEmpty) {
        widget.onError('This phone has no camera IO can use. Enter the address and token instead.');
        return;
      }
      final back = cams.firstWhere((c) => c.lensDirection == CameraLensDirection.back,
          orElse: () => cams.first);
      final cam = CameraController(back, ResolutionPreset.medium,
          enableAudio: false, imageFormatGroup: ImageFormatGroup.yuv420);
      await cam.initialize();
      if (!mounted) {
        await cam.dispose();
        return;
      }
      setState(() => _cam = cam);
      await cam.startImageStream(_onFrame);
    } on CameraException catch (e) {
      final denied = e.code.contains('AccessDenied') || e.code.contains('Restricted');
      widget.onError(denied
          ? 'IO needs the camera to scan the code. Allow it in Android settings, or enter the address and token instead.'
          : "Couldn't open the camera (${e.code}). Enter the address and token instead.");
    }
  }

  void _onFrame(CameraImage img) {
    if (_busy || _done || img.planes.isEmpty) return;
    _busy = true;
    final p = img.planes.first; // Y (luminance) plane
    final frame = _Frame(Uint8List.fromList(p.bytes), img.width, img.height, p.bytesPerRow);
    compute(_decode, frame).then((code) {
      _busy = false;
      if (code != null && !_done && mounted) widget.onCode(code);
    }, onError: (Object _) {
      _busy = false;
    });
  }

  Future<void> _stop() async {
    final cam = _cam;
    _cam = null;
    if (cam == null) return;
    try {
      if (cam.value.isStreamingImages) await cam.stopImageStream();
    } catch (_) {}
    await cam.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.inactive || state == AppLifecycleState.paused) {
      _stop();
      if (mounted) setState(() {});
    } else if (state == AppLifecycleState.resumed && _cam == null && !_done) {
      _start();
    }
  }

  @override
  void dispose() {
    _done = true;
    WidgetsBinding.instance.removeObserver(this);
    _stop();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final cam = _cam;
    if (cam == null || !cam.value.isInitialized) {
      return const Center(child: CircularProgressIndicator());
    }
    return ClipRect(
      child: FittedBox(
        fit: BoxFit.cover,
        child: SizedBox(
          width: cam.value.previewSize?.height ?? 1,
          height: cam.value.previewSize?.width ?? 1,
          child: CameraPreview(cam),
        ),
      ),
    );
  }
}
