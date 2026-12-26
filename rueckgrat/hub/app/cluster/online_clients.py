"""the apps (Chat, Surveillance) that are connected to the hub right now, for the Hub Management Dashboard."""
from __future__ import annotations

import itertools
import threading
import time
from datetime import datetime, timezone


class OnlineClients:
    """Registry of the open /ws connections of the apps, in memory only: a connection is added when the app's websocket
    is accepted and removed when it ends. Each connection is its own entry. Each app sends one identifying string about
    itself in the header X-Rueckgrat-Client of the websocket handshake; the hub keeps that string as it is and does not
    interpret it. An older app without the header is "unknown"."""

    CLIENT_HEADER = "x-rueckgrat-client"
    UNKNOWN = "unknown"
    MAX_LENGTH = 200

    def __init__(self) -> None:
        self._clients: dict[int, dict] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    @classmethod
    def ident(cls, headers) -> str:
        """the identifying string the app sent, unchanged apart from the surrounding spaces and a length cap;
        "unknown" when the app sent none"""
        value = (headers.get(cls.CLIENT_HEADER) or "").strip()
        return value[:cls.MAX_LENGTH] if value else cls.UNKNOWN

    def connect(self, username: str, headers, ip: str) -> int:
        """registers an accepted /ws connection and returns its id for seen() and disconnect()"""
        now = time.time()
        with self._lock:
            client_id = next(self._ids)
            self._clients[client_id] = {"client": self.ident(headers), "username": username, "ip": ip or "",
                                        "connected_at": now, "last_seen": now}
            return client_id

    def seen(self, client_id: int) -> None:
        """the app sent something on its websocket"""
        with self._lock:
            if client_id in self._clients:
                self._clients[client_id]["last_seen"] = time.time()

    def disconnect(self, client_id: int) -> None:
        with self._lock:
            self._clients.pop(client_id, None)

    @classmethod
    def _iso(cls, stamp: float) -> str:
        return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds")

    @classmethod
    def _order(cls, item: tuple[int, dict]) -> tuple:
        client_id, client = item
        return (client["connected_at"], client_id)

    def list(self) -> list[dict]:
        """the connected apps in the order they connected, so a row keeps its place"""
        with self._lock:
            clients = [dict(c) for _, c in sorted(self._clients.items(), key=self._order)]
        return [{
            "client": c["client"],
            "username": c["username"],
            "ip": c["ip"],
            "connected_since": self._iso(c["connected_at"]),
            "last_seen": self._iso(c["last_seen"]),
        } for c in clients]
