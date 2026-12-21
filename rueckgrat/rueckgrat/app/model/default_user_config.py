"""One default user created on the hub during installation."""

from typing import Any

from app.model.validation_issue import ValidationIssue


class DefaultUserConfig:
    """Represents one entry in the top-level 'users' list: {'name': ..., 'email': ...}."""

    def __init__(self, name: str = "", email: str | None = None):
        self._name = name.strip()
        cleaned_email = email.strip() if isinstance(email, str) else ""
        self._email: str | None = cleaned_email or None

    def get_name(self) -> str:
        return self._name

    def set_name(self, name: str) -> None:
        self._name = name.strip()

    def get_email(self) -> str | None:
        return self._email

    def set_email(self, email: str | None) -> None:
        cleaned = email.strip() if isinstance(email, str) else ""
        self._email = cleaned or None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self._name,
            "email": self._email,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DefaultUserConfig":
        if not isinstance(data, dict):
            return cls()
        name = str(data.get("name") or "")
        raw_email = data.get("email")
        email = str(raw_email) if raw_email is not None else None
        return cls(name=name, email=email)

    def validate(self, index: int) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        scope = f"Default user #{index + 1}"
        if not self._name:
            issues.append(ValidationIssue(ValidationIssue.ERROR, scope, "User name cannot be empty."))
        return issues
