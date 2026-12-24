import configparser
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from rueckgrat_client.common import get_logger, Utils, DEFAULT_IMAGE_RESOLUTION, DEFAULT_IMAGE_QUALITY
from rueckgrat_client.common.languages import LANGUAGES
logger = get_logger()

class Screen:
    """one display, in the same virtual-pixel space as the window's left and top"""

    def __init__(self, left, top, width, height):
        self._left = left
        self._top = top
        self._width = width
        self._height = height

    def left(self):
        return self._left

    def top(self):
        return self._top

    def width(self):
        return self._width

    def height(self):
        return self._height

    def shows(self, placement: "WindowPlacement") -> bool:
        """True when at least MIN_VISIBLE pixels of the window stay on this display, in both directions"""
        overlap_width = min(self._left + self._width, placement.left() + placement.width()) - max(self._left, placement.left())
        overlap_height = min(self._top + self._height, placement.top() + placement.height()) - max(self._top, placement.top())
        if overlap_width <= 0 or overlap_height <= 0:
            return False
        minimum = WindowPlacement.MIN_VISIBLE
        return (overlap_width >= min(minimum, placement.width())
                and overlap_height >= min(minimum, placement.height()))

class WindowPlacement:
    """the desktop window's last position and size, stored in rueckgrat.conf"""

    DEFAULT_WIDTH = 1200  # wider than tall; from 1200 the menu shows on the left
    DEFAULT_HEIGHT = 800
    MIN_VISIBLE = 80  # at least this many pixels wide and tall must stay on a screen

    def __init__(self, left, top, width, height, maximized=False):
        self._left = left
        self._top = top
        self._width = width
        self._height = height
        self._maximized = bool(maximized)

    def left(self):
        return self._left

    def top(self):
        return self._top

    def width(self):
        return self._width

    def height(self):
        return self._height

    def maximized(self):
        return self._maximized

    def is_on_screen(self, screens: list[Screen]) -> bool:
        """True when enough of the window is on a current display. no screens: the position is kept (unknown)"""
        if self._width <= 0 or self._height <= 0:
            return False
        if not screens:
            return True
        return any(screen.shows(self) for screen in screens)

    def apply(self, window):
        window.width = self._width
        window.height = self._height
        window.left = self._left
        window.top = self._top
        window.maximized = self._maximized

    def write_to(self, section):
        section["left"] = self._format(self._left)
        section["top"] = self._format(self._top)
        section["width"] = self._format(self._width)
        section["height"] = self._format(self._height)
        section["maximized"] = "true" if self._maximized else "false"

    @staticmethod
    def _format(value) -> str:
        value = float(value)
        return str(int(value)) if value.is_integer() else str(value)

    @classmethod
    def from_window(cls, window, previous: "WindowPlacement | None" = None) -> "WindowPlacement | None":
        """None if the window has no size yet. a missing position (some wayland compositors) keeps the last one"""
        left, top, width, height = window.left, window.top, window.width, window.height
        if width is None or height is None:
            return None
        maximized = bool(getattr(window, "maximized", False))
        if left is None or top is None:
            if previous is None:
                return None
            left, top = previous.left(), previous.top()
        if maximized and previous is not None:
            return cls(previous.left(), previous.top(), previous.width(), previous.height(), True)
        return cls.from_section({
            "left": left,
            "top": top,
            "width": width,
            "height": height,
            "maximized": "true" if maximized else "false",
        })

    @classmethod
    def from_section(cls, section) -> "WindowPlacement | None":
        try:
            left = float(section.get("left", ""))
            top = float(section.get("top", ""))
            width = float(section.get("width", ""))
            height = float(section.get("height", ""))
        except (TypeError, ValueError):
            return None
        if width <= 0 or height <= 0:
            return None
        maximized = str(section.get("maximized", "false")).lower() == "true"
        return cls(left, top, width, height, maximized)

    @classmethod
    def screens(cls) -> list[Screen]:
        """the displays now, empty when they cannot be read"""
        if sys.platform == "win32":
            return cls._windows_screens()
        if sys.platform == "darwin":
            return cls._macos_screens()
        return cls._linux_screens()

    @staticmethod
    def parse_xrandr(text: str) -> list[Screen]:
        screens = []
        for line in text.splitlines():
            match = re.search(r"\sconnected(?:\s+primary)?\s+(\d+)x(\d+)\+(\d+)\+(\d+)", line)
            if match:
                width, height, left, top = (int(value) for value in match.groups())
                screens.append(Screen(left, top, width, height))
        return screens

    @classmethod
    def _linux_screens(cls) -> list[Screen]:
        # gnome's logical layout first: xrandr on wayland is often the xwayland framebuffer, a different pixel size
        mutter = cls._mutter_screens()
        if mutter:
            return mutter
        return cls._xrandr_screens()

    @classmethod
    def _mutter_screens(cls) -> list[Screen]:
        gdbus = shutil.which("gdbus")
        if not gdbus:
            return []
        try:
            result = subprocess.run(
                [gdbus, "call", "--session",
                 "--dest", "org.gnome.Mutter.DisplayConfig",
                 "--object-path", "/org/gnome/Mutter/DisplayConfig",
                 "--method", "org.gnome.Mutter.DisplayConfig.GetCurrentState"],
                capture_output=True, text=True, timeout=2,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        if result.returncode != 0 or not result.stdout:
            return []
        return cls.parse_mutter(result.stdout)

    @staticmethod
    def parse_mutter(text: str) -> list[Screen]:
        """logical monitors: position and scale, size from that connector's current mode divided by the scale"""
        modes = {}
        current_mode = re.compile(
            r"\('[^']+', (\d+), (\d+), [^,]+, [^,]+, \[[^\]]*\], \{[^}]*is-current': <true>")
        connector = re.compile(r"\(\('([^']+)', '[^']*', '[^']*', '[^']*'\), \[")
        for match in current_mode.finditer(text):
            headers = list(connector.finditer(text, 0, match.start()))
            if headers:
                modes[headers[-1].group(1)] = (int(match.group(1)), int(match.group(2)))
        logical = re.compile(
            r"\((\d+), (\d+), ([0-9.]+), (?:uint32 )?\d+, (?:true|false), \[\('([^']+)'")
        screens = []
        for match in logical.finditer(text):
            left, top, scale, name = int(match.group(1)), int(match.group(2)), float(match.group(3)), match.group(4)
            mode = modes.get(name)
            if not mode or scale <= 0:
                continue
            width, height = round(mode[0] / scale), round(mode[1] / scale)
            if width > 0 and height > 0:
                screens.append(Screen(left, top, width, height))
        return screens

    @classmethod
    def _xrandr_screens(cls) -> list[Screen]:
        try:
            result = subprocess.run(
                ["xrandr", "--current"], capture_output=True, text=True, timeout=2
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        if result.returncode != 0:
            return []
        return cls.parse_xrandr(result.stdout)

    @staticmethod
    def _windows_screens() -> list[Screen]:
        try:
            import ctypes
            from ctypes import wintypes
        except ImportError:
            return []
        screens = []

        class RECT(ctypes.Structure):
            _fields_ = (
                ("left", wintypes.LONG),
                ("top", wintypes.LONG),
                ("right", wintypes.LONG),
                ("bottom", wintypes.LONG),
            )

        MonitorEnumProc = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM
        )

        def callback(monitor, dc, rect, data):
            area = rect.contents
            screens.append(Screen(area.left, area.top, area.right - area.left, area.bottom - area.top))
            return True

        try:
            ctypes.windll.user32.EnumDisplayMonitors(None, None, MonitorEnumProc(callback), 0)
        except (AttributeError, OSError):
            return []
        return screens

    @staticmethod
    def _macos_screens() -> list[Screen]:
        try:
            import ctypes
            import ctypes.util
        except ImportError:
            return []

        class CGPoint(ctypes.Structure):
            _fields_ = (("x", ctypes.c_double), ("y", ctypes.c_double))

        class CGSize(ctypes.Structure):
            _fields_ = (("width", ctypes.c_double), ("height", ctypes.c_double))

        class CGRect(ctypes.Structure):
            _fields_ = (("origin", CGPoint), ("size", CGSize))

        path = ctypes.util.find_library("CoreGraphics") or (
            "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
        )
        try:
            core = ctypes.CDLL(path)
        except OSError:
            return []
        max_displays = 16
        displays = (ctypes.c_uint32 * max_displays)()
        count = ctypes.c_uint32()
        core.CGGetActiveDisplayList.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)
        ]
        core.CGGetActiveDisplayList.restype = ctypes.c_int32
        if core.CGGetActiveDisplayList(max_displays, displays, ctypes.byref(count)) != 0:
            return []
        core.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        core.CGDisplayBounds.restype = CGRect
        screens = []
        for index in range(count.value):
            bounds = core.CGDisplayBounds(displays[index])
            screens.append(Screen(bounds.origin.x, bounds.origin.y, bounds.size.width, bounds.size.height))
        return screens

