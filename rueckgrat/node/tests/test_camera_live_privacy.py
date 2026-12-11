"""#273 the privacy zones (ignore zones for all with mask_snapshot) are black in the live feed too: the live stills
(snapshot) and the live stream (MP4, re-encoded by ffmpeg with the zones painted black). no camera: go2rtc is a loopback
stand-in, the stream test runs go2rtc and ffmpeg with a generated video where both are there"""
import http.server
import io
import os
import shutil
import socket
import subprocess
import threading
import time

import pytest
import requests
from PIL import Image

from app.utils.ignore_zones import IgnoreZones
from app.utils.masked_live_stream import MaskedLiveStream

PRIVACY = {"name": "window", "box": [0.1, 0.1, 0.4, 0.4], "scope": "all", "mask_snapshot": True}
IGNORE_ONLY = {"name": "road", "box": [0.5, 0.5, 0.9, 0.9], "scope": "all", "mask_snapshot": False}
MOTION_ONLY = {"name": "fire", "box": [0.5, 0.5, 0.9, 0.9], "scope": "motion", "mask_snapshot": True}


def jpeg(color=(200, 200, 200)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (320, 180), color).save(out, "JPEG", quality=90)
    return out.getvalue()


def pixel(data: bytes, x: int, y: int) -> tuple:
    return Image.open(io.BytesIO(data)).convert("RGB").getpixel((x, y))


class Go2rtcStandIn(http.server.BaseHTTPRequestHandler):
    streams = {"cam7_main": {}, "cam7_sub": {}}
    mp4 = []

    def do_GET(self):
        if self.path.startswith("/api/streams"):
            body, kind = __import__("json").dumps(self.streams).encode(), "application/json"
        elif self.path.startswith("/api/frame.jpeg"):
            body, kind = jpeg(), "image/jpeg"
        elif self.path.startswith("/api/stream.mp4"):
            self.mp4.append(self.path)
            body, kind = b"unmasked mp4", "video/mp4"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class StandInProcess:
    def __init__(self, port):
        self._port = port

    def api_url(self):
        return f"http://127.0.0.1:{self._port}"

    def rtsp_url(self, name):
        return f"rtsp://127.0.0.1:8554/{name}?video"

    def running(self):
        return True

    def start(self):
        return True

    def stop(self):
        pass


class NoDetector:
    def sync(self, *args, **kwargs):
        pass

    def stop(self):
        pass


@pytest.fixture
def relay():
    from app.utils.camera_relay import CameraRelay
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Go2rtcStandIn)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Go2rtcStandIn.mp4 = []
    relay = CameraRelay(process=StandInProcess(server.server_address[1]), detector=NoDetector())
    relay._relay.sync = lambda sources: True
    yield relay
    relay.stop()
    server.shutdown()


def sync(relay, zones, name="cam7"):
    relay.sync([{"name": name, "streams": {"main": "rtsp://a/1", "sub": "rtsp://a/2"},
                 "detection": {"zones": zones}}])


def test_privacy_zones_are_ffmpeg_drawboxes_and_other_zones_are_not():
    zones = IgnoreZones([PRIVACY, IGNORE_ONLY, MOTION_ONLY])
    assert zones.privacy_boxes() == [[0.1, 0.1, 0.4, 0.4]]
    assert zones.ffmpeg_drawboxes() == "drawbox=x=iw*0.100000:y=ih*0.100000:w=iw*0.300000:h=ih*0.300000:color=black:t=fill"
    assert IgnoreZones([IGNORE_ONLY, MOTION_ONLY]).ffmpeg_drawboxes() == ""
    command = MaskedLiveStream("rtsp://127.0.0.1:8554/cam7_sub?video&audio", zones).command()
    assert command[command.index("-vf") + 1] == zones.ffmpeg_drawboxes()
    assert "rtsp://127.0.0.1:8554/cam7_sub?video&audio" in command and "pipe:1" in command


def test_the_live_stills_have_the_privacy_zones_black(relay):
    sync(relay, [PRIVACY, IGNORE_ONLY])
    image = relay.snapshot("cam7")
    assert max(pixel(image, 80, 45)) < 12                 # in the privacy zone
    assert min(pixel(image, 220, 130)) > 180              # an ignore zone that is no privacy zone stays
    assert min(pixel(image, 300, 20)) > 180
    sync(relay, [IGNORE_ONLY])
    assert relay.snapshot("cam7") == jpeg()               # without a privacy zone the same bytes


