"""#269 the Rückgrat logo as the app icon (assets/icon.png, flet build makes the launcher icons of it) and as the small
icon of the Android notifications (white on transparent, the status bar draws it by its alpha only)"""
import re
from pathlib import Path

from PIL import Image

CHAT = Path(__file__).resolve().parents[1]
EXTENSIONS = CHAT / "extensions"
NOTIFICATIONS = EXTENSIONS / "flet_notifications/src/flutter/flet_notifications"
SERVICE = EXTENSIONS / "flet_foreground_service/src/flutter/flet_foreground_service"
DENSITIES = {"mdpi": 24, "hdpi": 36, "xhdpi": 48, "xxhdpi": 72, "xxxhdpi": 96}


def test_the_app_icon_is_the_logo_of_the_desktop_builds():
    assert (CHAT / "assets/icon.png").read_bytes() == (CHAT / "assets/icon_linux.png").read_bytes()
    assert 'adaptive_icon_background = "#ffffff"' in (CHAT / "pyproject.toml").read_text(encoding="utf-8")


def test_the_status_bar_icons_are_white_on_transparent_in_every_density():
    for package in (NOTIFICATIONS, SERVICE):
        for density, size in DENSITIES.items():
            icon = Image.open(package / f"android/src/main/res/drawable-{density}/ic_stat_rueckgrat.png").convert("RGBA")
            assert icon.size == (size, size)
            pixels = [p for p in (icon.getpixel((x, y)) for x in range(size) for y in range(size)) if p[3]]
            assert pixels and all(p[:3] == (255, 255, 255) for p in pixels)
            assert icon.getpixel((0, 0))[3] == 0                    # the 2dp padding is transparent


def test_both_notifications_use_the_status_bar_icon():
    java = (NOTIFICATIONS / "android/src/main/java/com/rueckgrat/flet_notifications/FletNotificationsPlugin.java").read_text(encoding="utf-8")
    assert "setSmallIcon(R.drawable.ic_stat_rueckgrat)" in java
    manifest = (SERVICE / "android/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    dart = (SERVICE / "lib/src/foreground_service.dart").read_text(encoding="utf-8")
    name = re.search(r'android:name="([^"]+NOTIFICATION_ICON)"\s+android:resource="@drawable/ic_stat_rueckgrat"', manifest).group(1)
    assert f"metaDataName: '{name}'" in dart and "notificationIcon: _icon" in dart
