"""#338 EmailWatcher: tells a companion contact at once when a new email arrives in its own Proton Mail account
(contact_email_accounts, Proton Mail Bridge). like CameraBroker._notify for the camera events: the companion gets a
calendar row (kind db.EMAIL_KIND, note the email as JSON: sender, subject, uid, preview, IncomingJob) and
CompanionScheduler.wake() makes it run now. only companions: a contact that is no companion keeps its email tool and is
never woken. the first check of an account only notes its highest INBOX uid, so old mail never wakes anybody when the hub
starts; later only unseen messages with a higher uid count, each uid once"""
import json
import threading
import time
from typing import Callable, Optional

from . import clock
from .email_client import EmailClient, EmailError, HubEmailSettings, extract_email_address

from app.common import get_logger
logger = get_logger()

POLL_SECONDS = 30           # between two checks of the companions' inboxes
MAX_BACKOFF_SECONDS = 600   # an account that can not be checked (Bridge down, login refused) is tried less and less often
PREVIEW_CHARS = 300


class EmailWatcher:
    def __init__(self, db, wake: Optional[Callable[[], None]] = None, settings: Optional[HubEmailSettings] = None,
                 client_factory: Callable = EmailClient, poll_seconds: float = POLL_SECONDS):
        self._db = db
        self._wake = wake
        self._settings = settings if settings is not None else HubEmailSettings()
        self._client_factory = client_factory
        self._poll_seconds = poll_seconds
        self._marks: dict[int, dict] = {}     # contact_id -> {"address", "uidvalidity", "uid": highest uid seen, "told": uids told}
        self._failures: dict[int, dict] = {}  # contact_id -> {"count", "next": monotonic, "error"}
        self._stopped = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def set_wake(self, wake) -> None:
        """called when a companion got an email to hear of (CompanionScheduler.wake)"""
        self._wake = wake

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="email-watcher", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stopped.set()

    def _run(self) -> None:
        while not self._stopped.wait(self._poll_seconds):
            try:
                self.check()
            except Exception as e:
                logger.error(f"email watcher failed: {e!r}")

    def check(self, now: Optional[float] = None) -> int:
        """checks the inbox of every companion with an email account: how many emails the companions were told of"""
        now = time.monotonic() if now is None else now
        accounts = self._db.companion_email_accounts()
        watched = {row["contact_id"] for row in accounts}
        for contact_id in list(self._marks):
            if contact_id not in watched:       # no companion anymore or the account is gone: start over when it is back
                self._marks.pop(contact_id, None)
                self._failures.pop(contact_id, None)
        told = 0
        for row in accounts:
            contact_id = row["contact_id"]
            failure = self._failures.get(contact_id)
            if failure and now < failure["next"]:
                continue
            try:
                told += self._check_account(row)
                if failure:
                    logger.info(f"email watcher: the inbox of contact {contact_id} can be checked again")
                self._failures.pop(contact_id, None)
            except Exception as e:
                self._failed(contact_id, e, now)
        return told

    def _failed(self, contact_id: int, error: Exception, now: float) -> None:
        failure = self._failures.setdefault(contact_id, {"count": 0, "next": 0.0, "error": ""})
        failure["count"] += 1
        wait = min(MAX_BACKOFF_SECONDS, self._poll_seconds * 2 ** min(failure["count"], 10))
        failure["next"] = now + wait
        text = str(error) if isinstance(error, EmailError) else repr(error)
        if text != failure["error"]:        # logged once, not every retry
            logger.info(f"email watcher: can not check the inbox of contact {contact_id}: {text}")
            failure["error"] = text

    def _check_account(self, row: dict) -> int:
        contact_id = row["contact_id"]
        account = self._settings.build_contact_account(row)
        if account is None:
            return 0
        client = self._client_factory(account)
        mark = self._marks.get(contact_id)
        if mark is not None and mark["address"] != account.address():
            mark = None                     # another address: its mail is new to this contact, noted first
        if mark is None:
            inbox = client.inbox_arrivals()
            self._marks[contact_id] = {"address": account.address(), "uidvalidity": inbox["uidvalidity"],
                                       "uid": max(inbox["uids"], default=0), "told": set()}
            return 0
        inbox = client.inbox_arrivals(mark["uid"])
        if inbox["uidvalidity"] and mark["uidvalidity"] and inbox["uidvalidity"] != mark["uidvalidity"]:
            mark.update(uidvalidity=inbox["uidvalidity"], uid=max(inbox["uids"], default=0), told=set())
            return 0                        # the uids started over: note the new highest one
        fresh = [m for m in inbox["unseen"] if int(m["uid"]) > mark["uid"] and int(m["uid"]) not in mark["told"]]
        told = 0
        for message in sorted(fresh, key=lambda m: int(m["uid"])):
            uid = int(message["uid"])
            mark["told"].add(uid)
            if not self._db.is_companion(contact_id):
                break
            if not account.is_allowed_sender(message.get("from", "")):
                sender = extract_email_address(message.get("from", "")) or str(message.get("from", "")).strip().lower()
                if sender:
                    self._db.record_blocked_sender(
                        "email", sender, context=str(message.get("subject", "") or ""), contact_id=contact_id
                    )
                logger.info(f"email watcher: blocked email {uid} from non-whitelisted sender for companion {contact_id}")
                continue
            self._tell(contact_id, client, message)
            told += 1
        mark["uid"] = max([mark["uid"], *inbox["uids"]])
        mark["told"] = {uid for uid in mark["told"] if uid > mark["uid"] - 1000}
        if told and self._wake is not None:
            self._wake()
        return told

    def _tell(self, contact_id: int, client, message: dict) -> None:
        preview = ""
        try:
            preview = " ".join(str(client.read(str(message["uid"]))["body"]).split())[:PREVIEW_CHARS]
        except Exception:
            pass
        note = json.dumps({"uid": str(message["uid"]), "from": message.get("from", ""),
                           "subject": message.get("subject", ""), "date": message.get("date", ""), "preview": preview},
                          ensure_ascii=False)
        self._db.add_companion_row(contact_id, clock.to_db(clock.now()), self._db.EMAIL_KIND, note)
        logger.info(f"email watcher: new email {message['uid']} for companion {contact_id}")