def test_the_live_stream_of_a_camera_with_privacy_zones_is_masked_by_ffmpeg(relay, monkeypatch):
    started = []
    monkeypatch.setattr(MaskedLiveStream, "start", lambda self: started.append(self) or True)
    sync(relay, [IGNORE_ONLY])
    plain = relay.live_stream("cam7", "sub")
    assert b"".join(plain.iter_content(1024)) == b"unmasked mp4" and Go2rtcStandIn.mp4 == ["/api/stream.mp4?src=cam7_sub"]
    relay.close_live_stream("cam7", plain)

    sync(relay, [PRIVACY])
    masked = relay.live_stream("cam7", "sub")
    assert isinstance(masked, MaskedLiveStream) and started == [masked]
    assert masked.command()[masked.command().index("-i") + 1] == "rtsp://127.0.0.1:8554/cam7_sub?video&audio"
    assert len(Go2rtcStandIn.mp4) == 1                    # go2rtc's unmasked MP4 is not asked for
    relay.close_live_stream("cam7", masked)
    assert relay.live_stream("cam9", "sub") is None


def test_a_masked_live_stream_that_cannot_start_is_no_unmasked_stream(relay, monkeypatch):
    monkeypatch.setattr(MaskedLiveStream, "start", lambda self: False)
    sync(relay, [PRIVACY])
    assert relay.live_stream("cam7", "sub") is False and Go2rtcStandIn.mp4 == []


class Closable:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def test_changed_privacy_zones_close_the_open_live_streams_of_that_camera(relay):
    sync(relay, [])
    old, other = Closable(), Closable()
    relay._live = {"cam7": {old}, "cam8": {other}}
    sync(relay, [IGNORE_ONLY])
    assert not old.closed                                # a zone that is no privacy zone changes nothing in the picture
    sync(relay, [PRIVACY])
    assert old.closed and not other.closed
    moved = Closable()
    relay._live = {"cam7": {moved}}
    sync(relay, [dict(PRIVACY, box=[0.2, 0.2, 0.5, 0.5])])
    assert moved.closed


# ---------------------------------------------------------------- the real thing: go2rtc, ffmpeg, a generated video
GO2RTC = shutil.which("go2rtc") or os.getenv("GO2RTC_BIN")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(GO2RTC is None or shutil.which("ffmpeg") is None, reason="needs go2rtc and ffmpeg")
def test_ffmpeg_paints_the_privacy_zones_black_in_the_live_mp4(tmp_path):
    from app.common.camera.relay import Go2rtcProcess
    video = tmp_path / "test.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=white:size=320x180:rate=15",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "30", "-c:v", "libx264", "-preset", "ultrafast", "-g", "15",
                    "-c:a", "aac", str(video)], check=True)
    process = Go2rtcProcess(GO2RTC, free_port())
    process.RTSP_PORT = free_port()
    # the config uses the class port: give this process its own
    original = Go2rtcProcess.config
    process.config = lambda: original(process).replace(":8554", f":{process.RTSP_PORT}")
    assert process.start()
    try:
        api = process.api_url()
        requests.put(f"{api}/api/streams", params=[("name", "cam7_sub"), ("src", f"ffmpeg:{video}#video=copy#audio=copy")])
        source = process.rtsp_url("cam7_sub").replace("?video", "?video&audio").replace(":8554/", f":{process.RTSP_PORT}/")
        stream = MaskedLiveStream(source, IgnoreZones([PRIVACY]))
        assert stream.start()
        data, deadline = b"", time.monotonic() + 8
        for chunk in stream.chunks():
            data += chunk
            if len(data) > 60000 or time.monotonic() > deadline:
                break
        stream.close()
    finally:
        process.stop()
    out = tmp_path / "masked.mp4"
    out.write_bytes(data)
    png = tmp_path / "masked.png"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(out), "-frames:v", "1", str(png)], check=True)
    image = Image.open(png).convert("RGB")
    assert max(image.getpixel((80, 45))) < 12             # the privacy zone
    assert min(image.getpixel((220, 130))) > 230          # the rest stays
    codecs = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(out)],
                            capture_output=True, text=True).stdout.split()
    assert "h264" in codecs and "aac" in codecs
