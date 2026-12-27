import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from .camera_flip import CameraFlip
from .onvif_client import OnvifClient

SCHEMA = "http://www.onvif.org/ver10/schema"


class OnvifCameraFlip(CameraFlip):
    """a camera mounted upside down, through ONVIF (Media service): the rotation of its video source configuration
    (Extension/Rotate: Mode ON with Degree 180 turned, Mode OFF not). GetVideoSourceConfigurations reads it,
    SetVideoSourceConfiguration writes the configuration back with only the rotation changed. a camera whose
    configuration has no rotation does not support it"""

    def __init__(self, onvif: OnvifClient):
        self._onvif = onvif
        self._detail = ""

    def detail(self) -> str:
        return self._detail

    def get(self) -> bool | None:
        self._detail = ""
        found = self._configuration()
        if found is None:
            return None
        return self._flipped(found[1])

    def set(self, flipped: bool) -> bool | None:
        self._detail = ""
        found = self._configuration()
        if found is None:
            return None
        configuration, rotate = found
        if self._flipped(rotate) != bool(flipped):
            mode = self._onvif._find(rotate, "Mode")
            if mode is None:
                mode = ET.SubElement(rotate, f"{{{SCHEMA}}}Mode")
            mode.text = "ON" if flipped else "OFF"
            if flipped:
                degree = self._onvif._find(rotate, "Degree")
                if degree is None:
                    degree = ET.SubElement(rotate, f"{{{SCHEMA}}}Degree")
                degree.text = "180"
            ET.register_namespace("tt", SCHEMA)
            body = ("<trt:SetVideoSourceConfiguration><trt:Configuration"
                    + "".join(f' {name}="{escape(value, {chr(34): "&quot;"})}"' for name, value in configuration.attrib.items())
                    + ">" + "".join(ET.tostring(child, encoding="unicode") for child in configuration)
                    + "</trt:Configuration><trt:ForcePersistence>true</trt:ForcePersistence>"
                    "</trt:SetVideoSourceConfiguration>")
            if self._onvif._call(self._onvif._media(), body) is None:
                self._detail = "onvif: the camera did not take the rotation"
                return None
            found = self._configuration()       # what the camera has now
            if found is None:
                return None
        return self._flipped(found[1])

    def _configuration(self):
        """(the first video source configuration element, its Rotate element), None if the camera does not answer or
        its configuration has no rotation"""
        root = self._onvif._call(self._onvif._media(), "<trt:GetVideoSourceConfigurations/>")
        configurations = self._onvif._all(root, "Configurations")
        if not configurations:
            self._detail = "onvif: the camera's video source configuration could not be read"
            return None
        rotate = self._onvif._find(configurations[0], "Rotate")
        if rotate is None:
            self._detail = "onvif: the camera has no rotation setting"
            return None
        return configurations[0], rotate

    def _flipped(self, rotate) -> bool:
        """Mode ON turns the picture: by Degree, 180 unless the camera says otherwise"""
        if self._onvif._text(rotate, "Mode").upper() != "ON":
            return False
        degree = self._onvif._text(rotate, "Degree")
        return degree == "" or self._onvif._int(degree) % 360 == 180
