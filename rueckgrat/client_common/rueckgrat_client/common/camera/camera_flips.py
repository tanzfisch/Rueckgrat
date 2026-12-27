from .camera_flip import CameraFlip
from .onvif_camera_flip import OnvifCameraFlip
from .onvif_client import OnvifClient
from .reolink_camera import ReolinkCamera
from .reolink_camera_flip import ReolinkCameraFlip


class CameraFlips:
    """picks the CameraFlip class of a camera's vendor: the first vendor class that matches the camera, else the
    standard ONVIF rotation. a new vendor gets its own class, listed in VENDORS"""

    VENDORS: tuple[tuple[type[ReolinkCamera], type[CameraFlip]], ...] = ((ReolinkCamera, ReolinkCameraFlip),)

    @classmethod
    def for_camera(cls, camera: dict, onvif: OnvifClient) -> CameraFlip:
        """camera: Camera.to_dict"""
        for vendor, flip in cls.VENDORS:
            if vendor.matches(camera, {}):
                return flip(camera, onvif)
        info = {}
        if onvif is not None:
            try:
                info = onvif.device_information()     # the stored vendor is often empty: the camera tells its maker
            except Exception:
                info = {}
        for vendor, flip in cls.VENDORS:
            if vendor.matches(camera, info):
                return flip(camera, onvif)
        return OnvifCameraFlip(onvif)