class RueckgratConfig:
    DEFAULTS = {
        "hub": {
            "rueckgrat_hub_host": "rueckgrat.hub",
            "rueckgrat_hub_port": "443"
        },
        "chat": {
            "log_level": "DEBUG"
        }
    }

    def _config_path(self) -> Path:
        data = os.getenv("FLET_APP_STORAGE_DATA")
        if data:
            return Path(data) / "rueckgrat.conf"
        return Path.home() / ".config/Rueckgrat/rueckgrat.conf"

    def __init__(self, ):
        self.config_path=self._config_path()

        self.found_config = False
        self.config = configparser.ConfigParser()
        logger.info(f"Reading config from {self.config_path}")

        self._ensure_file()
        self._load()

    def data_dir(self) -> Path:
        """the app's own folder: rueckgrat.conf and the pinned hub certificates (#251)"""
        return self.config_path.parent

    def reload(self):
        """the file as it is now: other instances (the settings pages make their own) may have saved since (#251)"""
        if self.config_path.exists():
            self._load()

    def has_config(self):
        return self.found_config

    def _ensure_file(self):
        """Create config file with defaults if it doesn't exist."""
        if not self.config_path.exists():            
            logger.info("Config file not found, creating with defaults")

            if not self.config_path.parent.exists():
                self.config_path.parent.mkdir(parents=True, exist_ok=True)
                # only the folder we create here; existing ones (e.g. ~/.config) are left as they are
                self._chmod(self.config_path.parent, 0o700)

            # Write default config
            for section, values in self.DEFAULTS.items():
                self.config[section] = values

            self._write()

            if not self.config_path.exists():            
                logger.error(f"failed to write config to {self.config_path}")
        else:
            self.found_config = True

    @staticmethod
    def _chmod(path, mode):
        """best effort: some platforms (Android storage) don't do unix modes"""
        try:
            os.chmod(path, mode)
        except OSError as e:
            logger.debug(f"chmod {oct(mode)} {path} failed: {e}")

    def _write(self):
        """write the config owner read/write only: it holds the session token (stay logged in)"""
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(self.config_path, flags, 0o600)  # mode applies when the file is created
        try:
            os.fchmod(fd, 0o600)  # an existing file keeps its old mode otherwise
        except (OSError, AttributeError) as e:
            logger.debug(f"chmod 0o600 {self.config_path} failed: {e}")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            self.config.write(f)

    def _load(self):
        """Load config from file."""
        # files written by older versions were world readable
        if os.name == "posix" and self.config_path.stat().st_mode & 0o077:
            self._chmod(self.config_path, 0o600)
        with open(self.config_path, encoding="utf-8-sig") as f:
            self.config.read_file(f)

    def _save(self):
        """Persist current config back to disk. a setting the user saved (the network settings first) sets the chat up:
        has_config() for the next session too, Android reuses the process when the app is reopened and does not
        read the file again (#251)"""
        self._write()
        self.found_config = True
        logger.debug("writing config file")

    def _get(self, section, key, fallback=None):
        return self.config.get(section, key, fallback=fallback)

    def _set(self, section, key, value):
        """one setting into the file as it is now: other instances (the settings pages make their own) may have saved
        since this one read it, writing the old copy would undo them, e.g. Hub's login token write undid the host"""
        self.reload()
        if section not in self.config:
            self.config[section] = {}
        self.config[section][key] = str(value)
        self._save()

    # --- Properties ---

    @property
    def host(self):
        return self._get("hub", "rueckgrat_hub_host", "localhost")

    @host.setter
    def host(self, value):
        self._set("hub", "rueckgrat_hub_host", value)

    @property
    def port(self):
        return self._get("hub", "rueckgrat_hub_port", "443")

    @port.setter
    def port(self, value):
        self._set("hub", "rueckgrat_hub_port", value)

    @property
    def log_level(self):
        return self._get("chat", "log_level", "ERROR")

    @property
    def auto_update(self) -> bool:
        """#285 the app updates itself from the GitHub release of its hub (ClientUpdate), on unless switched off in the settings"""
        return self._get("chat", "auto_update", "true") == "true"

    @auto_update.setter
    def auto_update(self, value: bool):
        self._set("chat", "auto_update", "true" if value else "false")

    @property
    def enter_sends(self) -> bool:
        """enter sends a chat message (shift+enter is a new line). off: ctrl+enter sends"""
        return self._get("chat", "enter_sends", "false") == "true"

    @enter_sends.setter
    def enter_sends(self, value: bool):
        self._set("chat", "enter_sends", "true" if value else "false")

    @property
    def image_resolution(self) -> str:
        """#271 the aspect ratio last chosen in the image tool ("16:9"), a key of IMAGE_RESOLUTIONS"""
        return self._get("chat", "image_resolution", DEFAULT_IMAGE_RESOLUTION)

    @image_resolution.setter
    def image_resolution(self, value: str):
        self._set("chat", "image_resolution", value)

    @property
    def image_quality(self) -> str:
        """#271 the quality last chosen in the image tool, a key of IMAGE_QUALITIES"""
        return self._get("chat", "image_quality", DEFAULT_IMAGE_QUALITY)

    @image_quality.setter
    def image_quality(self, value: str):
        self._set("chat", "image_quality", value)

    @property
    def image_batch(self) -> str:
        """#271 how many images the image tool makes at once, as last chosen ("1".."4")"""
        return self._get("chat", "image_batch", "1")

    @image_batch.setter
    def image_batch(self, value: str):
        self._set("chat", "image_batch", value)

    @property
    def image_seed_lock(self) -> bool:
        """#271 the image tool keeps the seed of its seed field instead of a random one"""
        return self._get("chat", "image_seed_lock", "false") == "true"

    @image_seed_lock.setter
    def image_seed_lock(self, value: bool):
        self._set("chat", "image_seed_lock", "true" if value else "false")

    @property
    def translate_languages(self) -> tuple[str, str]:
        """#295 the translator's languages (upper half, lower half) as last chosen, an unknown one is its default"""
        stored = self._get("chat", "translate_languages", "").split(",")
        defaults = ("en", "de")
        return tuple(code if code in LANGUAGES else default
                     for code, default in zip(stored + [""] * (2 - len(stored)), defaults))

    @translate_languages.setter
    def translate_languages(self, value: tuple[str, str]):
        self._set("chat", "translate_languages", ",".join(value))

    @property
    def priority_cameras(self) -> list[int]:
        """#312 the cameras shown bigger in the Live and Timeline grids, picked on this device (ids, comma separated)"""
        ids = []
        for part in self._get("chat", "priority_cameras", "").split(","):
            try:
                ids.append(int(part.strip()))
            except ValueError:
                pass
        return ids

    @priority_cameras.setter
    def priority_cameras(self, value):
        self._set("chat", "priority_cameras", ",".join(str(int(i)) for i in value))

    @property
    def software_video_rendering(self) -> bool:
        """the camera streams are drawn by the CPU instead of the GPU (media_kit's S/W rendering), for machines whose GPU
        or driver shows them black or flickering. off by default, this device only"""
        return self._get("chat", "software_video_rendering", "false") == "true"

    @software_video_rendering.setter
    def software_video_rendering(self, value: bool):
        self._set("chat", "software_video_rendering", "true" if value else "false")

    @property
    def ui_language(self) -> str:
        """#233 UI language code ('auto' or a supported language code), this device only"""
        return (self._get("chat", "ui_language", "auto") or "auto").strip() or "auto"

    @ui_language.setter
    def ui_language(self, value: str):
        self._set("chat", "ui_language", (value or "auto").strip() or "auto")

    @property
    def theme(self) -> str:
        """"dark" (default) or "light", this device only"""
        return self._get("chat", "theme", "dark")

    @theme.setter
    def theme(self, value: str):
        self._set("chat", "theme", value)

    @property
    def font_scale(self) -> float:
        """the user's text size on top of the system's, 1.0 is the system size, this device only.
        the settings offer 0.8, 1.0 and 1.2, any other value can be set here by hand"""
        try:
            value = float(self._get("chat", "font_scale", "1.0"))
        except ValueError:
            return 1.0
        return value if value > 0 else 1.0

    @font_scale.setter
    def font_scale(self, value: float):
        self._set("chat", "font_scale", str(value))

    @property
    def refresh_token(self):
        """the stored session (stay logged in), "" when logged out"""
        return self._get("session", "refresh_token", "")

    @refresh_token.setter
    def refresh_token(self, value):
        self._set("session", "refresh_token", value or "")

    def window_placement(self) -> WindowPlacement | None:
        """the last desktop window position and size, None when none has been saved yet or it is invalid"""
        if not self.config.has_section("window"):
            return None
        return WindowPlacement.from_section(self.config["window"])

    def save_window_placement(self, placement: WindowPlacement):
        """the window's last position and size, this device only. _write() not _save(): a move on the first
        start must not count as the chat being set up"""
        self.reload()
        if "window" not in self.config:
            self.config["window"] = {}
        placement.write_to(self.config["window"])
        self._write()

    _LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG", "NOTSET"}

    @log_level.setter
    def log_level(self, value):
        name = str(value).upper()
        if name not in _LEVELS:
            raise ValueError(f"invalid log level: {value}")
        self._set("chat", "log_level", name)