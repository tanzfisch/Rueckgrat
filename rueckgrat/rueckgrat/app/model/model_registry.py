"""Reads rueckgrat/node/data/registry.json for available LLM models and their llama-server defaults."""

import json
from pathlib import Path
from typing import Any


class ModelRegistry:
    """Read-only view of LLM models declared in node/data/registry.json."""

    def __init__(self, entries: dict[str, dict[str, Any]] | None = None):
        self._entries: dict[str, dict[str, Any]] = entries or {}

    @classmethod
    def default_path(cls) -> Path:
        # rueckgrat/rueckgrat/app/model/model_registry.py -> rueckgrat/node/data/registry.json
        return Path(__file__).resolve().parents[3] / "node" / "data" / "registry.json"

    @classmethod
    def load(cls, path: Path | str | None = None) -> "ModelRegistry":
        target = Path(path) if path is not None else cls.default_path()
        if not target.is_file():
            return cls({})
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls({})
        if not isinstance(data, dict):
            return cls({})
        return cls(data)

    def is_loaded(self) -> bool:
        return bool(self._entries)

    # chat LLMs ("llm") and the small instruct LLMs ("instruct_llm"), both served by llama-server
    LLM_TYPES = ("llm", "instruct_llm")

    def list_llm_models(self) -> list[str]:
        return [
            key
            for key, value in self._entries.items()
            if isinstance(value, dict) and value.get("type") in self.LLM_TYPES
        ]

    def has_llm_model(self, model_name: str) -> bool:
        entry = self._entries.get(model_name)
        return isinstance(entry, dict) and entry.get("type") in self.LLM_TYPES

    def get_llama_defaults(self, model_name: str) -> dict[str, Any]:
        entry = self._entries.get(model_name)
        if not isinstance(entry, dict):
            return {}
        llama = entry.get("llama")
        return dict(llama) if isinstance(llama, dict) else {}
