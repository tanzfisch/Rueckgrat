"""#331 Shared Bearer token authentication for Hub -> Node HTTP and WebSocket calls."""
from __future__ import annotations

import hmac
import os


class NodeAuth:
    """Validates Authorization: Bearer <NODE_AUTH_TOKEN> on rueckgrat_node routes.

    When NODE_AUTH_TOKEN is unset/empty (e.g. legacy local setups or unit tests without a token),
    requests are allowed; in every cluster-deployed stack StackRenderer / StackManager always
    generates a random 32-byte token."""

    _PUBLIC_PATHS = frozenset(("/health",))

    def __init__(self, token: str | None = None) -> None:
        self._token = token

    def _expected_token(self) -> str:
        if self._token is not None:
            return self._token.strip()
        return os.environ.get("NODE_AUTH_TOKEN", "").strip()

    def is_enabled(self) -> bool:
        return bool(self._expected_token())

    def allows_http_path(self, path: str) -> bool:
        normalized = path.rstrip("/") or "/"
        return normalized in self._PUBLIC_PATHS

    def is_authorized(self, authorization: str | None) -> bool:
        expected = self._expected_token()
        if not expected:
            return True
        if not authorization:
            return False
        parts = authorization.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return False
        return hmac.compare_digest(parts[1].strip(), expected)
