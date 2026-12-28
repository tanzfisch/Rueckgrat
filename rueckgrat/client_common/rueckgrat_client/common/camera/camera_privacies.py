from .camera_privacy import CameraPrivacy
from .onvif_client import OnvifClient
from .tapo_camera_privacy import TapoCameraPrivacy


class CameraPrivacies:
    """picks the CameraPrivacy class of a camera's vendor: the first vendor class that matches the camera, else None
    (the camera has no privacy mode Rueckgrat can switch). a new vendor gets its own class, listed in VENDORS"""

    VENDORS: tuple[type[CameraPrivacy], ...] = (TapoCameraPrivacy,)

    @classmethod
    def for_camera(cls, camera: dict, onvif: OnvifClient | None, username: str = "", password: str = "",
                   cloud_password: str = "") -> CameraPrivacy | None:
        """camera: Camera.to_dict"""
        for vendor in cls.VENDORS:
            if vendor.matches(camera, {}):
                return vendor(camera, onvif, username, password, cloud_password)
        info = {}
        if onvif is not None:
            try:
                info = onvif.device_information()     # the stored vendor is often empty: the camera tells its maker
            except Exception:
                info = {}
        for vendor in cls.VENDORS:
            if vendor.matches(camera, info):
                return vendor(camera, onvif, username, password, cloud_password)
        return None
