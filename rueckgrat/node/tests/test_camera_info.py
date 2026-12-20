"""what a camera tells about itself for its settings: OnvifClient.camera_info (device information, profiles, video
sources, services, MAC), RtspProbe's SDP details and StreamResolver.info. no camera: an ONVIF stand-in on loopback"""
import http.server
import threading

import pytest

from app.common.camera.camera import Camera
from app.common.camera.camera_credentials import CameraCredentials
from app.common.camera.camera_stream import CameraStream
from app.common.camera.onvif_client import OnvifClient
from app.common.camera.rtsp_probe import RtspProbe
from app.common.camera.stream_resolver import StreamResolver
from app.utils.camera_relay import CameraRelay

SOAP = ('xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tt="http://www.onvif.org/ver10/schema" '
        'xmlns:tds="http://www.onvif.org/ver10/device/wsdl" xmlns:trt="http://www.onvif.org/ver10/media/wsdl"')


def envelope(body: str) -> bytes:
    return f'<?xml version="1.0"?><s:Envelope {SOAP}><s:Body>{body}</s:Body></s:Envelope>'.encode()


class OnvifStandIn(http.server.BaseHTTPRequestHandler):
    """a camera that tells everything (full), one that refuses all but its device information and profiles (partial),
    or one whose answers are broken xml (broken)"""
    kind = "full"
    calls: list = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        cls = OnvifStandIn
        name = next((n for n in ("GetDeviceInformation", "GetCapabilities", "GetNetworkInterfaces", "GetProfiles",
                                 "GetVideoSources", "GetStreamUri", "GetSnapshotUri") if n in body), "?")
        cls.calls.append(name)
        answer = self.answer(cls, name)
        if answer is None:
            self.send_response(500)
            self.end_headers()
            return
        data = b"<not xml" if cls.kind == "broken" and name != "GetCapabilities" else envelope(answer)
        self.send_response(200)
        self.send_header("Content-Type", "application/soap+xml")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @staticmethod
    def answer(cls, name):
        base = f"http://127.0.0.1:{cls.port}"
        if name == "GetCapabilities":
            return (f"<tds:GetCapabilitiesResponse><tt:Capabilities>"
                    f"<tt:Media><tt:XAddr>{base}/onvif/media</tt:XAddr></tt:Media>"
                    f"<tt:Events><tt:XAddr>{base}/onvif/events</tt:XAddr></tt:Events>"
                    f"<tt:PTZ><tt:XAddr>{base}/onvif/ptz</tt:XAddr></tt:PTZ>"
                    f"<tt:Extension><tt:DeviceIO><tt:XAddr>{base}/onvif/deviceio</tt:XAddr></tt:DeviceIO></tt:Extension>"
                    f"</tt:Capabilities></tds:GetCapabilitiesResponse>")
        if cls.kind == "partial" and name not in ("GetDeviceInformation", "GetProfiles"):
            return None
        if name == "GetDeviceInformation":
            return ("<tds:GetDeviceInformationResponse><tds:Manufacturer>Reolink</tds:Manufacturer><tds:Model>P437</tds:Model>"
                    "<tds:FirmwareVersion>v3.1.0</tds:FirmwareVersion><tds:SerialNumber>SN123</tds:SerialNumber>"
                    "<tds:HardwareId>IPC_523</tds:HardwareId></tds:GetDeviceInformationResponse>")
        if name == "GetNetworkInterfaces":
            return ("<tds:GetNetworkInterfacesResponse><tds:NetworkInterfaces token='eth0'><tt:Info>"
                    "<tt:HwAddress>EC:71:DB:00:11:22</tt:HwAddress></tt:Info></tds:NetworkInterfaces>"
                    "</tds:GetNetworkInterfacesResponse>")
        if name == "GetProfiles":
            return ('<trt:GetProfilesResponse>'
                    '<trt:Profiles token="main"><tt:VideoEncoderConfiguration><tt:Encoding>H265</tt:Encoding>'
                    '<tt:Resolution><tt:Width>3840</tt:Width><tt:Height>2160</tt:Height></tt:Resolution>'
                    '<tt:RateControl><tt:FrameRateLimit>20</tt:FrameRateLimit><tt:BitrateLimit>6144</tt:BitrateLimit></tt:RateControl>'
                    '</tt:VideoEncoderConfiguration><tt:AudioEncoderConfiguration><tt:Encoding>AAC</tt:Encoding>'
                    '<tt:SampleRate>16</tt:SampleRate></tt:AudioEncoderConfiguration>'
                    '<tt:PTZConfiguration token="ptz"/>'
                    '<tt:Extension><tt:AudioOutputConfiguration token="out"/></tt:Extension></trt:Profiles>'
                    '<trt:Profiles token="sub"><tt:VideoEncoderConfiguration><tt:Encoding>H264</tt:Encoding>'
                    '<tt:Resolution><tt:Width>640</tt:Width><tt:Height>360</tt:Height></tt:Resolution>'
                    '</tt:VideoEncoderConfiguration></trt:Profiles>'
                    '</trt:GetProfilesResponse>')
        if name == "GetVideoSources":
            return ('<trt:GetVideoSourcesResponse><trt:VideoSources token="vs0"><tt:Framerate>20</tt:Framerate>'
                    '<tt:Resolution><tt:Width>3840</tt:Width><tt:Height>2160</tt:Height></tt:Resolution>'
                    '<tt:Extension><tt:Imaging><tt:LensDescription FocalLength="2.8"><tt:Offset x="0" y="0"/>'
                    '</tt:LensDescription></tt:Imaging></tt:Extension></trt:VideoSources></trt:GetVideoSourcesResponse>')
        if name == "GetStreamUri":
            return "<trt:GetStreamUriResponse><tt:MediaUri><tt:Uri>rtsp://127.0.0.1/stream</tt:Uri></tt:MediaUri></trt:GetStreamUriResponse>"
        if name == "GetSnapshotUri":
            return "<trt:GetSnapshotUriResponse><tt:MediaUri><tt:Uri>http://127.0.0.1/snap</tt:Uri></tt:MediaUri></trt:GetSnapshotUriResponse>"
        return None


