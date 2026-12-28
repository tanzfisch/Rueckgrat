class CameraPrivacy:
    """a camera's privacy mode (its lens covered, no picture and no stream), switched on and off by the camera itself.
    one subclass per vendor (TapoCameraPrivacy, ...), because vendors switch it differently. a camera whose vendor has
    no class has no privacy mode that Rueckgrat can switch"""

    @classmethod
    def matches(cls, camera: dict, info: dict) -> bool:
        """whether this class controls camera (Camera.to_dict), whose ONVIF device information is info
        ({"vendor", "model", ...}, {} if unknown)"""
        return False

    def get_privacy_mode(self) -> bool | None:
        """whether the camera's privacy mode is on, None if the camera does not support it or does not answer.
        never raises"""
        raise NotImplementedError

    def set_privacy_mode(self, enabled: bool) -> bool | None:
        """turns the camera's privacy mode on or off. whether it is on afterwards, None if the camera does not support
        it or did not take it. never raises"""
        raise NotImplementedError

    def detail(self) -> str:
        """why the last get or set failed, "" if it did not"""
        return ""
