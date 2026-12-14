import threading

from rueckgrat_client.utils import Hub

ENDED = ("done", "reset")   # the states that end a status: the widget hides it, there is nothing to show again


class ConversationStatus:
    """#244 the last status message the hub sent for each conversation (e.g. "searching the web", "finalize answer"),
    kept while the conversation is not open, so it shows again when it is opened: what the status widget would show had
    the conversation stayed open. a "done" or "reset" ends it. attach() once at start, like the Backroom"""

    _last: dict[int, dict] = {}     # conversation_id -> its last status that is still going
    _lock = threading.Lock()

    @classmethod
    def attach(cls):
        Hub.register_incomming_message(cls.on_message)
        Hub.register_hub_switch(cls.clear)     # the conversation ids are the old hub's

    @classmethod
    def detach(cls):
        Hub.unregister_incomming_message(cls.on_message)

    @classmethod
    def on_message(cls, message: dict):
        status = message.get("status")
        if not isinstance(status, dict) or status.get("conversation_id") is None:
            return      # a status of no conversation is shown only where it comes in
        with cls._lock:
            if status.get("state") in ENDED:
                cls._last.pop(status["conversation_id"], None)
            elif "message" in status:
                cls._last[status["conversation_id"]] = dict(status)

    @classmethod
    def last(cls, conversation_id) -> dict | None:
        """a copy of the conversation's last status still going, None if there is none"""
        with cls._lock:
            status = cls._last.get(conversation_id)
            return dict(status) if status else None

    @classmethod
    def clear(cls):
        with cls._lock:
            cls._last.clear()
