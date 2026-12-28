from ..logger import get_logger
from .camera_flip import CameraFlip
from .onvif_client import OnvifClient
from .reolink_camera import ReolinkCamera

logger = get_logger()


class ReolinkCameraFlip(ReolinkCamera, CameraFlip):
    """a Reolink camera mounted upside down, through Reolink's official HTTP API (ReolinkCamera): the ISP setting
    "rotation" (0: normal, 1: turned by 180 degrees), read with GetIsp and written with SetIsp. SetIsp gets the ISP
    settings GetIsp returned with only "rotation" changed, so the other image settings stay as they are"""

    def __init__(self, camera: dict, onvif: OnvifClient):
        ReolinkCamera.__init__(self, camera, onvif)
        self._detail = ""

    def detail(self) -> str:
        return self._detail

    def get(self) -> bool | None:
        self._detail = ""
        try:
            if not self._login():
                self._detail = f"reolink: {self._problem}"
                return None
            isp = self._isp()
            return None if isp is None else bool(int(isp.get("rotation") or 0))
        except Exception as e:
            logger.debug(f"reolink flip at {self._host()} failed: {type(e).__name__}")
            self._detail = "reolink: request failed"
            return None
        finally:
            self._logout()

    def set(self, flipped: bool) -> bool | None:
        self._detail = ""
        try:
            if not self._login():
                self._detail = f"reolink: {self._problem}"
                return None
            isp = self._isp()
            if isp is None:
                return None
            if bool(int(isp.get("rotation") or 0)) != bool(flipped):
                isp = {**isp, "channel": isp.get("channel", 0), "rotation": 1 if flipped else 0}
                if not self._command("SetIsp", {"Isp": isp}):
                    self._detail = "reolink: the camera did not take the rotation"
                    return None
                isp = self._isp()       # what the camera has now
                if isp is None:
                    return None
            return bool(int(isp.get("rotation") or 0))
        except Exception as e:
            logger.debug(f"reolink flip at {self._host()} failed: {type(e).__name__}")
            self._detail = "reolink: request failed"
            return None
        finally:
            self._logout()

    def _isp(self) -> dict | None:
        """the camera's ISP settings (GetIsp), None if it does not answer or has no rotation setting"""
        answer = self._request("GetIsp", {"channel": 0}, action=1)
        isp = (answer.get("value") or {}).get("Isp") if answer else None
        if not isinstance(isp, dict):
            self._detail = "reolink: the camera's image settings could not be read"
            return None
        if "rotation" not in isp:
            self._detail = "reolink: the camera has no rotation setting"
            return None
        return dict(isp)
