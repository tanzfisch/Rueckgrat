"""One validation error or warning produced when checking an installation configuration."""


class ValidationIssue:
    """Severity ('error' or 'warning'), scope (e.g. 'Host 192.168.2.39'), and message."""

    ERROR = "error"
    WARNING = "warning"

    def __init__(self, severity: str, scope: str, message: str):
        self._severity = severity
        self._scope = scope
        self._message = message

    def get_severity(self) -> str:
        return self._severity

    def is_error(self) -> bool:
        return self._severity == self.ERROR

    def is_warning(self) -> bool:
        return self._severity == self.WARNING

    def get_scope(self) -> str:
        return self._scope

    def get_message(self) -> str:
        return self._message

    def format_line(self) -> str:
        prefix = "Error" if self.is_error() else "Warning"
        if self._scope:
            return f"{prefix} [{self._scope}]: {self._message}"
        return f"{prefix}: {self._message}"
