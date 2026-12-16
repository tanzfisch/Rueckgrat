import hashlib
import io
import json
import wave
from pathlib import Path

from fastapi import HTTPException

from app.common import get_logger
from app.utils.db import ChatDB

logger = get_logger()


class Voices:
    """the voices of the users: uploads and the predefined voices from characters/voices (mounted read only, see compose.yml),
    stored as /hub/voices/<uuid>.wav. used by the hub's voice routes and by the default contact of a new user"""

    PREDEFINED_VOICES_DIR = Path("/hub/characters/voices")

    def __init__(self, db: ChatDB):
        self._db = db

    def store(self, user_id: int, data: bytes, predefined_id: str = "") -> str:
        """
        validates wav bytes and saves them as /hub/voices/<uuid>.wav, returns the uuid.
        predefined_id is the voices.json id for a predefined voice, "" for an upload.
        raises HTTPException if the data is not usable
        """
        try:
            with wave.open(io.BytesIO(data), "rb") as w:
                frames, sample_rate = w.getnframes(), w.getframerate()
                if w.getnchannels() < 1 or frames <= 0 or sample_rate <= 0:
                    raise ValueError("no audio")
                duration = frames / sample_rate
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"not a valid wav file: {e}")

        # same file from the same origin again for this user -> reuse the stored voice
        content_hash = hashlib.sha256(data).hexdigest()
        existing_id = self._db.find_voice_by_hash(user_id, content_hash, predefined_id)
        if existing_id and (ChatDB.VOICES_DIR / f"{existing_id}.wav").exists():
            logger.debug(f"reusing voice {existing_id} for user {user_id} (same content hash)")
            return existing_id

        voice_id = self._db.add_voice(user_id, sample_rate, duration, content_hash=content_hash, predefined_id=predefined_id)
        if voice_id is None:
            raise HTTPException(status_code=500, detail="failed to store voice")

        path = ChatDB.VOICES_DIR / f"{voice_id}.wav"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except Exception as e:
            logger.error(f"failed writing voice file {path}: {e}")
            self._db.remove_voice(voice_id)
            raise HTTPException(status_code=500, detail="failed to store voice")

        logger.debug(f"stored voice {voice_id} for user {user_id} ({duration:.1f}s, {sample_rate} Hz)")
        return voice_id

    def load_predefined(self) -> list:
        """entries of voices.json, empty list if the folder is not mounted"""
        path = self.PREDEFINED_VOICES_DIR / "voices.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"no predefined voices ({path}): {e}")
            return []

    def read_predefined(self, predefined_id: str) -> bytes:
        """wav bytes of a predefined voice, raises 404 for an unknown id"""
        entry = next((v for v in self.load_predefined() if v["id"] == predefined_id), None)
        if entry is None:
            raise HTTPException(status_code=404, detail="voice not found")

        path = self.PREDEFINED_VOICES_DIR / entry["file"]
        try:
            return path.read_bytes()
        except Exception as e:
            logger.error(f"failed reading predefined voice {path}: {e}")
            raise HTTPException(status_code=500, detail="failed to read voice")

    def resolve(self, user_id: int, value: str) -> str:
        """
        turns a voice_id from a contact (e.g. a character file) into the uuid of one of the user's voices, "" if none.
        order: voices.json id (stored for the user on first use, reused after), then the user's own voice uuid,
        then the sha256 content hash of one of the user's voices. a voice of another user never matches
        """
        if not value:
            return ""
        if any(v["id"] == value for v in self.load_predefined()):
            try:
                return self.store(user_id, self.read_predefined(value), value)
            except HTTPException as e:
                logger.warning(f"failed storing predefined voice {value} for user {user_id}: {e.detail}")
                return ""
        voice_id = self._db.find_user_voice(user_id, value)
        if voice_id:
            return voice_id
        logger.warning(f"unknown voice {value} for user {user_id}, using no voice")
        return ""
