import io
import threading
import wave

from rueckgrat_client.common import get_logger
logger = get_logger()


class ClipAudioPlayer:
    """#301 the sound of a camera event's clip (the hub's WAV, 16 bit mono, beginning at the event's audio_at) played
    along with the clip: play(at) plays the sound of that moment on, stop() silences it. it plays on this process's
    speakers with sounddevice (a RawOutputStream, as AudioStreamer records with a RawInputStream). no output device or
    a WAV it can't read: silence, the clip plays on without it"""

    BLOCK = 1024            # samples handed to the output at a time

    def __init__(self, wav: bytes, begins_at: float, stream=None):
        """stream(samplerate, channels, dtype, blocksize, callback): makes the output stream (tests), else sounddevice's"""
        self._begins_at = begins_at
        self._rate, self._pcm = self._read(wav)
        self._make_stream = stream
        self._stream = None
        self._position = 0                  # the byte of the PCM played next
        self._lock = threading.Lock()       # the output's thread takes the PCM

    @staticmethod
    def _read(wav: bytes) -> tuple[int, bytes]:
        """(sample rate, 16 bit mono PCM) of the WAV, (0, b"") if it is none"""
        try:
            with wave.open(io.BytesIO(wav)) as data:
                if data.getnchannels() != 1 or data.getsampwidth() != 2:
                    return 0, b""
                return data.getframerate(), data.readframes(data.getnframes())
        except (wave.Error, EOFError) as e:
            logger.warning(f"the sound of a clip can't be read: {e!r}")
            return 0, b""

    def has_sound(self) -> bool:
        return self._rate > 0 and bool(self._pcm)

    def is_playing(self) -> bool:
        return self._stream is not None

    def position(self) -> float:
        """the time of the sound played next"""
        return self._begins_at + self._position / 2 / max(1, self._rate)

    def play(self, at: float) -> bool:
        """the sound from the moment at on (a frame's time), False when there is none then or no output"""
        self.stop()
        start = max(0, int((at - self._begins_at) * self._rate)) * 2
        if not self.has_sound() or start >= len(self._pcm):
            return False
        with self._lock:
            self._position = start
        try:
            self._stream = self._open()
            self._stream.start()
            return True
        except Exception as e:
            logger.warning(f"the sound of a clip is not played: {e!r}")
            self._stream = None
            return False

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as e:
                logger.debug(f"the sound of a clip did not stop cleanly: {e!r}")

    def _open(self):
        make = self._make_stream
        if make is None:
            import sounddevice as sd
            make = sd.RawOutputStream
        return make(samplerate=self._rate, channels=1, dtype="int16", blocksize=self.BLOCK, callback=self._fill)

    def fill(self, size: int) -> bytes:
        """the next size bytes of the sound, silence after its end"""
        with self._lock:
            chunk = self._pcm[self._position:self._position + size]
            self._position += len(chunk)
        return chunk + bytes(size - len(chunk))

    def _fill(self, out, frames, time_info, status) -> None:
        out[:] = self.fill(len(out))
