import time
from pathlib import Path
from typing import Optional

import requests

from rueckgrat_client.common import get_logger
logger = get_logger()


class GitHubRelease:
    """#285 a release of Rückgrat on GitHub and its assets, where the apps find their newer builds. the public API without
    a token (60 requests an hour per address) over the system's CA (not the hub's certificate): when the limit is
    reached it is not asked again before it resets. an unreachable GitHub or a version without a release is no error"""
    API = "https://api.github.com/repos/tanzfisch/Rueckgrat/releases/tags/"
    TIMEOUT = 20
    BACK_OFF = 3600     # seconds without a reset time from GitHub

    def __init__(self):
        self._assets: dict[str, str] = {}   # the found release's asset names and download urls
        self._resume = 0.0                  # time.time() from which GitHub is asked again (rate limit)

    def find(self, version: str) -> bool:
        """the release of the version, tagged "v0.45.0" or "0.45.0". False (quietly) without one or GitHub"""
        self._assets = {}
        if time.time() < self._resume:
            return False
        version = version.removeprefix("v")
        for tag in (f"v{version}", version):
            try:
                response = requests.get(self.API + tag, headers={"Accept": "application/vnd.github+json"}, timeout=self.TIMEOUT)
            except requests.RequestException as e:
                logger.debug(f"GitHub not reachable: {e!r}")
                return False
            if response.status_code == 200:
                assets = response.json().get("assets", [])
                self._assets = {asset["name"]: asset["browser_download_url"] for asset in assets if isinstance(asset, dict)
                                and isinstance(asset.get("name"), str) and isinstance(asset.get("browser_download_url"), str)}
                return True
            if response.status_code in (403, 429):
                self._back_off(response)
                return False
            if response.status_code != 404:
                logger.debug(f"GitHub release {tag}: http {response.status_code}")
                return False
        return False

    def text(self, name: str) -> Optional[str]:
        """a small asset of the found release (an update entry), None without it"""
        url = self._assets.get(name)
        if url is None:
            return None
        try:
            response = requests.get(url, timeout=self.TIMEOUT)
        except requests.RequestException as e:
            logger.debug(f"GitHub not reachable: {e!r}")
            return None
        return response.text if response.status_code == 200 else None

    def download(self, name: str, path: Path) -> bool:
        """an asset of the found release into the file (complete or not at all)"""
        url = self._assets.get(name)
        if url is None:
            return False
        part = path.with_name(path.name + ".part")
        try:
            with requests.get(url, stream=True, timeout=self.TIMEOUT) as response:
                if response.status_code != 200:
                    logger.warning(f"the update {name} can't be downloaded: http {response.status_code}")
                    return False
                with open(part, "wb") as f:
                    for chunk in response.iter_content(1024 * 1024):
                        f.write(chunk)
            part.replace(path)
            return True
        except (requests.RequestException, OSError) as e:
            logger.warning(f"the update {name} can't be downloaded: {e!r}")
            part.unlink(missing_ok=True)
            return False

    def _back_off(self, response):
        """GitHub limits the requests (or refuses them): not asked again before the limit resets"""
        reset = response.headers.get("X-RateLimit-Reset", "")
        wait = response.headers.get("Retry-After", "")
        if reset.isdigit():
            self._resume = float(reset)
        elif wait.isdigit():
            self._resume = time.time() + int(wait)
        else:
            self._resume = time.time() + self.BACK_OFF
        logger.info(f"GitHub limits the update checks, the next one in {max(0, int(self._resume - time.time()))} s")
