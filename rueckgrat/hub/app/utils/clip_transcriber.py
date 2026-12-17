import io
import queue
import threading
import wave

from app.common import get_logger
logger = get_logger()


class ClipTranscriber:
    """#301 what was said in the sound of a camera event's clip: once the clip's sound (16 kHz mono WAV) is stored, it
    goes on a queue, a thread of its own sends it to the speech to text node (faster-whisper, the stt the chat's voice
    input uses, Infrastructure.stt) with the voice detection on, so a clip without speech gives nothing, and keeps the
    text with the event (ChatDB.set_camera_event_transcript). one at a time, so the clips never hold up the stt node;
    without an stt node nothing is transcribed"""

    MAX_CHARS = 1000        # a long clip's text is cut here
    LANGUAGE = ""           # whisper detects the language

    def __init__(self, db, infrastructure, on_done=None):
        """on_done(event_id): #301 called once the clip's sound was transcribed, also when it failed or gave nothing"""
        self._db = db
        self._infrastructure = infrastructure
        self._on_done = on_done
        self._queue: "queue.Queue[tuple[int, bytes]]" = queue.Queue()
        self._thread: threading.Thread | None = None

    def add(self, event_id: int, wav: bytes) -> bool:
        """the event's clip sound, to be transcribed. False: it is not (no speech to text node), nothing is transcribed"""
        if not wav or not self._infrastructure.available("stt"):
            return False
        self._queue.put((event_id, wav))
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="clip-transcripts", daemon=True)
            self._thread.start()
        return True

    def available(self) -> bool:
        """a speech to text node is there"""
        return self._infrastructure.available("stt")

    def waiting(self) -> int:
        return self._queue.qsize()

    def transcribe_next(self) -> bool:
        """transcribes the oldest waiting clip (the thread does this; tests too). False: none waiting"""
        try:
            event_id, wav = self._queue.get_nowait()
        except queue.Empty:
            return False
        self._transcribe_one(event_id, wav)
        return True

    def _transcribe_one(self, event_id: int, wav: bytes) -> None:
        try:
            text = self.transcribe(wav)
            if text and self._db.get_camera_event_frames(event_id):      # not deleted or kept without pictures meanwhile
                self._db.set_camera_event_transcript(event_id, text)
        except Exception as e:
            logger.error(f"transcribing the sound of camera event {event_id} failed: {e!r}")
        if self._on_done is not None:
            try:
                self._on_done(event_id)
            except Exception as e:
                logger.error(f"after transcribing the sound of camera event {event_id}: {e!r}")

    def transcribe(self, wav: bytes) -> str:
        """the speech in the WAV, "" without"""
        pcm = self.pcm(wav)
        text = self._infrastructure.stt(pcm, "final", self.LANGUAGE, vad=True) if pcm else None
        return " ".join((text or "").split())[:self.MAX_CHARS]

    @classmethod
    def pcm(cls, wav: bytes) -> bytes:
        """the 16 bit mono samples of the WAV, b"" if it is none"""
        return cls.wav_pcm(wav)[1]

    @staticmethod
    def wav_pcm(wav: bytes) -> tuple[int, bytes]:
        """(sample rate, 16 bit mono samples) of the WAV, (0, b"") if it is none"""
        try:
            with wave.open(io.BytesIO(wav)) as data:
                if data.getsampwidth() != 2 or data.getnchannels() != 1:
                    return 0, b""
                return data.getframerate(), data.readframes(data.getnframes())
        except (wave.Error, EOFError):
            return 0, b""

    def _run(self) -> None:
        while True:
            self._transcribe_one(*self._queue.get())    # something waits
            while self.transcribe_next():
                pass
