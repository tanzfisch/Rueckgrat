import json
from pathlib import Path

from app.common import get_logger
from app.tasks import AssistantImageTask, TaskQueue
from app.utils import ImageType
from app.utils.contact_model import Contact
from app.utils.db import ChatDB
from app.utils.voices import Voices

logger = get_logger()


class DefaultContact:
    """the character every new user starts with (DEFAULT_CHARACTER from the characters folder, mounted read-only, see
    compose.yml). signup in main.py, the Hub Management Users page and the installer's default users all add it through this class"""

    CHARACTERS_DIR = Path("/hub/characters")
    DEFAULT_CHARACTER = "assistant.json"

    def __init__(self, db: ChatDB, infrastructure, task_queue: TaskQueue | None = None):
        """task_queue: the hub's queue, the profile image is queued there. None (the installer's default users, a separate process):
        the profile image is made here and waited for"""
        self._db = db
        self._infrastructure = infrastructure
        self._task_queue = task_queue

    def add_to(self, user_id: int) -> None:
        """imports DEFAULT_CHARACTER the way the client's import does and queues its profile image. the image file is
        named after the hash of its generation request, which only depends on the character, so all users share one file.
        #297 its companion switch (profile.companion_settings.companion, which Contact drops) starts the companion, like
        the client's import does with PUT /contacts/{id}/companion"""
        try:
            text = (self.CHARACTERS_DIR / self.DEFAULT_CHARACTER).read_text()
            character = Contact.model_validate_json(text)
            companion = json.loads(text).get("profile", {}).get("companion_settings", {}).get("companion") is True
        except Exception as e:
            logger.error(f"failed loading default character {self.DEFAULT_CHARACTER}: {repr(e)}")
            return

        voices = Voices(self._db)
        character.resolve_voice(lambda voice_id: voices.resolve(user_id, voice_id))
        contact_id = self._db.create_contact(user_id, character.identity.name)
        if contact_id > 0 and self._db.update_contact(user_id, contact_id, character):
            if companion:
                self._db.set_contact_companion(user_id, contact_id, True)
            job = AssistantImageTask(
                user_id = user_id,
                contact_id = contact_id,
                db = self._db,
                infrastructure = self._infrastructure,
                image_type = ImageType.UpperBody,
                store_image_as = "profile",
                width = 1024,
                height = 1024,
            )
            if self._task_queue is not None:
                self._task_queue.add(job)
            else:
                self._make_profile_image(job)

    def _make_profile_image(self, job: AssistantImageTask) -> None:
        """runs the profile image job on a queue of this process and waits for it"""
        queue = TaskQueue()
        try:
            queue.add(job)
            job.wait_for([job])
        finally:
            queue.stop()
