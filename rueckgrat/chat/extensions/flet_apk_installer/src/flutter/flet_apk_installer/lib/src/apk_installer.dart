import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

class ApkInstallerControl extends FletService {
  ApkInstallerControl({required super.control});

  // FletApkInstallerPlugin.java
  static const _channel = MethodChannel('rueckgrat/apk_installer');

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invokeMethod);
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return false;
    switch (name) {
      case "can_install":
        return await _channel.invokeMethod<bool>("canInstall") ?? false;
      case "open_install_settings":
        return await _channel.invokeMethod<bool>("openInstallSettings") ?? false;
      case "install":
        return await _channel.invokeMethod<bool>("install", {"path": args["path"]}) ?? false;
      default:
        throw Exception("Unknown ApkInstaller method: $name");
    }
  }

  @override
  void dispose() {
    control.removeInvokeMethodListener(_invokeMethod);
    super.dispose();
  }
}
