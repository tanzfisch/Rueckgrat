"""#339 MatrixWatcher: tells the companion contacts at once when a new Matrix message from somebody else arrives in a
room of the hub's Matrix account. like CameraBroker._notify for the camera events: every companion gets a calendar row
(kind db.MATRIX_KIND, note the message as JSON: room, sender, text, event_id, IncomingJob) and CompanionScheduler.wake()
makes them run now. only companions: contacts that are no companions keep the matrix tool and are never woken.
the first sync (timeout 0) only notes next_batch, so earlier messages never wake anybody; then long polls
(since=next_batch). messages of the hub's own user are ignored, every event_id is told once"""
import json
import threading
from collections import deque
from typing import Callable, Optional

from . import clock
from .matrix_client import MatrixClient, MatrixError

from app.common import get_logger
logger = get_logger()

SYNC_TIMEOUT_MS = 25000
IDLE_SECONDS = 30           # between checks while Matrix is off or no contact is a companion
RETRY_SECONDS = 15
MAX_BACKOFF_SECONDS = 600
TEXT_CHARS = 1000
SEEN_EVENTS = 2000


class MatrixWatcher:
    def __init__(self, db, wake: Optional[Callable[[], None]] = None, client: Optional[MatrixClient] = None):
        self._db = db
        self._wake = wake
        self._client = client if client is not None else MatrixClient()
        self._since = ""
        self._me = ""
        self._seen: set[str] = set()
        self._seen_order: deque = deque()
        self._rooms: dict[str, str] = {}     # room_id -> name
        self._failures = 0
        self._last_error = ""
        self._stopped = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def set_wake(self, wake) -> None:
        """called when the companions got a Matrix message to hear of (CompanionScheduler.wake)"""
        self._wake = wake

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="matrix-watcher", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stopped.set()

    def active(self) -> bool:
        return self._client.settings().configured() and bool(self._db.companions())

    def _run(self) -> None:
        while not self._stopped.is_set():
            wait = 0.0
            try:
                wait = self.step()
            except Exception as e:
                logger.error(f"matrix watcher failed: {e!r}")
                wait = RETRY_SECONDS
            if wait:
                self._stopped.wait(wait)

    def step(self) -> float:
        """one sync: seconds to wait before the next one (0: right away)"""
        if not self.active():
            self._since = ""        # starts over with a new first sync, earlier messages are not replayed
            return IDLE_SECONDS
        try:
            if not self._since:
                data = self._client.sync(timeout_ms=0)
                self._me = self._client.whoami()
                self._remember_rooms(data)
                self._since = str(data.get("next_batch") or "")
                self._recovered()
                return 0.0 if self._since else RETRY_SECONDS
            data = self._client.sync(self._since, SYNC_TIMEOUT_MS)
            self._recovered()
        except Exception as e:
            return self._failed(e)
        self._remember_rooms(data)
        told = self._tell(self._messages(data))
        self._since = str(data.get("next_batch") or self._since)
        if told and self._wake is not None:
            self._wake()
        return 0.0

    def _failed(self, error: Exception) -> float:
        self._failures += 1
        text = str(error) if isinstance(error, MatrixError) else repr(error)
        if text != self._last_error:
            logger.info(f"matrix watcher: {text}")
            self._last_error = text
        return min(MAX_BACKOFF_SECONDS, RETRY_SECONDS * 2 ** min(self._failures - 1, 10))

    def _recovered(self) -> None:
        if self._failures:
            logger.info("matrix watcher: the homeserver answers again")
        self._failures = 0
        self._last_error = ""

    def _remember_rooms(self, data: dict) -> None:
        for room_id, room in ((data.get("rooms") or {}).get("join") or {}).items():
            room = room or {}
            events = list((room.get("state") or {}).get("events") or []) + list((room.get("timeline") or {}).get("events") or [])
            for event in events:
                if isinstance(event, dict) and event.get("type") == "m.room.name":
                    name = str((event.get("content") or {}).get("name") or "")
                    if name:
                        self._rooms[room_id] = name

    def _messages(self, data: dict) -> list[dict]:
        """the new m.room.message events of other users, not seen before"""
        messages = []
        for room_id, room in ((data.get("rooms") or {}).get("join") or {}).items():
            for event in ((room or {}).get("timeline") or {}).get("events") or []:
                if not isinstance(event, dict) or event.get("type") != "m.room.message":
                    continue
                sender = str(event.get("sender") or "")
                event_id = str(event.get("event_id") or "")
                if not sender or sender == self._me or (event_id and event_id in self._seen):
                    continue
                content = event.get("content") or {}
                body = content.get("body")
                if not isinstance(body, str) or not body.strip():
                    continue
                if event_id:
                    self._seen.add(event_id)
                    self._seen_order.append(event_id)
                    if len(self._seen_order) > SEEN_EVENTS:
                        self._seen.discard(self._seen_order.popleft())
                if not self._client.settings().is_allowed_user(sender):
                    self._db.record_blocked_sender(
                        "matrix", sender.lower(), context=self._rooms.get(room_id, room_id), contact_id=None
                    )
                    logger.info(f"matrix watcher: blocked message from non-whitelisted sender {sender} in {room_id}")
                    continue
                messages.append({"event_id": event_id, "room_id": room_id, "room": self._rooms.get(room_id, room_id),
                                 "sender": sender, "text": body.strip()[:TEXT_CHARS],
                                 "msgtype": str(content.get("msgtype") or "")})
        return messages

    def _tell(self, messages: list[dict]) -> int:
        if not messages:
            return 0
        companions = self._db.companions()
        for message in messages:
            note = json.dumps(message, ensure_ascii=False)
            for companion in companions:
                self._db.add_companion_row(companion["id"], clock.to_db(clock.now()), self._db.MATRIX_KIND, note)
            logger.info(f"matrix watcher: new message in {message['room_id']} for {len(companions)} companion(s)")
        return len(messages) if companions else 0
