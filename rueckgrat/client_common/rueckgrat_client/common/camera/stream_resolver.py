from ..logger import get_logger
from .camera import Camera
from .camera_credentials import CameraCredentials
from .camera_stream import CameraStream
from .onvif_client import OnvifClient
from .rtsp_path_catalog import RtspPathCatalog
from .rtsp_probe import RtspProbe
logger = get_logger()


class StreamResolver:
    """the streams of a camera: its ONVIF profiles (largest the main, smallest the sub, the main's snapshot) when it has
    ONVIF, else the known RTSP paths, each checked with DESCRIBE. [] when none answers, e.g. without the credentials"""

    def __init__(self, catalog: RtspPathCatalog | None = None, onvif_client=OnvifClient, rtsp_probe=RtspProbe):
        self._catalog = catalog or RtspPathCatalog()
        self._onvif_client = onvif_client
        self._rtsp_probe = rtsp_probe

    def resolve(self, camera: Camera, credentials: CameraCredentials) -> list[CameraStream]:
        streams = self._from_onvif(camera, credentials) if camera.onvif_url() else []
        return streams or self._from_rtsp(camera, credentials)

    def info(self, camera: Camera, credentials: CameraCredentials, streams: list) -> dict:
        """what the camera tells about itself (OnvifClient.camera_info) if it has ONVIF and answers, else, or besides,
        its streams as resolved (CameraStream or CameraStream.to_dict: {kind, codec, width, height, audio} of each,
        without the snapshot and without what is not known): {} if nothing is known"""
        info = {}
        if camera.onvif_url():
            try:
                info = self._onvif_client(camera.onvif_url(), credentials).camera_info() or {}
            except Exception as e:
                logger.debug(f"camera info of {camera.host()} failed: {e!r}")
        known = []
        for s in streams:
            s = s if isinstance(s, dict) else s.to_dict() | {"audio": s.audio()}
            if s.get("kind") == CameraStream.SNAPSHOT:
                continue
            known.append({key: s[key] for key in ("kind", "codec", "width", "height", "audio") if s.get(key)})
        if known:
            info["streams"] = known
        return info

    def _from_onvif(self, camera: Camera, credentials: CameraCredentials) -> list[CameraStream]:
        client = self._onvif_client(camera.onvif_url(), credentials)
        profiles = sorted(client.profiles(), key=lambda p: p["width"] * p["height"], reverse=True)
        # only profiles the relay can serve as MP4: a Tapo C100 e.g. has an MJPEG profile as its smallest one
        playable = [p for p in profiles if CameraStream(CameraStream.MAIN, "", p["codec"]).playable()]
        profiles = playable or profiles
        streams = []
        for kind, profile in ((CameraStream.MAIN, profiles[0] if profiles else None),
                              (CameraStream.SUB, profiles[-1] if len(profiles) > 1 else None)):
            url = client.stream_uri(profile["token"]) if profile else ""
            if url:
                streams.append(CameraStream(kind, url, profile["codec"].upper(), profile["width"], profile["height"]))
        snapshot = client.snapshot_uri(profiles[0]["token"]) if streams else ""
        if snapshot:
            streams.append(CameraStream(CameraStream.SNAPSHOT, snapshot))
        return streams

    def _from_rtsp(self, camera: Camera, credentials: CameraCredentials) -> list[CameraStream]:
        probe = self._rtsp_probe(camera.host(), camera.rtsp_port() or 554, credentials)
        for main, sub in self._catalog.candidates(camera.vendor()):
            status, sdp = self._describe(probe, main)
            if status == 0:
                return []   # no RTSP server there
            if status != 200:
                continue
            streams = [self._stream(CameraStream.MAIN, probe.url(main), sdp)]
            if sub:
                sub_status, sub_sdp = self._describe(probe, sub)
                if sub_status == 200 and CameraStream(CameraStream.SUB, "", sub_sdp.get("codec", "")).playable():
                    streams.append(self._stream(CameraStream.SUB, probe.url(sub), sub_sdp))
            return streams
        return []

    @staticmethod
    def _describe(probe, path: str) -> tuple[int, dict]:
        """(status, SDP details) of the path: describe_stream, or describe (the codec only) of a probe without it"""
        if hasattr(probe, "describe_stream"):
            return probe.describe_stream(path)
        status, codec = probe.describe(path)
        return status, {"codec": codec} if codec else {}

    @staticmethod
    def _stream(kind: str, url: str, sdp: dict) -> CameraStream:
        return CameraStream(kind, url, sdp.get("codec", ""), sdp.get("width", 0), sdp.get("height", 0), sdp.get("audio", ""))
