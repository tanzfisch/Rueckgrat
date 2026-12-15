import 'package:flet/flet.dart';

import 'apk_installer.dart';

class Extension extends FletExtension {
  @override
  FletService? createService(Control control) {
    switch (control.type) {
      case "ApkInstaller":
        return ApkInstallerControl(control: control);
      default:
        return null;
    }
  }
}
