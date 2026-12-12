from app.common import get_logger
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
            status, codec = probe.describe(main)
            if status == 0:
                return []   # no RTSP server there
            if status != 200:
                continue
            streams = [CameraStream(CameraStream.MAIN, probe.url(main), codec)]
            if sub:
                sub_status, sub_codec = probe.describe(sub)
                if sub_status == 200 and CameraStream(CameraStream.SUB, "", sub_codec).playable():
                    streams.append(CameraStream(CameraStream.SUB, probe.url(sub), sub_codec))
            return streams
        return []
