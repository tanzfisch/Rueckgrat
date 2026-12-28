from ..logger import get_logger
from .camera_deterrence import CameraDeterrence
from .onvif_client import OnvifClient
from .reolink_camera import ReolinkCamera

logger = get_logger()

SIREN_TIMES = 30            # siren on: played this many times (alarm_mode "times"), unless stopped earlier


class ReolinkCameraDeterrence(ReolinkCamera, CameraDeterrence):
    """#310 a Reolink camera's spotlight and siren through Reolink's official HTTP API (ReolinkCamera): SetWhiteLed
    (WhiteLed state 1/0) for the spotlight, AudioAlarmPlay for the siren (alarm_mode "times" to play, "manul" with
    manual_switch 0 to stop)"""

    def __init__(self, camera: dict, onvif: OnvifClient):
        ReolinkCamera.__init__(self, camera, onvif)

    def set(self, spotlight: bool, siren: bool, active: bool) -> tuple[bool, bool, list[str]]:
        spot_ok = False
        siren_ok = False
        details = []
        self._problem = ""
        state = "on" if active else "off"
        try:
            if not self._login():
                return False, False, [f"reolink: {self._problem}"]
            if spotlight:
                spot_ok = self._command("SetWhiteLed", {"WhiteLed": {"channel": 0, "state": 1 if active else 0}})
                details.append(f"reolink spotlight {state}" if spot_ok else "reolink spotlight failed")
            if siren:
                if active:
                    param = {"alarm_mode": "times", "manual_switch": 0, "times": SIREN_TIMES, "channel": 0}
                else:
                    param = {"alarm_mode": "manul", "manual_switch": 0, "channel": 0}
                siren_ok = self._command("AudioAlarmPlay", param)
                details.append(f"reolink siren {state}" if siren_ok else "reolink siren failed")
        except Exception as e:
            logger.debug(f"reolink deterrence at {self._host()} failed: {type(e).__name__}")
            details.append("reolink: request failed")
        finally:
            self._logout()
        return spot_ok, siren_ok, details