@pytest.fixture
def camera():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), OnvifStandIn)
    OnvifStandIn.port = server.server_address[1]
    OnvifStandIn.calls = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{OnvifStandIn.port}/onvif/device_service"
    server.shutdown()
    server.server_close()


def test_device_information_keeps_vendor_and_model_and_adds_the_rest(camera):
    OnvifStandIn.kind = "full"
    info = OnvifClient(camera).device_information()
    assert info == {"vendor": "Reolink", "model": "P437", "firmware": "v3.1.0", "serial": "SN123", "hardware_id": "IPC_523"}
    assert OnvifStandIn.calls.count("GetDeviceInformation") == 1


def test_camera_info_reads_everything_a_full_camera_tells(camera):
    OnvifStandIn.kind = "full"
    info = OnvifClient(camera).camera_info()
    assert info["vendor"] == "Reolink" and info["firmware"] == "v3.1.0" and info["serial"] == "SN123"
    assert info["hardware_id"] == "IPC_523" and info["mac"] == "ec:71:db:00:11:22"
    assert info["capabilities"] == ["Media", "Events", "PTZ", "DeviceIO"]
    assert info["profiles"] == [
        {"name": "main", "codec": "H265", "width": 3840, "height": 2160, "fps": 20, "bitrate": 6144,
         "audio": "AAC 16 kHz", "audio_output": True, "ptz": True},
        {"name": "sub", "codec": "H264", "width": 640, "height": 360}]
    assert info["sources"] == [{"width": 3840, "height": 2160, "fps": 20.0, "lens": [2.8]}]


