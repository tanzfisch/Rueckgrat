"""the apps (Chat, Surveillance) that are connected to the hub right now, for the Hub Management Dashboard."""
from __future__ import annotations

import itertools
import re
import threading
import time
from datetime import datetime, timezone


class OnlineClients:
    """Registry of the open /ws connections of the apps, in memory only: a connection is added when the app's websocket
    is accepted and removed when it ends. Each app tells the hub what it is with headers on the websocket handshake
    (X-Rueckgrat-App, X-Rueckgrat-Version, X-Rueckgrat-Platform); an older app without them is an unknown client."""

    APP_HEADER = "x-rueckgrat-app"
    VERSION_HEADER = "x-rueckgrat-version"
    PLATFORM_HEADER = "x-rueckgrat-platform"
    APPS = ("chat", "surveillance")
    PLATFORMS = ("linux", "windows", "android", "macos", "ios")
    UNKNOWN = "unknown"
    _VALUE = re.compile(r"^[A-Za-z0-9._+ -]{1,40}$")

    def __init__(self) -> None:
        self._clients: dict[int, dict] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    @classmethod
    def _clean(cls, value: str | None) -> str:
        value = (value or "").strip()
        return value if cls._VALUE.match(value) else ""

    @classmethod
    def describe(cls, headers) -> dict:
        """app, version and platform from the handshake headers, "unknown" / "" where the app sent none or nonsense"""
        app = cls._clean(headers.get(cls.APP_HEADER)).lower()
        platform = cls._clean(headers.get(cls.PLATFORM_HEADER)).lower()
        return {
            "app": app if app in cls.APPS else cls.UNKNOWN,
            "version": cls._clean(headers.get(cls.VERSION_HEADER)),
            "platform": platform if platform in cls.PLATFORMS else cls.UNKNOWN,
        }

    def connect(self, username: str, headers, ip: str) -> int:
        """registers an accepted /ws connection and returns its id for seen() and disconnect()"""
        now = time.time()
        with self._lock:
            client_id = next(self._ids)
            self._clients[client_id] = {"username": username, "ip": ip or "", "connected_at": now, "last_seen": now,
                                        **self.describe(headers)}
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
    def _order(cls, client: dict) -> tuple:
        app = client["app"]
        rank = cls.APPS.index(app) if app in cls.APPS else len(cls.APPS)
        return (rank, client["username"].lower(), client["connected_at"])

    def list(self) -> list[dict]:
        """the connected apps, by app (Chat, Surveillance, unknown), then user, then connected since"""
        with self._lock:
            clients = sorted((dict(c) for c in self._clients.values()), key=self._order)
        return [{
            "app": c["app"],
            "version": c["version"],
            "platform": c["platform"],
            "username": c["username"],
            "ip": c["ip"],
            "connected_since": self._iso(c["connected_at"]),
            "last_seen": self._iso(c["last_seen"]),
        } for c in clients]
