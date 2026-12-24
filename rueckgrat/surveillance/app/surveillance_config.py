import configparser
import os
import sys
from pathlib import Path

from rueckgrat_client.common import get_logger

logger = get_logger()


class SurveillanceConfig:
    """#273 the surveillance client's own settings file (~/.config/RueckgratSurveillance/surveillance.conf, or under
    XDG_CONFIG_HOME): the hub's host and port, the session (stay logged in), the log level and (#286) the appearance (theme, font_scale). next to it the app keeps
    the certificates it trusts (hub-certs, see HubTrust). nothing of chat's is read, the client runs without chat.
    it has what Hub needs of a config: host, port, data_dir(), reload(), refresh_token.
    the deploy sets the hub with: python -m app.surveillance_config HOST PORT"""

    DEFAULT_HOST = "rueckgrat.hub"
    DEFAULT_PORT = "443"

    def __init__(self):
        self.config_path = self._config_path()
        self.config = configparser.ConfigParser()
        self.reload()

    @staticmethod
    def _config_path() -> Path:
        base = os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config"
        return Path(base) / "RueckgratSurveillance" / "surveillance.conf"

    def data_dir(self) -> Path:
        return self.config_path.parent

    def reload(self):
        """the file as it is now (the installer or another instance may have written it)"""
        self.config = configparser.ConfigParser()
        if self.config_path.exists():
            with open(self.config_path, encoding="utf-8-sig") as f:
                self.config.read_file(f)

    def has_config(self) -> bool:
        """the hub was set, by the installer or the user"""
        return self.config.has_option("hub", "host")

    @property
    def host(self) -> str:
        return self.config.get("hub", "host", fallback=self.DEFAULT_HOST)

    @host.setter
    def host(self, value):
        self._set("hub", "host", value)

    @property
    def port(self) -> str:
        return self.config.get("hub", "port", fallback=self.DEFAULT_PORT)

    @port.setter
    def port(self, value):
        self._set("hub", "port", value)

    @property
    def refresh_token(self) -> str:
        """the stored session (stay logged in), "" when logged out"""
        return self.config.get("session", "refresh_token", fallback="")

    @refresh_token.setter
    def refresh_token(self, value):
        self._set("session", "refresh_token", value or "")

    @property
    def auto_update(self) -> bool:
        """#285 the app updates itself from the GitHub release of its hub (ClientUpdate), [app] auto_update = false switches it off"""
        return self.config.get("app", "auto_update", fallback="true") == "true"

    @auto_update.setter
    def auto_update(self, value: bool):
        self._set("app", "auto_update", "true" if value else "false")

    @property
    def theme(self) -> str:
        """#286 "dark" (default) or "light", this device only, like chat's"""
        return self.config.get("app", "theme", fallback="dark")

    @theme.setter
    def theme(self, value: str):
        self._set("app", "theme", value)

    @property
    def font_scale(self) -> float:
        """#286 the user's text size on top of the system's, 1.0 is the system size, this device only"""
        try:
            value = float(self.config.get("app", "font_scale", fallback="1.0"))
        except ValueError:
            return 1.0
        return value if value > 0 else 1.0

    @font_scale.setter
    def font_scale(self, value: float):
        self._set("app", "font_scale", value)

    @property
    def priority_cameras(self) -> list[int]:
        """#312 the cameras shown bigger in the Live and Timeline grids, picked on this device (ids, comma separated)"""
        ids = []
        for part in self.config.get("app", "priority_cameras", fallback="").split(","):
            try:
                ids.append(int(part.strip()))
            except ValueError:
                pass
        return ids

    @priority_cameras.setter
    def priority_cameras(self, value):
        self._set("app", "priority_cameras", ",".join(str(int(i)) for i in value))

    @property
    def software_video_rendering(self) -> bool:
        """the camera streams are drawn by the CPU instead of the GPU (media_kit's S/W rendering), for machines whose GPU
        or driver shows them black or flickering. off by default, this device only"""
        return self.config.get("app", "software_video_rendering", fallback="false") == "true"

    @software_video_rendering.setter
    def software_video_rendering(self, value: bool):
        self._set("app", "software_video_rendering", "true" if value else "false")

    @property
    def ui_language(self) -> str:
        """#233 UI language code ('auto' or a supported language code), this device only"""
        return self.config.get("app", "ui_language", fallback="auto").strip() or "auto"

    @ui_language.setter
    def ui_language(self, value: str):
        self._set("app", "ui_language", (value or "auto").strip() or "auto")

    @property
    def log_level(self) -> str:
        return self.config.get("app", "log_level", fallback="INFO")

    def _set(self, section: str, key: str, value):
        """one setting into the file as it is now, not the copy read at the start (the session token changes while the app runs)"""
        self.reload()
        if section not in self.config:
            self.config[section] = {}
        self.config[section][key] = str(value)
        self._write()

    def _write(self):
        """owner read/write only: it holds the session token"""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.fchmod(fd, 0o600)
        except OSError as e:
            logger.debug(f"chmod 0o600 {self.config_path} failed: {e}")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            self.config.write(f)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python -m app.surveillance_config HOST PORT")
    config = SurveillanceConfig()
    config.host, config.port = sys.argv[1], sys.argv[2]
    print(f"hub {config.host}:{config.port} saved in {config.config_path}")
