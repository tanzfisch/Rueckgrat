"""#309 the optical zoom of a camera (ONVIF PTZ zoom): OnvifClient asks the camera whether it zooms and moves the zoom,
CameraRelay.zoom does it with the camera's login. no camera: an ONVIF stand-in on loopback"""
import http.server
import threading

import pytest

from app.common.camera.onvif_client import OnvifClient
from app.utils.camera_relay import CameraRelay

SOAP = 'xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tt="http://www.onvif.org/ver10/schema" xmlns:tds="http://www.onvif.org/ver10/device/wsdl" xmlns:trt="http://www.onvif.org/ver10/media/wsdl" xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl"'


def envelope(body: str) -> bytes:
    return f'<?xml version="1.0"?><s:Envelope {SOAP}><s:Body>{body}</s:Body></s:Envelope>'.encode()


class OnvifStandIn(http.server.BaseHTTPRequestHandler):
    """a camera with (zoom) or without an optical zoom, or without any PTZ"""
    kind = "zoom"
    spaces = ("AbsoluteZoomPositionSpace", "RelativeZoomTranslationSpace", "ContinuousZoomVelocitySpace")
    position = 0.3
    reports_position = True     # a Reolink P437's GetStatus has no Position at all
    calls: list = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        cls = OnvifStandIn
        name = next((n for n in ("GetCapabilities", "GetProfiles", "GetNodes", "GetStatus", "AbsoluteMove", "RelativeMove",
                                 "ContinuousMove", "Stop") if n in body), "?")
        cls.calls.append((name, body))
        answer = self.answer(cls, name, body)
        if answer is None:
            self.send_response(500)
            self.end_headers()
            return
        data = envelope(answer)
        self.send_response(200)
        self.send_header("Content-Type", "application/soap+xml")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @staticmethod
    def answer(cls, name, body):
        base = f"http://127.0.0.1:{cls.port}"
        if name == "GetCapabilities":
            ptz = "" if cls.kind == "no ptz" else f"<tt:PTZ><tt:XAddr>{base}/onvif/ptz</tt:XAddr></tt:PTZ>"
            return f"<tds:GetCapabilitiesResponse><tt:Capabilities><tt:Media><tt:XAddr>{base}/onvif/media</tt:XAddr></tt:Media>{ptz}</tt:Capabilities></tds:GetCapabilitiesResponse>"
        if name == "GetProfiles":
            return ('<trt:GetProfilesResponse><trt:Profiles token="main"><tt:PTZConfiguration token="ptz"><tt:NodeToken>node0</tt:NodeToken>'
                    '</tt:PTZConfiguration><tt:VideoEncoderConfiguration><tt:Encoding>H264</tt:Encoding></tt:VideoEncoderConfiguration>'
                    '</trt:Profiles></trt:GetProfilesResponse>')
        if name == "GetNodes":
            spaces = cls.spaces if cls.kind == "zoom" else ()
            zoom = "".join(f"<tt:{s}><tt:URI>u</tt:URI></tt:{s}>" for s in spaces)
            return f'<tptz:GetNodesResponse><tptz:PTZNode token="node0"><tt:SupportedPTZSpaces>{zoom}</tt:SupportedPTZSpaces></tptz:PTZNode></tptz:GetNodesResponse>'
        if name == "GetStatus":
            zoom = f'<tt:Zoom x="{cls.position}"/>' if cls.kind == "zoom" else ""
            if not cls.reports_position:
                return "<tptz:GetStatusResponse><tptz:PTZStatus><tt:MoveStatus><tt:Zoom>IDLE</tt:Zoom></tt:MoveStatus></tptz:PTZStatus></tptz:GetStatusResponse>"
            return f"<tptz:GetStatusResponse><tptz:PTZStatus><tt:Position>{zoom}</tt:Position><tt:MoveStatus><tt:Zoom>IDLE</tt:Zoom></tt:MoveStatus></tptz:PTZStatus></tptz:GetStatusResponse>"
        if name == "AbsoluteMove":
            cls.position = float(body.split('<tt:Zoom x="')[1].split('"')[0])
            return "<tptz:AbsoluteMoveResponse/>"
        if name == "RelativeMove":
            cls.position = round(cls.position + float(body.split('<tt:Zoom x="')[1].split('"')[0]), 3)
            return "<tptz:RelativeMoveResponse/>"
        if name in ("ContinuousMove", "Stop"):
            return f"<tptz:{name}Response/>"
        return None


