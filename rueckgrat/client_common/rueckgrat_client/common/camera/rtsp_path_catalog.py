class RtspPathCatalog:
    """the RTSP paths cameras use, (main, sub) by maker, for the cameras without ONVIF. the maker's own are tried first,
    then everyone else's, then the generic ones. common defaults, not guaranteed: a camera can be set up differently"""
    PATHS = {
        "hikvision": [("/Streaming/Channels/101", "/Streaming/Channels/102")],
        "dahua": [("/cam/realmonitor?channel=1&subtype=0", "/cam/realmonitor?channel=1&subtype=1")],
        "amcrest": [("/cam/realmonitor?channel=1&subtype=0", "/cam/realmonitor?channel=1&subtype=1")],
        "reolink": [("/h264Preview_01_main", "/h264Preview_01_sub"), ("/h265Preview_01_main", "/h265Preview_01_sub")],
        "tp-link": [("/stream1", "/stream2")],
        "axis": [("/axis-media/media.amp", "/axis-media/media.amp?resolution=640x360")],
        "foscam": [("/videoMain", "/videoSub")],
        "uniview": [("/unicast/c1/s0/live", "/unicast/c1/s1/live")],
    }
    GENERIC = [("/live", ""), ("/stream", ""), ("/h264", ""), ("/1", "/2"), ("/", "")]

    def __init__(self, paths: dict | None = None, generic: list | None = None):
        self._paths = self.PATHS if paths is None else paths
        self._generic = self.GENERIC if generic is None else generic

    def candidates(self, vendor: str = "") -> list[tuple[str, str]]:
        """(main, sub) pairs in the order to try, sub "" when the pair has none"""
        vendor = (vendor or "").lower()
        own = [pair for key, pairs in self._paths.items() if vendor and key in vendor for pair in pairs]
        others = [pair for pairs in self._paths.values() for pair in pairs]
        ordered = []
        for pair in own + others + self._generic:
            if pair not in ordered:
                ordered.append(pair)
        return ordered
