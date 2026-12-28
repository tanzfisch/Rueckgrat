import threading
import time

from app.common import get_logger
from app.tasks import AssistantImageTask
from app.utils import ImageType

logger = get_logger()


class ProfileImageRefresh:
    """a contact without any profile image shows the client's fallback silhouette (#283). if it was made while image
    generation was not available, nothing made its profile image later. when the user fetches its contacts
    (GET /contacts, GET /contact/{id}) and image generation is online now, the missing profile images are made in the
    background with the same job a saved contact uses (PATCH /contacts/{id}), so the next fetch shows them.
    a contact that has a profile image row (generated, uploaded or picked, also one still rendering or lost) is left alone"""

    COOLDOWN_SECONDS = 600      # after a try that left the contact without a profile image, no new try before this

    def __init__(self, db, infrastructure, task_queue, image_dir: str = "/hub/images"):
        self._db = db
        self._infrastructure = infrastructure
        self._task_queue = task_queue
        self._image_dir = image_dir
        self._lock = threading.Lock()
        self._in_flight: set[int] = set()
        self._last_try: dict[int, float] = {}

    def refresh_missing(self, user_id: int, contact_ids: list[int]) -> list[int]:
        """queues the profile image of each contact that has none, if image generation is online. returns the queued ids.
        never blocks on image generation"""
        if not contact_ids or self._infrastructure is None or not self._infrastructure.available("image"):
            return []
        queued = []
        for contact_id in contact_ids:
            if self._claim(contact_id):
                job = self._profile_image_job(user_id, contact_id)
                if job is None or not self._uses_fallback(contact_id) or self._has_profile_image_row(contact_id):
                    self._release(contact_id, tried=False)
                    continue
                job.add_done_callback(lambda done, cid=contact_id: self._finished(cid))
                self._task_queue.add(job)
                queued.append(contact_id)
        return queued

    def _claim(self, contact_id: int) -> bool:
        """True if no job for this contact is running and its last try is longer ago than the cooldown"""
        with self._lock:
            if contact_id in self._in_flight:
                return False
            last = self._last_try.get(contact_id)
            if last is not None and time.monotonic() - last < self.COOLDOWN_SECONDS:
                return False
            self._in_flight.add(contact_id)
            return True

    def _release(self, contact_id: int, tried: bool) -> None:
        with self._lock:
            self._in_flight.discard(contact_id)
            if tried:
                self._last_try[contact_id] = time.monotonic()
            else:
                self._last_try.pop(contact_id, None)

    def _finished(self, contact_id: int) -> None:
        # a contact that got its image is not tried again anyway, one that did not waits for the cooldown
        self._release(contact_id, tried=self._uses_fallback(contact_id))

    def _uses_fallback(self, contact_id: int) -> bool:
        """the contact has no finished profile image"""
        return not self._db.get_current_profile_image_key(contact_id, self._image_dir)

    def _has_profile_image_row(self, contact_id: int) -> bool:
        return bool(self._db.get_contact_images(contact_id, "profile"))

    def _profile_image_job(self, user_id: int, contact_id: int) -> AssistantImageTask | None:
        """the profile image job of the contact, None if its data can't make one yet (e.g. a new contact not filled in)"""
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
        try:
            job.build_request()
        except Exception:
            return None
        return _MissingProfileImageJob(job)


class _MissingProfileImageJob(AssistantImageTask):
    """runs a profile image job only while the contact still has no profile image: one uploaded or picked while the
    job waited in the queue is kept"""

    def __init__(self, job: AssistantImageTask):
        super().__init__(
            user_id = job.get_user_id(),
            contact_id = job.contact_id,
            db = job.db,
            infrastructure = job.infrastructure,
            image_type = job.image_type,
            store_image_as = job.store_image_as,
            width = job.width,
            height = job.height,
        )

    def execute(self) -> None:
        if self.db.get_contact_images(self.contact_id, "profile"):
            return
        logger.info(f"contact {self.contact_id} has no profile image, generating it")
        super().execute()