@pytest.fixture
def camera():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), OnvifStandIn)
    OnvifStandIn.port = server.server_address[1]
    OnvifStandIn.kind, OnvifStandIn.position, OnvifStandIn.calls = "zoom", 0.3, []
    OnvifStandIn.spaces = ("AbsoluteZoomPositionSpace", "RelativeZoomTranslationSpace", "ContinuousZoomVelocitySpace")
    OnvifStandIn.reports_position = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"host": "127.0.0.1", "onvif_url": f"http://127.0.0.1:{OnvifStandIn.port}/onvif/device_service"}
    server.shutdown()
    server.server_close()


def names():
    return [name for name, _ in OnvifStandIn.calls]


def test_a_zoom_camera_tells_its_zoom(camera):
    assert OnvifClient(camera["onvif_url"]).zoom() == {"supported": True, "position": 0.3}


@pytest.mark.parametrize("kind", ["no ptz", "ptz without zoom"])
def test_a_camera_without_zoom_is_not_supported(camera, kind):
    OnvifStandIn.kind = kind
    assert OnvifClient(camera["onvif_url"]).zoom() == {"supported": False, "position": None}
    assert OnvifClient(camera["onvif_url"]).set_zoom("in") == {"supported": False, "position": None}
    assert not {"AbsoluteMove", "RelativeMove", "ContinuousMove"} & set(names())


def test_zoom_in_and_out_move_a_step_to_a_position(camera):
    client = OnvifClient(camera["onvif_url"])
    assert client.set_zoom("in") == {"supported": True, "position": 0.4}
    assert client.set_zoom("out") == {"supported": True, "position": 0.3}
    assert client.set_zoom(position=0.9) == {"supported": True, "position": 0.9}
    assert "RelativeMove" not in names()


def test_the_zoom_stays_in_its_range(camera):
    OnvifStandIn.position = 0.95
    assert OnvifClient(camera["onvif_url"]).set_zoom("in")["position"] == 1.0
    OnvifStandIn.position = 0.05
    assert OnvifClient(camera["onvif_url"]).set_zoom("out")["position"] == 0.0


def test_without_absolute_moves_a_step_is_relative(camera):
    OnvifStandIn.spaces = ("RelativeZoomTranslationSpace",)
    assert OnvifClient(camera["onvif_url"]).set_zoom("in") == {"supported": True, "position": 0.4}
    assert "AbsoluteMove" not in names()


def test_with_only_continuous_zoom_it_moves_for_a_moment_and_stops(camera, monkeypatch):
    OnvifStandIn.spaces = ("ContinuousZoomVelocitySpace",)
    monkeypatch.setattr("app.common.camera.onvif_client.ZOOM_PULSE", 0.01)
    OnvifClient(camera["onvif_url"]).set_zoom("out")
    moves = [(n, b) for n, b in OnvifStandIn.calls if n in ("ContinuousMove", "Stop")]
    assert [n for n, _ in moves] == ["ContinuousMove", "Stop"] and '<tt:Zoom x="-1.0"/>' in moves[0][1]


def test_a_reolink_p437_zooms_with_continuous_move_though_it_tells_no_position(camera, monkeypatch):
    """#309 the P437: PTZ node 000 with only ContinuousZoomVelocitySpace (and ZoomSpeedSpace), profile token 000 with
    PTZ configuration, GetStatus without a position. supported, and a step is ContinuousMove then Stop"""
    OnvifStandIn.spaces = ("ContinuousZoomVelocitySpace",)
    OnvifStandIn.reports_position = False
    monkeypatch.setattr("app.common.camera.onvif_client.ZOOM_PULSE", 0.01)
    client = OnvifClient(camera["onvif_url"])
    assert client.zoom() == {"supported": True, "position": None}
    OnvifStandIn.calls.clear()
    assert client.set_zoom("in") == {"supported": True, "position": None}
    moves = [(n, b) for n, b in OnvifStandIn.calls if n in ("AbsoluteMove", "RelativeMove", "ContinuousMove", "Stop")]
    assert [n for n, _ in moves] == ["ContinuousMove", "Stop"]
    assert '<tt:Zoom x="1.0"/>' in moves[0][1] and "<tptz:ProfileToken>main</tptz:ProfileToken>" in moves[0][1]


