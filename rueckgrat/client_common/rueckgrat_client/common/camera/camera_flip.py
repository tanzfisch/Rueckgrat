class CameraFlip:
    """a camera mounted upside down: its picture turned by 180 degrees by the camera itself (its own rotation setting),
    not in software. one subclass per vendor (ReolinkCameraFlip, ...), because vendors set it differently;
    OnvifCameraFlip is the standard way (ONVIF video source rotation) for cameras without a vendor class"""

    def get(self) -> bool | None:
        """whether the camera turns its picture by 180 degrees, None if the camera does not support it or does not
        answer. never raises"""
        raise NotImplementedError

    def set(self, flipped: bool) -> bool | None:
        """turns the camera's picture by 180 degrees (flipped) or back. whether it is turned afterwards, None if the
        camera does not support it or did not take it. never raises"""
        raise NotImplementedError

    def detail(self) -> str:
        """why the last get or set failed, "" if it did not"""
        return ""
