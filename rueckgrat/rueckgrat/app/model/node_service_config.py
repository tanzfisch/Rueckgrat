"""One service running on a Rückgrat node, matching install.sh's node.services entries."""

from typing import Any

from app.model.model_registry import ModelRegistry
from app.model.validation_issue import ValidationIssue


class NodeServiceConfig:
    """Represents a single entry in host.node.services."""

    TEXT_TO_TEXT = "text_to_text"
    TEXT_TO_INSTRUCT = "text_to_instruct"
    TEXT_TO_IMAGE = "text_to_image"
    TEXT_TO_SPEECH = "text_to_speech"
    SPEECH_TO_TEXT = "speech_to_text"
    TEXT_TO_EMBEDDING = "text_to_embedding"
    TEXT_TO_DECISION = "text_to_decision"
    CAMERA_RELAY = "camera_relay"

    ALL_TYPES = (
        TEXT_TO_TEXT,
        TEXT_TO_INSTRUCT,
        TEXT_TO_IMAGE,
        TEXT_TO_SPEECH,
        SPEECH_TO_TEXT,
        TEXT_TO_EMBEDDING,
        TEXT_TO_DECISION,
        CAMERA_RELAY,
    )

    LABELS = {
        TEXT_TO_TEXT: "Main LLM (text_to_text / llama-server)",
        TEXT_TO_INSTRUCT: "Instruct LLM (text_to_instruct)",
        TEXT_TO_IMAGE: "Image generation (text_to_image)",
        TEXT_TO_SPEECH: "Text to speech (text_to_speech)",
        SPEECH_TO_TEXT: "Speech to text (speech_to_text)",
        TEXT_TO_EMBEDDING: "Embeddings (text_to_embedding)",
        TEXT_TO_DECISION: "Decision classifier (text_to_decision)",
        CAMERA_RELAY: "Camera relay (camera_relay)",
    }

    TTS_MODELS = ("chatterbox_multilingual", "chatterbox")
    FLASH_ATTN_VALUES = ("on", "off", "auto")

    # Defaults from install.sh
    DEFAULT_LLAMA_PORT = 8080
    DEFAULT_LLAMA_MODEL = "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L"
    DEFAULT_LLAMA_MAX_CONTEXT = 4096
    DEFAULT_LLAMA_GPU_LAYERS = -1
    DEFAULT_LLAMA_FLASH_ATTN = "on"
    DEFAULT_LLAMA_TEMP = 0.7
    DEFAULT_LLAMA_N_PARALLEL = 2
    DEFAULT_LLAMA_EXTRA_ARGS = ""

    DEFAULT_INSTRUCT_PORT = 8081
    DEFAULT_INSTRUCT_MODEL = "Qwen3-4B-Instruct-2507-Q4_K_M"
    DEFAULT_INSTRUCT_MAX_CONTEXT = 16384
    DEFAULT_INSTRUCT_TEMP = 0.0
    DEFAULT_INSTRUCT_N_PARALLEL = 2
    DEFAULT_INSTRUCT_EXTRA_ARGS = "--cache-type-k q8_0 --cache-type-v q8_0"

    DEFAULT_TTS_MODEL = "chatterbox_multilingual"
    LEGACY_TTS_MODEL = "chatterbox"
    DEFAULT_STT_WORKERS = 4

    def __init__(
        self,
        service_type: str,
        port: int | None = None,
        model: str = "",
        max_context: int | None = None,
        gpu_layers: int | None = None,
        flash_attn: str = DEFAULT_LLAMA_FLASH_ATTN,
        temp: float | None = None,
        n_parallel: int | None = None,
        extra_args: str = "",
        workers: int | None = None,
    ):
        self._service_type = service_type
        if service_type == self.TEXT_TO_TEXT:
            self._port = self.DEFAULT_LLAMA_PORT if port is None else int(port)
            self._model = model or self.DEFAULT_LLAMA_MODEL
            self._max_context = self.DEFAULT_LLAMA_MAX_CONTEXT if max_context is None else int(max_context)
            self._gpu_layers = self.DEFAULT_LLAMA_GPU_LAYERS if gpu_layers is None else int(gpu_layers)
            self._flash_attn = flash_attn or self.DEFAULT_LLAMA_FLASH_ATTN
            self._temp = self.DEFAULT_LLAMA_TEMP if temp is None else float(temp)
            self._n_parallel = self.DEFAULT_LLAMA_N_PARALLEL if n_parallel is None else int(n_parallel)
            self._extra_args = extra_args
            self._workers = self.DEFAULT_STT_WORKERS
        elif service_type == self.TEXT_TO_INSTRUCT:
            self._port = self.DEFAULT_INSTRUCT_PORT if port is None else int(port)
            self._model = model or self.DEFAULT_INSTRUCT_MODEL
            self._max_context = self.DEFAULT_INSTRUCT_MAX_CONTEXT if max_context is None else int(max_context)
            self._gpu_layers = self.DEFAULT_LLAMA_GPU_LAYERS if gpu_layers is None else int(gpu_layers)
            self._flash_attn = flash_attn or self.DEFAULT_LLAMA_FLASH_ATTN
            self._temp = self.DEFAULT_INSTRUCT_TEMP if temp is None else float(temp)
            self._n_parallel = self.DEFAULT_INSTRUCT_N_PARALLEL if n_parallel is None else int(n_parallel)
            self._extra_args = self.DEFAULT_INSTRUCT_EXTRA_ARGS if extra_args == "" and port is None and model == "" else extra_args
            self._workers = self.DEFAULT_STT_WORKERS
        elif service_type == self.TEXT_TO_SPEECH:
            self._port = 0
            self._model = model or self.DEFAULT_TTS_MODEL
            self._max_context = 0
            self._gpu_layers = 0
            self._flash_attn = ""
            self._temp = 0.0
            self._n_parallel = 0
            self._extra_args = ""
            self._workers = self.DEFAULT_STT_WORKERS
        elif service_type == self.SPEECH_TO_TEXT:
            self._port = 0
            self._model = ""
            self._max_context = 0
            self._gpu_layers = 0
            self._flash_attn = ""
            self._temp = 0.0
            self._n_parallel = 0
            self._extra_args = ""
            self._workers = self.DEFAULT_STT_WORKERS if workers is None else int(workers)
        else:
            self._port = 0
            self._model = ""
            self._max_context = 0
            self._gpu_layers = 0
            self._flash_attn = ""
            self._temp = 0.0
            self._n_parallel = 0
            self._extra_args = ""
            self._workers = self.DEFAULT_STT_WORKERS

    @classmethod
    def create_default(cls, service_type: str, registry: ModelRegistry | None = None) -> "NodeServiceConfig":
        if service_type == cls.TEXT_TO_TEXT:
            svc = cls(service_type)
            if registry is not None:
                svc.apply_registry_defaults(registry)
            return svc
        if service_type == cls.TEXT_TO_INSTRUCT:
            return cls(
                service_type,
                port=cls.DEFAULT_INSTRUCT_PORT,
                model=cls.DEFAULT_INSTRUCT_MODEL,
                max_context=cls.DEFAULT_INSTRUCT_MAX_CONTEXT,
                gpu_layers=cls.DEFAULT_LLAMA_GPU_LAYERS,
                flash_attn=cls.DEFAULT_LLAMA_FLASH_ATTN,
                temp=cls.DEFAULT_INSTRUCT_TEMP,
                n_parallel=cls.DEFAULT_INSTRUCT_N_PARALLEL,
                extra_args=cls.DEFAULT_INSTRUCT_EXTRA_ARGS,
            )
        return cls(service_type)

    def get_type(self) -> str:
        return self._service_type

    def is_llm(self) -> bool:
        return self._service_type in (self.TEXT_TO_TEXT, self.TEXT_TO_INSTRUCT)

    def get_port(self) -> int:
        return self._port

    def set_port(self, port: int) -> None:
        self._port = int(port)

    def get_model(self) -> str:
        return self._model

    def set_model(self, model: str) -> None:
        self._model = model.strip()

    def get_max_context(self) -> int:
        return self._max_context

    def set_max_context(self, max_context: int) -> None:
        self._max_context = int(max_context)

    def get_gpu_layers(self) -> int:
        return self._gpu_layers

    def set_gpu_layers(self, gpu_layers: int) -> None:
        self._gpu_layers = int(gpu_layers)

    def get_flash_attn(self) -> str:
        return self._flash_attn

    def set_flash_attn(self, flash_attn: str) -> None:
        self._flash_attn = flash_attn.strip()

    def get_temp(self) -> float:
        return self._temp

    def set_temp(self, temp: float) -> None:
        self._temp = float(temp)

    def get_n_parallel(self) -> int:
        return self._n_parallel

    def set_n_parallel(self, n_parallel: int) -> None:
        self._n_parallel = int(n_parallel)

    def get_extra_args(self) -> str:
        return self._extra_args

    def set_extra_args(self, extra_args: str) -> None:
        self._extra_args = extra_args.strip()

    def get_workers(self) -> int:
        return self._workers

    def set_workers(self, workers: int) -> None:
        self._workers = int(workers)

    def apply_registry_defaults(self, registry: ModelRegistry) -> None:
        """Apply llama defaults from registry.json for the currently selected text_to_text model."""
        if self._service_type != self.TEXT_TO_TEXT:
            return
        defaults = registry.get_llama_defaults(self._model)
        self._max_context = int(defaults.get("max_context", self.DEFAULT_LLAMA_MAX_CONTEXT))
        self._gpu_layers = int(defaults.get("gpu_layers", self.DEFAULT_LLAMA_GPU_LAYERS))
        self._flash_attn = str(defaults.get("flash_attn", self.DEFAULT_LLAMA_FLASH_ATTN))
        self._temp = float(defaults.get("temp", self.DEFAULT_LLAMA_TEMP))
        self._n_parallel = int(defaults.get("n_parallel", self.DEFAULT_LLAMA_N_PARALLEL))
        self._extra_args = str(defaults.get("extra_args", self.DEFAULT_LLAMA_EXTRA_ARGS))

    def to_dict(self) -> dict[str, Any]:
        if self._service_type in (self.TEXT_TO_TEXT, self.TEXT_TO_INSTRUCT):
            return {
                "type": self._service_type,
                "port": self._port,
                "model": self._model,
                "max_context": self._max_context,
                "gpu_layers": self._gpu_layers,
                "flash_attn": self._flash_attn,
                "temp": self._temp,
                "n_parallel": self._n_parallel,
                "extra_args": self._extra_args,
            }
        if self._service_type == self.TEXT_TO_SPEECH:
            return {
                "type": self._service_type,
                "model": self._model,
            }
        if self._service_type == self.SPEECH_TO_TEXT:
            return {
                "type": self._service_type,
                "workers": self._workers,
            }
        return {"type": self._service_type}

    @classmethod
    def from_dict(cls, data: dict[str, Any], registry: ModelRegistry | None = None) -> "NodeServiceConfig":
        service_type = str(data.get("type") or "")
        if service_type == cls.TEXT_TO_TEXT:
            model = str(data.get("model") or cls.DEFAULT_LLAMA_MODEL)
            reg = registry.get_llama_defaults(model) if registry is not None else {}
            return cls(
                service_type=service_type,
                port=int(data.get("port", cls.DEFAULT_LLAMA_PORT)),
                model=model,
                max_context=int(data.get("max_context", reg.get("max_context", cls.DEFAULT_LLAMA_MAX_CONTEXT))),
                gpu_layers=int(data.get("gpu_layers", reg.get("gpu_layers", cls.DEFAULT_LLAMA_GPU_LAYERS))),
                flash_attn=str(data.get("flash_attn", reg.get("flash_attn", cls.DEFAULT_LLAMA_FLASH_ATTN))),
                temp=float(data.get("temp", reg.get("temp", cls.DEFAULT_LLAMA_TEMP))),
                n_parallel=int(data.get("n_parallel", reg.get("n_parallel", cls.DEFAULT_LLAMA_N_PARALLEL))),
                extra_args=str(data.get("extra_args", reg.get("extra_args", cls.DEFAULT_LLAMA_EXTRA_ARGS))),
            )
        if service_type == cls.TEXT_TO_INSTRUCT:
            return cls(
                service_type=service_type,
                port=int(data.get("port", cls.DEFAULT_INSTRUCT_PORT)),
                model=str(data.get("model") or cls.DEFAULT_INSTRUCT_MODEL),
                max_context=int(data.get("max_context", cls.DEFAULT_INSTRUCT_MAX_CONTEXT)),
                gpu_layers=int(data.get("gpu_layers", cls.DEFAULT_LLAMA_GPU_LAYERS)),
                flash_attn=str(data.get("flash_attn", cls.DEFAULT_LLAMA_FLASH_ATTN)),
                temp=float(data.get("temp", cls.DEFAULT_INSTRUCT_TEMP)),
                n_parallel=int(data.get("n_parallel", cls.DEFAULT_INSTRUCT_N_PARALLEL)),
                extra_args=str(data.get("extra_args", cls.DEFAULT_INSTRUCT_EXTRA_ARGS)),
            )
        if service_type == cls.TEXT_TO_SPEECH:
            # install.sh parse_host_config: configs without "model" default to "chatterbox"
            model = str(data.get("model") or cls.LEGACY_TTS_MODEL)
            return cls(service_type=service_type, model=model)
        if service_type == cls.SPEECH_TO_TEXT:
            workers = int(data.get("workers", cls.DEFAULT_STT_WORKERS))
            return cls(service_type=service_type, workers=workers)
        return cls(service_type=service_type)

    def validate(self, scope: str, registry: ModelRegistry | None = None) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        svc_scope = f"{scope} / {self._service_type}"
        if self._service_type not in self.ALL_TYPES:
            issues.append(ValidationIssue(ValidationIssue.ERROR, svc_scope, f"Unknown node service type '{self._service_type}'."))
            return issues
        if self.is_llm():
            if not (1 <= self._port <= 65535):
                issues.append(ValidationIssue(ValidationIssue.ERROR, svc_scope, f"Port must be between 1 and 65535 (got {self._port})."))
            if not self._model:
                issues.append(ValidationIssue(ValidationIssue.ERROR, svc_scope, "Model name cannot be empty."))
            elif registry is not None and registry.is_loaded() and not registry.has_llm_model(self._model):
                issues.append(ValidationIssue(
                    ValidationIssue.WARNING,
                    svc_scope,
                    f"Model '{self._model}' was not found in node/data/registry.json.",
                ))
            if self._max_context <= 0:
                issues.append(ValidationIssue(ValidationIssue.ERROR, svc_scope, f"max_context must be positive (got {self._max_context})."))
            if self._gpu_layers < -1:
                issues.append(ValidationIssue(ValidationIssue.ERROR, svc_scope, f"gpu_layers must be -1 (all) or >= 0 (got {self._gpu_layers})."))
            if self._flash_attn not in self.FLASH_ATTN_VALUES:
                issues.append(ValidationIssue(
                    ValidationIssue.ERROR,
                    svc_scope,
                    f"flash_attn must be one of {', '.join(self.FLASH_ATTN_VALUES)} (got '{self._flash_attn}').",
                ))
            if self._temp < 0.0:
                issues.append(ValidationIssue(ValidationIssue.ERROR, svc_scope, f"temp must be >= 0.0 (got {self._temp})."))
            if self._n_parallel < 1:
                issues.append(ValidationIssue(ValidationIssue.ERROR, svc_scope, f"n_parallel must be >= 1 (got {self._n_parallel})."))
        elif self._service_type == self.TEXT_TO_SPEECH:
            if self._model not in self.TTS_MODELS:
                issues.append(ValidationIssue(
                    ValidationIssue.ERROR,
                    svc_scope,
                    f"TTS model must be 'chatterbox' or 'chatterbox_multilingual' (got '{self._model}').",
                ))
        elif self._service_type == self.SPEECH_TO_TEXT:
            if self._workers < 1:
                issues.append(ValidationIssue(ValidationIssue.ERROR, svc_scope, f"workers must be >= 1 (got {self._workers})."))
        return issues