def relay_without_go2rtc() -> CameraRelay:
    relay = CameraRelay.__new__(CameraRelay)
    relay._zooms, relay._zoom_locks, relay._zoom_locks_lock = {}, {}, threading.Lock()
    return relay


def moves():
    """(speed, seconds) of each ContinuousMove, seconds from the sleep before its Stop"""
    found, started = [], None
    for name, body in OnvifStandIn.calls:
        if name == "sleep":
            started = body
        elif name == "ContinuousMove":
            found.append([float(body.split('<tt:Zoom x="')[1].split('"')[0]), None])
        elif name == "Stop" and found:
            found[-1][1] = started
    return [tuple(f) for f in found]


@pytest.fixture
def p437(camera, monkeypatch):
    """a Reolink P437: only continuous zoom, no position in GetStatus. sleeps are recorded, not waited"""
    OnvifStandIn.spaces = ("ContinuousZoomVelocitySpace",)
    OnvifStandIn.reports_position = False
    monkeypatch.setattr("app.common.camera.onvif_client.time.sleep", lambda seconds: OnvifStandIn.calls.append(("sleep", seconds)))
    monkeypatch.setattr("app.common.camera.onvif_client.ZOOM_TRAVEL", 7.0)
    return camera


def test_an_absolute_zoom_camera_goes_to_the_position(camera):
    assert OnvifClient(camera["onvif_url"]).set_zoom(position=0.75) == {"supported": True, "position": 0.75}
    assert "AbsoluteMove" in names() and "ContinuousMove" not in names()


def test_a_continuous_zoom_goes_to_a_position_from_where_it_was_left(p437):
    client = OnvifClient(p437["onvif_url"])
    assert client.set_zoom(position=0.5, estimated=0.2) == {"supported": True, "position": 0.5}
    assert moves() == [(1.0, pytest.approx(0.3 * 7.0))]
    OnvifStandIn.calls.clear()
    assert client.set_zoom(position=0.1, estimated=0.5) == {"supported": True, "position": 0.1}
    assert moves() == [(-1.0, pytest.approx(0.4 * 7.0))]
    OnvifStandIn.calls.clear()
    assert client.set_zoom(position=0.1, estimated=0.1) == {"supported": True, "position": 0.1}
    assert moves() == []                                        # already there


def test_a_continuous_zoom_of_unknown_position_goes_wide_first(p437):
    assert OnvifClient(p437["onvif_url"]).set_zoom(position=0.4) == {"supported": True, "position": 0.4}
    assert moves() == [(-1.0, 7.0), (1.0, pytest.approx(0.4 * 7.0))]


def test_a_continuous_zoom_reaches_its_ends_whatever_the_start(p437):
    client = OnvifClient(p437["onvif_url"])
    assert client.set_zoom(position=0.0) == {"supported": True, "position": 0.0}
    assert moves() == [(-1.0, 7.0)]
    OnvifStandIn.calls.clear()
    assert client.set_zoom(position=1.0, estimated=0.3) == {"supported": True, "position": 1.0}
    assert moves() == [(1.0, 7.0)]


def test_the_relay_remembers_where_it_left_a_continuous_zoom(p437):
    relay = relay_without_go2rtc()
    assert relay.zoom(p437, "viewer", "pw") == {"supported": True, "position": None}    # not moved yet: unknown
    assert relay.zoom(p437, "viewer", "pw", position=0.0) == {"supported": True, "position": 0.0}
    assert relay.zoom(p437, "viewer", "pw") == {"supported": True, "position": 0.0}
    OnvifStandIn.calls.clear()
    assert relay.zoom(p437, "viewer", "pw", position=0.5) == {"supported": True, "position": 0.5}
    assert moves() == [(1.0, pytest.approx(0.5 * 7.0))]                                  # from 0.0, not wide first
    assert relay.zoom(p437, "viewer", "pw") == {"supported": True, "position": 0.5}


def test_the_relay_zooms_with_the_cameras_login(camera):
    relay = relay_without_go2rtc()
    assert relay.zoom(camera, "viewer", "pw") == {"supported": True, "position": 0.3}
    assert relay.zoom(camera, "viewer", "pw", "in") == {"supported": True, "position": 0.4}
    assert relay.zoom({"host": "127.0.0.1"}) is None        # no ONVIF
    assert any("UsernameToken" in body for _, body in OnvifStandIn.calls)
