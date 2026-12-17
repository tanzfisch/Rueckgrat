import base64
import io
import wave


class ClipAudio:
    """#301 the sound of an event's clip: the camera's audio as the AudioGrabber reads it (RATE mono 16 bit PCM) in
    pieces, each with when its first sample was heard. joined they are one WAV from the first piece on, a gap of more
    than GAP_SECONDS (ffmpeg started again) filled with silence, so the sound stays in step with the clip's frames.
    a camera without a microphone gives no pieces: no sound"""

    RATE = 16000            # AudioGrabber.RATE
    GAP_SECONDS = 0.25

    def __init__(self):
        self._pieces: list[tuple[float, bytes]] = []

    @classmethod
    def piece_seconds(cls, pcm: bytes) -> float:
        """how long a piece of PCM sounds"""
        return len(pcm) / 2 / cls.RATE

    def add(self, pcm: bytes, at: float) -> None:
        """a piece heard from at on"""
        if pcm:
            self._pieces.append((at, bytes(pcm)))

    def seed(self, recent: list[tuple[float, bytes]], since: float, until: float) -> None:
        """the pieces of recent [(heard from, pcm)] that sound between since and until"""
        self._pieces = [(t, pcm) for t, pcm in recent if pcm and t + self.piece_seconds(pcm) > since and t <= until]

    def seconds(self) -> float:
        """how long all pieces sound together"""
        return sum(self.piece_seconds(pcm) for _, pcm in self._pieces)

    def trim(self, until: float) -> None:
        """no pieces heard after until"""
        self._pieces = [(t, pcm) for t, pcm in self._pieces if t <= until]

    def joined(self) -> tuple[float, bytes] | None:
        """(when it begins, the PCM of all pieces one after the other, gaps as silence), None without sound"""
        if not self._pieces:
            return None
        start, out = self._pieces[0][0], bytearray()
        for at, pcm in self._pieces:
            gap = at - (start + len(out) / 2 / self.RATE)
            if gap > self.GAP_SECONDS:
                out += bytes(int(gap * self.RATE) * 2)
            out += pcm
        return start, bytes(out)

    def to_dict(self) -> dict | None:
        """as the hub gets it with the clip: {"at": when it begins, "wav": base64 WAV}, None without sound"""
        joined = self.joined()
        if joined is None:
            return None
        at, pcm = joined
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.RATE)
            wav.writeframes(pcm)
        return {"at": at, "wav": base64.b64encode(out.getvalue()).decode()}
