import base64
import hashlib
import os
import re
import socket
from urllib.parse import quote

from ..logger import get_logger
from .camera_credentials import CameraCredentials
logger = get_logger()


class RtspProbe:
    """asks an RTSP server what it is (OPTIONS) and whether a path is a stream (DESCRIBE), with Basic or Digest login.
    a DESCRIBE answer also tells the stream's video codec, and its size and sound if its SDP
    has them"""

    def __init__(self, host: str, port: int = 554, credentials: CameraCredentials | None = None, timeout: float = 3.0):
        self._host = host
        self._port = port or 554
        self._credentials = credentials or CameraCredentials()
        self._timeout = timeout
        self._cseq = 0

    def url(self, path: str) -> str:
        return f"rtsp://{self._host}:{self._port}{path}"

    def options(self) -> str | None:
        """the server's name ("" if it tells none) when it answers RTSP, None if it does not"""
        answer = self._request("OPTIONS", self.url("/"))
        return None if answer is None else answer[1].get("server", "")

    def describe(self, path: str) -> tuple[int, str]:
        """(the status, the video codec, e.g. "H264") of DESCRIBE path, (0, "") if there was no RTSP answer. a 401 is
        answered once with the credentials, if there are any"""
        status, body = self._describe(path)
        return status, self._sdp(body).get("codec", "") if status == 200 else ""

    def describe_stream(self, path: str) -> tuple[int, dict]:
        """like describe, but with what the stream's SDP tells: {"codec", "width", "height", "audio"} (the audio codec),
        each only if it is in it"""
        status, body = self._describe(path)
        return status, self._sdp(body) if status == 200 else {}

    def _describe(self, path: str) -> tuple[int, str]:
        """(the status, the SDP) of DESCRIBE path, (0, "") if there was no RTSP answer. a 401 is answered once with the
        credentials, if there are any"""
        url = self.url(path)
        answer = self._request("DESCRIBE", url, {"Accept": "application/sdp"})
        if answer and answer[0] == 401 and self._credentials.is_set():
            challenge = answer[1].get("www-authenticate", "")
            answer = self._request("DESCRIBE", url, {"Accept": "application/sdp",
                                                    "Authorization": self._authorization("DESCRIBE", url, challenge)})
        if answer is None:
            return 0, ""
        return answer[0], answer[2]

    @staticmethod
    def _sdp(body: str) -> dict:
        """what an SDP tells about a stream: its video codec, its size (a=framesize or a=x-dimensions, if it has one) and
        its audio codec (if it has sound)"""
        found = {}
        sections = re.split(r"(?m)^(?=m=)", body.replace(chr(13), ""))
        video = next((s for s in sections if s.startswith("m=video")), "")
        if video:
            match = re.search(r"a=rtpmap:\d+ ([A-Za-z0-9-]+)/", video)
            if match:
                found["codec"] = match.group(1).upper()
            size = (re.search(r"a=framesize:\d+ (\d+)-(\d+)", video)
                    or re.search(r"a=x-dimensions:\s*(\d+)\s*,\s*(\d+)", video))
            if size:
                found["width"], found["height"] = int(size.group(1)), int(size.group(2))
        audio = next((s for s in sections if s.startswith("m=audio")), "")
        if audio:
            match = re.search(r"a=rtpmap:\d+ ([A-Za-z0-9-]+)/", audio)
            found["audio"] = match.group(1).upper() if match else "yes"
        return found

    def _authorization(self, method: str, url: str, challenge: str) -> str:
        username, password = self._credentials.username(), self._credentials.password()
        if not challenge.lower().startswith("digest"):
            return "Basic " + base64.b64encode(f"{username}:{password}".encode()).decode()
        fields = dict(re.findall(r'(\w+)="?([^",]*)"?', challenge[6:]))
        md5 = lambda text: hashlib.md5(text.encode()).hexdigest()
        ha1, ha2 = md5(f"{username}:{fields.get('realm', '')}:{password}"), md5(f"{method}:{url}")
        nonce = fields.get("nonce", "")
        if "auth" in fields.get("qop", "").split(","):
            cnonce = os.urandom(8).hex()
            response = md5(f"{ha1}:{nonce}:00000001:{cnonce}:auth:{ha2}")
            extra = f', qop=auth, nc=00000001, cnonce="{cnonce}"'
        else:
            response, extra = md5(f"{ha1}:{nonce}:{ha2}"), ""
        return (f'Digest username="{username}", realm="{fields.get("realm", "")}", nonce="{nonce}", uri="{url}", '
                f'response="{response}"{extra}')

    def _request(self, method: str, url: str, headers: dict | None = None):
        """(status, lowercase headers, body) or None when the other side does not speak RTSP. never logs headers"""
        self._cseq += 1
        lines = [f"{method} {url} RTSP/1.0", f"CSeq: {self._cseq}", "User-Agent: Rueckgrat"]
        lines += [f"{key}: {value}" for key, value in (headers or {}).items()]
        try:
            with socket.create_connection((self._host, self._port), timeout=self._timeout) as sock:
                sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
                data = b""
                while b"\r\n\r\n" not in data and len(data) < 65536:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                head, _, body = data.partition(b"\r\n\r\n")
                status_line, *header_lines = head.decode("latin-1").split("\r\n")
                parts = status_line.split(" ", 2)
                if len(parts) < 2 or not parts[0].startswith("RTSP/"):
                    return None
                answer_headers = {}
                for line in header_lines:
                    key, _, value = line.partition(":")
                    answer_headers[key.strip().lower()] = value.strip()
                length = int(answer_headers.get("content-length", "0") or 0)
                while len(body) < length:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    body += chunk
                return int(parts[1]), answer_headers, body.decode("latin-1")
        except (OSError, ValueError) as e:
            logger.debug(f"rtsp {method} {self._host}:{self._port} failed: {e!r}")
            return None