def test_camera_info_of_a_partial_camera_leaves_out_what_it_refuses(camera):
    OnvifStandIn.kind = "partial"
    info = OnvifClient(camera).camera_info()
    assert info["model"] == "P437" and [p["name"] for p in info["profiles"]] == ["main", "sub"]
    assert "mac" not in info and "sources" not in info
    assert info["capabilities"] == ["Media", "Events", "PTZ", "DeviceIO"]


def test_camera_info_of_broken_answers_or_no_camera_is_empty_or_partial(camera):
    OnvifStandIn.kind = "broken"
    info = OnvifClient(camera).camera_info()
    assert "vendor" not in info and "profiles" not in info
    assert OnvifClient("http://127.0.0.1:9/onvif/device_service", timeout=0.5).camera_info() == {}


SDP = ("v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=stream\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n"
       "a=framesize:96 1920-1080\r\nm=audio 0 RTP/AVP 8\r\na=rtpmap:8 PCMA/8000\r\n")


def test_sdp_tells_codec_size_and_sound():
    assert RtspProbe._sdp(SDP) == {"codec": "H264", "width": 1920, "height": 1080, "audio": "PCMA"}
    assert RtspProbe._sdp("v=0\nm=video 0 RTP/AVP 96\na=rtpmap:96 H265/90000\na=x-dimensions:1280, 720\n") == \
        {"codec": "H265", "width": 1280, "height": 720}
    assert RtspProbe._sdp("v=0\n") == {}


class FakeProbe:
    def __init__(self, host, port, credentials):
        pass

    def url(self, path):
        return f"rtsp://10.0.0.6{path}"

    def describe_stream(self, path):
        return 200, {"codec": "H264", "width": 1920 if "main" in path or path.endswith("1") else 640, "audio": "PCMU"}


def test_resolver_info_of_an_rtsp_only_camera_is_its_streams():
    resolver = StreamResolver(rtsp_probe=FakeProbe)
    camera = Camera("10.0.0.6", rtsp_port=554)
    streams = resolver.resolve(camera, CameraCredentials())
    assert streams and streams[0].width() in (1920, 640)
    info = resolver.info(camera, CameraCredentials(), streams)
    assert set(info) == {"streams"} and info["streams"][0]["kind"] == "main" and info["streams"][0]["codec"] == "H264"
    assert info["streams"][0]["audio"] == "PCMU"


def test_resolver_info_of_an_onvif_camera_has_its_info_and_streams(camera):
    OnvifStandIn.kind = "full"
    resolver = StreamResolver()
    found = Camera("127.0.0.1", onvif_url=camera)
    streams = resolver.resolve(found, CameraCredentials())
    info = resolver.info(found, CameraCredentials(), streams)
    assert info["serial"] == "SN123" and [s["kind"] for s in info["streams"]] == ["main", "sub"]
    assert info["streams"][0]["width"] == 3840


def test_relay_info(camera):
    OnvifStandIn.kind = "full"
    relay = CameraRelay.__new__(CameraRelay)
    relay._resolver = StreamResolver()
    info = relay.info({"host": "127.0.0.1", "onvif_url": camera}, "", "")
    assert info["model"] == "P437" and info["streams"]
    assert relay.info({"host": "127.0.0.1", "onvif_url": camera}, "", "", [{"kind": "main", "codec": "H265"}])["streams"] ==         [{"kind": "main", "codec": "H265"}]


def test_the_resolve_route_answers_the_streams_and_the_info(camera, monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    OnvifStandIn.kind = "full"
    relay = CameraRelay.__new__(CameraRelay)
    relay._resolver = StreamResolver()
    monkeypatch.setattr(main, "_cameras", lambda: relay)
    answer = TestClient(main.app).post("/cameras/resolve", json={"camera": {"host": "127.0.0.1", "onvif_url": camera}})
    assert answer.status_code == 200
    assert [s["kind"] for s in answer.json()["streams"]][:2] == ["main", "sub"]
    assert answer.json()["info"]["serial"] == "SN123"
