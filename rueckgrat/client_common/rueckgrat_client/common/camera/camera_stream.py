class CameraStream:
    """one stream of a camera: the main (full resolution) or sub (small, for the grid) RTSP stream or its snapshot url.
    the url never holds credentials, they are on the camera (CameraCredentials.apply_to)"""
    MAIN, SUB, SNAPSHOT = "main", "sub", "snapshot"
    KINDS = (MAIN, SUB, SNAPSHOT)
    MP4_CODECS = ("H264", "H265")    # what go2rtc puts into the fragmented MP4 the apps play (not MJPEG, which some cameras use for the sub stream)

    def __init__(self, kind: str, url: str, codec: str = "", width: int = 0, height: int = 0, audio: str = ""):
        if kind not in self.KINDS:
            raise ValueError(f"unknown stream kind {kind!r}")
        self._kind = kind
        self._url = url
        self._codec = codec or ""
        self._width = int(width or 0)
        self._height = int(height or 0)
        self._audio = audio or ""        # its sound's codec, if the RTSP probe saw one (the camera info)

    def kind(self) -> str:
        return self._kind

    def url(self) -> str:
        return self._url

    def codec(self) -> str:
        return self._codec

    def playable(self) -> bool:
        """the relay can serve it as MP4: H.264 or H.265, or a codec nobody reported (tried anyway)"""
        return not self._codec or self._codec.upper() in self.MP4_CODECS

    def width(self) -> int:
        return self._width

    def height(self) -> int:
        return self._height

    def audio(self) -> str:
        return self._audio

    def to_dict(self) -> dict:
        stream = {"kind": self._kind, "url": self._url, "codec": self._codec, "width": self._width, "height": self._height}
        return stream | {"audio": self._audio} if self._audio else stream

    @classmethod
    def from_dict(cls, data: dict) -> "CameraStream":
        return cls(data["kind"], data["url"], data.get("codec", ""), data.get("width", 0), data.get("height", 0))
