from .camera_deterrence import CameraDeterrence
from .onvif_camera_deterrence import OnvifCameraDeterrence
from .onvif_client import OnvifClient
from .reolink_camera_deterrence import ReolinkCameraDeterrence


class CameraDeterrences:
    """#310 picks the CameraDeterrence class of a camera's vendor: the first vendor class that matches the camera,
    else the standard ONVIF relay outputs. a new vendor gets its own class, listed in VENDORS"""

    VENDORS: tuple[type[CameraDeterrence], ...] = (ReolinkCameraDeterrence,)

    @classmethod
    def for_camera(cls, camera: dict, onvif: OnvifClient) -> CameraDeterrence:
        """camera: Camera.to_dict"""
        for vendor in cls.VENDORS:
            if vendor.matches(camera, {}):
                return vendor(camera, onvif)
        info = {}
        if onvif is not None:
            try:
                info = onvif.device_information()     # the stored vendor is often empty: the camera tells its maker
            except Exception:
                info = {}
        for vendor in cls.VENDORS:
            if vendor.matches(camera, info):
                return vendor(camera, onvif)
        return OnvifCameraDeterrence(onvif)
