class CameraDeterrence:
    """#310 a camera's spotlight/floodlight and integrated siren, switched on and off by an alarm. one subclass per
    vendor (ReolinkCameraDeterrence, ...), because vendors switch them differently; OnvifCameraDeterrence is the
    standard way for cameras without a vendor class"""

    @classmethod
    def matches(cls, camera: dict, info: dict) -> bool:
        """whether this class controls camera (Camera.to_dict), whose ONVIF device information is info
        ({"vendor", "model", ...}, {} if unknown)"""
        return False

    def set(self, spotlight: bool, siren: bool, active: bool) -> tuple[bool, bool, list[str]]:
        """switches the requested spotlight and/or siren on (active) or off. (spotlight done, siren done, details).
        never raises"""
        raise NotImplementedError
