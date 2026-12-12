import queue
import secrets
import time


class TalkSession:
    """#273 push-to-talk audio for one camera on its way through the node: the hub's upload puts it in (feed, as the app
    records it), go2rtc's ffmpeg takes it out (chunks, over loopback http) for the camera's speaker. raw PCM as
    Go2rtcProcess.TALK_INPUT reads it. it ends with close() (the upload ended) or IDLE_SECONDS without audio; while
    nobody takes it out, what does not fit (MAX_CHUNKS) is dropped, a talk is live or nothing"""

    IDLE_SECONDS = 5
    POLL_SECONDS = 0.2
    MAX_CHUNKS = 500

    def __init__(self, stream: str):
        self._stream = stream
        self._token = secrets.token_urlsafe(24)
        self._chunks: queue.Queue = queue.Queue(self.MAX_CHUNKS)
        self._closed = False

    def token(self) -> str:
        """what names the session in the node's urls, only the hub and go2rtc know it"""
        return self._token

    def stream(self) -> str:
        """go2rtc's stream the audio goes to"""
        return self._stream

    def feed(self, chunk: bytes) -> None:
        if self._closed or not chunk:
            return
        try:
            self._chunks.put_nowait(chunk)
        except queue.Full:
            pass

    def close(self) -> None:
        """no more audio: chunks() ends once it has handed out what is in"""
        self._closed = True

    def closed(self) -> bool:
        return self._closed

    def chunks(self):
        """the audio as it comes in, until close() or IDLE_SECONDS without any. blocks (a StreamingResponse runs it in a thread)"""
        last = time.monotonic()
        while True:
            try:
                chunk = self._chunks.get(timeout=self.POLL_SECONDS)
            except queue.Empty:
                if self._closed or time.monotonic() - last > self.IDLE_SECONDS:
                    return
                continue
            last = time.monotonic()
            yield chunk
