from __future__ import annotations

import copy
import json
import os
import re
import shlex
import struct
from pathlib import Path

from .stack_renderer import StackRenderer


class GgufPlacement:
    """Reads GGUF headers to find how much of a llama.cpp model's weights stay on the CPU.

    The registry's vram_gb assumes every weight is on the GPU. Models whose llama extra_args keep
    expert layers (--n-cpu-moe N, --cpu-moe) or named tensors (-ot pattern=CPU) in system RAM use
    much less VRAM, so the estimate is scaled by the share of weight bytes that stays on the GPU."""

    _TYPES_FIXED = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
    # ggml type -> (block size, bytes per block)
    _TYPES_BLOCK = {
        0: (1, 4), 1: (1, 2), 2: (32, 18), 3: (32, 20), 6: (32, 22), 7: (32, 24), 8: (32, 34),
        9: (32, 36), 10: (256, 84), 11: (256, 110), 12: (256, 144), 13: (256, 176), 14: (256, 210),
        15: (256, 292), 16: (256, 66), 17: (256, 74), 18: (256, 98), 19: (256, 50), 20: (32, 18),
        21: (256, 110), 22: (256, 82), 23: (256, 136), 24: (1, 1), 25: (1, 2), 26: (1, 4),
        27: (1, 8), 28: (1, 8), 29: (256, 56), 30: (1, 2), 34: (256, 54), 35: (256, 66),
    }

    def __init__(self, models_dirs: list[Path]) -> None:
        self._models_dirs = models_dirs
        self._cache: dict[tuple, float | None] = {}

    def gpu_weight_share(self, entry: dict) -> float | None:
        """Share (0..1) of the model's weight bytes placed on the GPU, or None when unknown / all on GPU."""
        llama = entry.get("llama") if isinstance(entry.get("llama"), dict) else {}
        extra = str(llama.get("extra_args") or "")
        cpu_moe, cpu_patterns = self._cpu_offload_rules(extra)
        if cpu_moe is None and not cpu_patterns:
            return None
        files = self._model_files(entry)
        if not files:
            return None
        key = (tuple(str(f) for f in files), cpu_moe, tuple(cpu_patterns))
        if key in self._cache:
            return self._cache[key]
        total = 0
        cpu = 0
        try:
            for f in files:
                for name, size in self._read_tensors(f):
                    total += size
                    if self._on_cpu(name, cpu_moe, cpu_patterns):
                        cpu += size
        except (OSError, ValueError, IndexError, UnicodeDecodeError):
            total = 0
        share = None
        if total > 0 and cpu > 0:
            share = max(0.0, (total - cpu) / total)
        self._cache[key] = share
        return share

    @staticmethod
    def _cpu_offload_rules(extra: str) -> tuple[int | None, list[str]]:
        try:
            args = shlex.split(extra)
        except ValueError:
            args = extra.split()
        cpu_moe: int | None = None
        patterns: list[str] = []
        i = 0
        while i < len(args):
            a = args[i]
            value = None
            if a in ("--n-cpu-moe", "-ncmoe") and i + 1 < len(args):
                value = args[i + 1]
                i += 1
            elif a.startswith("--n-cpu-moe="):
                value = a.split("=", 1)[1]
            elif a in ("--cpu-moe", "-cmoe"):
                cpu_moe = 10**6
            elif a in ("--override-tensor", "-ot") and i + 1 < len(args):
                patterns.extend(GgufPlacement._cpu_tensor_patterns(args[i + 1]))
                i += 1
            elif a.startswith("--override-tensor="):
                patterns.extend(GgufPlacement._cpu_tensor_patterns(a.split("=", 1)[1]))
            if value is not None:
                try:
                    cpu_moe = max(cpu_moe or 0, int(value))
                except ValueError:
                    pass
            i += 1
        return cpu_moe, patterns

    @staticmethod
    def _cpu_tensor_patterns(spec: str) -> list[str]:
        out: list[str] = []
        for part in spec.split(","):
            if "=" not in part:
                continue
            pattern, buffer = part.rsplit("=", 1)
            if buffer.strip().upper().startswith("CPU"):
                out.append(pattern.strip())
        return out

    @staticmethod
    def _on_cpu(name: str, cpu_moe: int | None, patterns: list[str]) -> bool:
        if cpu_moe is not None and "_exps." in name and name.startswith("blk."):
            try:
                if int(name.split(".")[1]) < cpu_moe:
                    return True
            except (IndexError, ValueError):
                pass
        for pattern in patterns:
            try:
                if re.search(pattern, name):
                    return True
            except re.error:
                if pattern in name:
                    return True
        return False

    def _model_files(self, entry: dict) -> list[Path]:
        llama = entry.get("llama") if isinstance(entry.get("llama"), dict) else {}
        install = str(entry.get("install_path") or "").strip("/")
        model_file = str(llama.get("model_file") or "").strip()
        if not install:
            return []
        for base in self._models_dirs:
            root = base / install
            if not root.is_dir():
                continue
            if model_file and (root / model_file).is_file():
                first = root / model_file
            else:
                found = sorted(p for p in root.rglob("*.gguf") if not p.name.startswith(("mmproj", "mtp")))
                if not found:
                    continue
                first = found[0]
            return self._shards(first)
        return []

    @staticmethod
    def _shards(first: Path) -> list[Path]:
        m = re.match(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$", first.name)
        if not m:
            return [first]
        count = int(m.group(3))
        files = [first.parent / f"{m.group(1)}-{i:05d}-of-{count:05d}.gguf" for i in range(1, count + 1)]
        return files if all(f.is_file() for f in files) else []

    @classmethod
    def _read_tensors(cls, path: Path) -> list[tuple[str, int]]:
        with path.open("rb") as f:
            def u32() -> int:
                return struct.unpack("<I", f.read(4))[0]

            def u64() -> int:
                return struct.unpack("<Q", f.read(8))[0]

            def text() -> str:
                return f.read(u64()).decode("utf-8", "replace")

            def value(t: int):
                if t in cls._TYPES_FIXED:
                    return struct.unpack({0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}[t], f.read(cls._TYPES_FIXED[t]))[0]
                if t == 8:
                    return text()
                if t == 9:
                    et = u32()
                    n = u64()
                    return [value(et) for _ in range(n)]
                raise ValueError("bad gguf value type")

            if f.read(4) != b"GGUF":
                raise ValueError("not gguf")
            u32()
            n_tensors = u64()
            n_kv = u64()
            for _ in range(n_kv):
                text()
                value(u32())
            tensors = []
            for _ in range(n_tensors):
                name = text()
                nd = u32()
                dims = [u64() for _ in range(nd)]
                ttype = u32()
                u64()
                tensors.append((name, dims, ttype))
        out = []
        for name, dims, ttype in tensors:
            block, size = cls._TYPES_BLOCK.get(ttype, (1, 0))
            n = 1
            for d in dims:
                n *= d
            out.append((name, n // block * size))
        return out


class ClusterPlanner:
    """Plans high-level feature placement across cluster nodes and estimates per-node resource usage."""

    FEATURES = (
        {
            "id": "chat",
            "label": "Chat & Assistant",
            "description": "Primary LLM, embeddings, decision routing & instruct model",
            "roles": ("llama", "embedding", "decision", "instruct_llama"),
        },
        {
            "id": "voice",
            "label": "Voice (Talk & Listen)",
            "description": "Speech-to-text transcription and text-to-speech synthesis",
            "roles": ("stt", "tts"),
        },
        {
            "id": "image_gen",
            "label": "Image Generation",
            "description": "Local diffusion image generation",
            "roles": ("image_gen",),
        },
        {
            "id": "cameras",
            "label": "Security Cameras",
            "description": "IP camera ingestion, detection & alerts (host network)",
            "roles": ("cameras",),
        },
        {
            "id": "sandbox",
            "label": "Agent Sandboxes",
            "description": "Isolated per-contact Docker containers for code & files (can run on multiple nodes)",
            "roles": ("sandbox",),
            "multi_node": True,
        },
    )

    MULTI_NODE_ROLES = frozenset({"sandbox"})
    # Per-contact resource allowance subtracted from remaining node headroom when placing new sandboxes.
    SANDBOX_CONTACT_RAM_GB = 2.0
    SANDBOX_CONTACT_DISK_GB = 2.0

    # Roles whose presence on a node marks the feature as currently active there.
    PRIMARY_ROLES = {
        "chat": ("llama",),
        "voice": ("stt", "tts"),
        "image_gen": ("image_gen",),
        "cameras": ("cameras",),
        "sandbox": ("sandbox",),
    }

    # Fallback values used when registry.json is missing or unreadable.
    ROLE_RESOURCE_ESTIMATES = {
        "hub": {"ram_gb": 1.0, "vram_gb": 0.0, "disk_gb": 2.0},
        "llama": {"ram_gb": 4.0, "vram_gb": 12.0, "disk_gb": 14.0},
        "instruct_llama": {"ram_gb": 2.0, "vram_gb": 4.0, "disk_gb": 5.0},
        "image_gen": {"ram_gb": 4.0, "vram_gb": 8.0, "disk_gb": 12.0},
        "tts": {"ram_gb": 1.5, "vram_gb": 1.5, "disk_gb": 2.0},
        "stt": {"ram_gb": 1.5, "vram_gb": 2.0, "disk_gb": 2.5},
        "embedding": {"ram_gb": 1.0, "vram_gb": 0.0, "disk_gb": 1.5},
        "decision": {"ram_gb": 1.0, "vram_gb": 1.0, "disk_gb": 1.5},
        "cameras": {"ram_gb": 2.0, "vram_gb": 0.0, "disk_gb": 10.0},
        "sandbox": {"ram_gb": 2.0, "vram_gb": 0.0, "disk_gb": 10.0},
    }

    IMAGE_GEN_SECOND_GPU_MIN_VRAM_GB = 8.0

    # Human-friendly names for each service (role) shown as a child row in the Cluster Setup tree.
    ROLE_META = {
        "llama": {"label": "Primary LLM", "description": "Main chat and assistant language model (llama.cpp)"},
        "embedding": {"label": "Embeddings", "description": "Text embeddings for memory & semantic search"},
        "decision": {"label": "Decision routing", "description": "Fast decision and routing model"},
        "instruct_llama": {"label": "Instruct model", "description": "Secondary instruct LLM for helper tasks (llama.cpp)"},
        "tts": {"label": "TTS (Text-to-Speech)", "description": "Voice synthesis"},
        "stt": {"label": "STT (Speech-to-Text)", "description": "Speech transcription"},
        "image_gen": {"label": "Image generation", "description": "Local diffusion image generation"},
        "cameras": {"label": "Camera detection & alerts", "description": "IP camera ingestion, detection & alerts (host network)"},
        "sandbox": {"label": "Agent sandboxes", "description": "Isolated per-contact Docker containers for code & files (assign one or more nodes)"},
    }

    # Display order of child services inside each feature's tree branch.
    FEATURE_SERVICE_ORDER = {
        "chat": ("llama", "embedding", "decision", "instruct_llama"),
        "voice": ("tts", "stt"),
        "image_gen": ("image_gen",),
        "cameras": ("cameras",),
        "sandbox": ("sandbox",),
    }

    # Default registry.json model(s) behind each role's estimate (hub is a plain container, not a model).
    ROLE_DEFAULT_MODELS = {
        "hub": (),
        "llama": ("cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L",),
        "instruct_llama": ("Qwen3-4B-Instruct-2507-Q4_K_M",),
        "image_gen": ("DreamShaperXL_Turbo_V2-SFW",),
        "tts": ("chatterbox",),
        "stt": ("faster-whisper-medium", "faster-whisper-small"),
        "embedding": ("bge-small-en-v1.5",),
        "decision": ("laya",),
        "cameras": ("camera-detection", "camera-faces", "camera-audio", "camera-fire"),
        "sandbox": (),
    }

    DEFAULT_MODELS = dict(StackRenderer.DEFAULT_MODELS)
    SDXL_BASE_CONFIG_MODEL = "sdxl-base-config"

    REGISTRY_PATH_ENV = "RUECKGRAT_REGISTRY_PATH"
    CONTAINER_REGISTRY_PATH = Path("/app/data/registry.json")

    def __init__(self, registry_path: Path | None = None) -> None:
        self._renderer = StackRenderer(registry_path=registry_path)
        self._registry_path = Path(registry_path) if registry_path is not None else None
        self._registry: dict = {}
        self._placement = GgufPlacement(self._models_dirs())
        self._role_estimates = self._placeholder_estimates()
        self._estimates_source = "placeholder"
        registry = self._load_registry()
        if registry is not None:
            self._registry = registry
            self._apply_registry_estimates(registry)

    def _placeholder_estimates(self) -> dict[str, dict]:
        estimates: dict[str, dict] = {}
        for role, values in self.ROLE_RESOURCE_ESTIMATES.items():
            entry = dict(values)
            entry["models"] = list(self.ROLE_DEFAULT_MODELS.get(role, ()))
            entry["file_size_bytes"] = 0
            estimates[role] = entry
        return estimates

    def _registry_candidates(self) -> list[Path]:
        if self._registry_path is not None:
            return [self._registry_path]
        candidates: list[Path] = []
        env_path = os.environ.get(self.REGISTRY_PATH_ENV, "").strip()
        if env_path:
            candidates.append(Path(env_path))
        candidates.append(self.CONTAINER_REGISTRY_PATH)
        # rueckgrat/hub/app/cluster/cluster_planner.py -> rueckgrat/node/data/registry.json
        candidates.append(Path(__file__).resolve().parents[3] / "node" / "data" / "registry.json")
        return candidates

    @staticmethod
    def _models_dirs() -> list[Path]:
        dirs: list[Path] = []
        env_dir = os.environ.get("RUECKGRAT_MODELS_DIR", "").strip()
        if env_dir:
            dirs.append(Path(env_dir))
        dirs.append(Path("/hub/models"))
        return dirs

    def _load_registry(self) -> dict | None:
        for candidate in self._registry_candidates():
            try:
                if not candidate.is_file():
                    continue
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                return data
        return None

    def _model_resources(self, registry: dict, model: str) -> dict | None:
        entry = registry.get(model)
        if not isinstance(entry, dict):
            return None
        resources = entry.get("resources")
        if not isinstance(resources, dict):
            return None
        try:
            result = {
                "file_size_bytes": int(resources.get("file_size_bytes") or 0),
                "disk_gb": float(resources["disk_gb"]),
                "vram_gb": float(resources["vram_gb"]),
                "ram_gb": float(resources["ram_gb"]),
            }
        except (KeyError, TypeError, ValueError):
            return None
        share = self._placement.gpu_weight_share(entry)
        if share is not None:
            result["vram_gb"] *= share
        return result

    @staticmethod
    def _needs_sdxl_base_config(model_name: str, entry: dict) -> bool:
        """Single-file SDXL checkpoints ship no scheduler/config files of their own and use sdxl-base-config."""
        if entry.get("type") != "image":
            return False
        low = model_name.lower()
        if low.startswith("flux") or low.startswith("sd3"):
            return False
        files = entry.get("files")
        if not isinstance(files, list) or len(files) != 1:
            return False
        first = files[0]
        return isinstance(first, dict) and str(first.get("source") or "").endswith(".safetensors")

    def _apply_registry_estimates(self, registry: dict) -> None:
        applied = 0
        for role, models in self.ROLE_DEFAULT_MODELS.items():
            if not models:
                continue
            totals = {"file_size_bytes": 0, "disk_gb": 0.0, "vram_gb": 0.0, "ram_gb": 0.0}
            complete = True
            for model in models:
                resources = self._model_resources(registry, model)
                if resources is None:
                    complete = False
                    break
                for key in totals:
                    totals[key] += resources[key]
            if not complete:
                continue
            self._role_estimates[role] = {
                "ram_gb": round(totals["ram_gb"], 2),
                "vram_gb": round(totals["vram_gb"], 2),
                "disk_gb": round(totals["disk_gb"], 2),
                "models": list(models),
                "file_size_bytes": int(totals["file_size_bytes"]),
            }
            applied += 1
        if applied:
            self._estimates_source = "registry.json"

    def get_estimates_source(self) -> str:
        return self._estimates_source

    def get_default_models(self) -> dict[str, str]:
        defaults = dict(self.DEFAULT_MODELS)
        if self._registry and "chatterbox_multilingual" not in self._registry and "chatterbox" in self._registry:
            defaults["tts"] = "chatterbox"
        return defaults

    def get_model_choices(self) -> dict[str, list[dict]]:
        """Returns selectable models from registry.json grouped by setup slot."""
        llms: list[dict] = []
        instruct_llms: list[dict] = []
        tts: list[dict] = []
        images: list[dict] = []
        camera_detection: list[dict] = []
        for name, entry in self._registry.items():
            if not isinstance(entry, dict):
                continue
            mtype = str(entry.get("type") or "").strip().lower()
            # #315 the person and animal detectors: the registry entries for the node's PersonDetector
            person_detector = "PersonDetector" in (entry.get("compatibility") or [])
            if mtype not in ("llm", "instruct_llm", "tts", "image") and not person_detector:
                continue
            resources = self._model_resources(self._registry, name) or {
                "file_size_bytes": 0,
                "disk_gb": 0.0,
                "vram_gb": 0.0,
                "ram_gb": 0.0,
            }
            item = {
                "id": name,
                "type": mtype,
                "comment": str(entry.get("comment") or ""),
                "ram_gb": round(resources["ram_gb"], 2),
                "vram_gb": round(resources["vram_gb"], 2),
                "disk_gb": round(resources["disk_gb"], 2),
                "file_size_bytes": int(resources["file_size_bytes"]),
                "llama": dict(entry["llama"]) if isinstance(entry.get("llama"), dict) else None,
                "needs_sdxl_config": self._needs_sdxl_base_config(name, entry),
                "requires_hf_token": self._renderer.model_requires_hf_token(name),
            }
            if mtype == "llm":
                llms.append(item)
            elif mtype == "instruct_llm":
                instruct_llms.append(item)
            elif mtype == "tts":
                tts.append(item)
            elif mtype == "image":
                images.append(item)
            elif person_detector:
                camera_detection.append(item)
        return {
            "llama": llms,
            # a custom/test registry without any instruct_llm entry still offers its chat LLMs for the instruct slot
            "instruct_llama": instruct_llms if instruct_llms else copy.deepcopy(llms),
            "tts": tts,
            "image_sfw": images,
            "image_nsfw": copy.deepcopy(images),
            "camera_detection": camera_detection,
        }

    def get_sdxl_config_disk_gb(self) -> float:
        res = self._model_resources(self._registry, self.SDXL_BASE_CONFIG_MODEL)
        return round(res["disk_gb"], 2) if res else 0.0

    def role_estimates_for(self, models: dict | None = None) -> dict[str, dict]:
        """Computes per-role resource estimates for a specific model selection."""
        estimates = copy.deepcopy(self._role_estimates)
        if not self._registry:
            return estimates
        selected = self.get_default_models()
        for key, value in (models or {}).items():
            if key in selected and isinstance(value, str) and value.strip():
                selected[key] = value.strip()

        for role in ("llama", "instruct_llama", "tts"):
            model_id = selected.get(role, "")
            res = self._model_resources(self._registry, model_id)
            if res is not None:
                estimates[role] = {
                    "ram_gb": round(res["ram_gb"], 2),
                    "vram_gb": round(res["vram_gb"], 2),
                    "disk_gb": round(res["disk_gb"], 2),
                    "models": [model_id],
                    "file_size_bytes": int(res["file_size_bytes"]),
                }

        # image_gen keeps one diffusion pipeline in VRAM at a time, while both SFW & NSFW checkpoints live on disk.
        img_ids = [m for m in dict.fromkeys([selected.get("image_sfw", ""), selected.get("image_nsfw", "")]) if m]
        img_resources = [self._model_resources(self._registry, m) for m in img_ids]
        if img_ids and all(r is not None for r in img_resources):
            disk_gb = sum(r["disk_gb"] for r in img_resources if r is not None)
            file_bytes = sum(r["file_size_bytes"] for r in img_resources if r is not None)
            vram_gb = max((r["vram_gb"] for r in img_resources if r is not None), default=0.0)
            ram_gb = max((r["ram_gb"] for r in img_resources if r is not None), default=0.0)
            listed_models = list(img_ids)
            needs_sdxl = any(
                self._needs_sdxl_base_config(m, self._registry.get(m) or {})
                for m in img_ids
            )
            if needs_sdxl:
                sdxl_res = self._model_resources(self._registry, self.SDXL_BASE_CONFIG_MODEL)
                if sdxl_res is not None:
                    disk_gb += sdxl_res["disk_gb"]
                    file_bytes += sdxl_res["file_size_bytes"]
                    listed_models.append(self.SDXL_BASE_CONFIG_MODEL)
            estimates["image_gen"] = {
                "ram_gb": round(ram_gb, 2),
                "vram_gb": round(vram_gb, 2),
                "disk_gb": round(disk_gb, 2),
                "models": listed_models,
                "file_size_bytes": int(file_bytes),
            }
        return estimates

    def get_features(self) -> list[dict]:
        features: list[dict] = []
        for feature in self.FEATURES:
            item = copy.deepcopy(feature)
            item["roles"] = list(feature["roles"])
            order = self.FEATURE_SERVICE_ORDER.get(feature["id"], feature["roles"])
            item["services"] = [
                {
                    "id": role,
                    "label": self.ROLE_META.get(role, {}).get("label", role),
                    "description": self.ROLE_META.get(role, {}).get("description", ""),
                    "multi_node": role in self.MULTI_NODE_ROLES,
                }
                for role in order
            ]
            features.append(item)
        return features

    def get_role_estimates(self) -> dict[str, dict]:
        return copy.deepcopy(self._role_estimates)

    def _get_feature(self, feature_id: str) -> dict | None:
        for feature in self.FEATURES:
            if feature["id"] == feature_id:
                return feature
        return None

    @staticmethod
    def _hardware(node: dict) -> dict:
        hardware = node.get("hardware")
        return hardware if isinstance(hardware, dict) else {}

    @staticmethod
    def _to_float(value) -> float:
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    def get_node_ram_gb(self, node: dict) -> float:
        hardware = self._hardware(node)
        ram_mb = self._to_float(hardware.get("ram_total_mb") or hardware.get("memory_total_mb"))
        return ram_mb / 1024.0

    def get_node_vram_gb(self, node: dict) -> float:
        gpus = self._hardware(node).get("gpus")
        if not isinstance(gpus, list):
            return 0.0
        total_mb = 0.0
        for gpu in gpus:
            if isinstance(gpu, dict):
                total_mb += self._to_float(gpu.get("vram_total_mb") or gpu.get("vram_mb"))
        return total_mb / 1024.0

    def get_node_disk_free_gb(self, node: dict) -> float:
        hardware = self._hardware(node)
        if hardware.get("disk_free_gb"):
            return self._to_float(hardware.get("disk_free_gb"))
        return self._to_float(hardware.get("disk_free_mb")) / 1024.0

    def _get_node_cpu_cores(self, node: dict) -> float:
        return self._to_float(self._hardware(node).get("cpu_cores"))

    def estimate_node_usage(
        self,
        node: dict,
        roles: list[str],
        *,
        role_estimates: dict[str, dict] | None = None,
    ) -> dict:
        source_estimates = role_estimates if role_estimates is not None else self._role_estimates
        ram_used = 0.0
        vram_used = 0.0
        disk_used = 0.0
        seen: set[str] = set()
        for role in roles or []:
            name = str(role).strip().lower()
            if name in seen:
                continue
            seen.add(name)
            estimate = source_estimates.get(name)
            if estimate is None:
                continue
            ram_used += estimate["ram_gb"]
            vram_used += estimate["vram_gb"]
            disk_used += estimate["disk_gb"]

        ram_total = self.get_node_ram_gb(node)
        vram_total = self.get_node_vram_gb(node)
        disk_free = self.get_node_disk_free_gb(node)

        issues: list[str] = []
        if ram_total > 0 and ram_used > ram_total:
            issues.append(f"RAM: needs {ram_used:.1f} GB, {ram_total:.1f} GB available")
        if vram_used > 0 and vram_used > vram_total:
            if vram_total <= 0:
                issues.append(f"VRAM: needs {vram_used:.1f} GB, no GPU reported")
            else:
                issues.append(f"VRAM: needs {vram_used:.1f} GB, {vram_total:.1f} GB available")
        if disk_free > 0 and disk_used > disk_free:
            issues.append(f"HDD: needs {disk_used:.1f} GB, {disk_free:.1f} GB free")

        return {
            "ram_used_gb": round(ram_used, 2),
            "ram_total_gb": round(ram_total, 2),
            "vram_used_gb": round(vram_used, 2),
            "vram_total_gb": round(vram_total, 2),
            "disk_used_gb": round(disk_used, 2),
            "disk_free_gb": round(disk_free, 2),
            "fits": not issues,
            "issues": issues,
        }

    def _sorted_nodes(self, nodes: list[dict]) -> list[dict]:
        return sorted(
            nodes,
            key=lambda n: (
                -self.get_node_vram_gb(n),
                -self.get_node_ram_gb(n),
                -self._get_node_cpu_cores(n),
            ),
        )

    def suggest_feature_assignments(self, nodes: list[dict], selected_features: list[str]) -> dict[str, str]:
        selected = [f for f in (feature["id"] for feature in self.FEATURES) if f in set(selected_features or [])]
        if not nodes or not selected:
            return {}

        ordered = self._sorted_nodes(nodes)
        gpu_nodes = [n for n in ordered if self.get_node_vram_gb(n) > 0]
        assignments: dict[str, str] = {}

        if len(gpu_nodes) >= 2:
            primary = gpu_nodes[0]
            secondary = gpu_nodes[1]
            for feature_id in selected:
                if feature_id == "chat":
                    target = primary
                elif feature_id == "image_gen":
                    target = secondary if self.get_node_vram_gb(secondary) >= self.IMAGE_GEN_SECOND_GPU_MIN_VRAM_GB else primary
                else:
                    target = secondary
                assignments[feature_id] = target["node_id"]
        elif len(gpu_nodes) == 1:
            for feature_id in selected:
                assignments[feature_id] = gpu_nodes[0]["node_id"]
        else:
            by_ram = sorted(nodes, key=lambda n: (-self.get_node_ram_gb(n), -self._get_node_cpu_cores(n)))
            for feature_id in selected:
                assignments[feature_id] = by_ram[0]["node_id"]
        return assignments

    def _node_keeps_hub(self, node: dict) -> bool:
        return node.get("mode") == "hub" or "hub" in (node.get("roles") or [])

    def build_node_roles(self, nodes: list[dict], feature_assignments: dict[str, str]) -> dict[str, list[str]]:
        node_ids = {n["node_id"] for n in nodes}
        role_sets: dict[str, set[str]] = {}
        for node in nodes:
            role_sets[node["node_id"]] = {"hub"} if self._node_keeps_hub(node) else set()

        for feature_id, node_id in (feature_assignments or {}).items():
            feature = self._get_feature(feature_id)
            if feature is None:
                raise ValueError(f"Unknown feature: {feature_id}")
            if not node_id:
                continue
            if node_id not in node_ids:
                raise ValueError(f"Unknown node: {node_id}")
            role_sets[node_id].update(feature["roles"])

        return {
            node_id: [role for role in StackRenderer.VALID_ROLES if role in roles]
            for node_id, roles in role_sets.items()
        }

    def infer_active_feature_assignments(self, nodes: list[dict]) -> dict[str, str]:
        assignments: dict[str, str] = {}
        for feature in self.FEATURES:
            feature_roles = set(feature["roles"])
            primary = self.PRIMARY_ROLES.get(feature["id"], feature["roles"])
            best_node_id: str | None = None
            best_count = 0
            for node in nodes:
                roles = set(node.get("roles") or [])
                if not any(role in roles for role in primary):
                    continue
                count = len(feature_roles & roles)
                if count > best_count:
                    best_count = count
                    best_node_id = node["node_id"]
            if best_node_id is not None:
                assignments[feature["id"]] = best_node_id
        return assignments

    # --- Per-service (role) placement -------------------------------------------------------

    def get_service_roles(self) -> list[str]:
        """All placeable service roles in feature/tree order (never includes 'hub')."""
        roles: list[str] = []
        for feature in self.FEATURES:
            for role in self.FEATURE_SERVICE_ORDER.get(feature["id"], feature["roles"]):
                if role not in roles:
                    roles.append(role)
        return roles

    def _check_role(self, role: str) -> str:
        name = str(role).strip().lower()
        if name not in self.get_service_roles():
            raise ValueError(f"Unknown role: {role}")
        return name

    def _role_estimate(self, role: str, role_estimates: dict[str, dict] | None = None) -> dict:
        source = role_estimates if role_estimates is not None else self._role_estimates
        return source.get(role) or {"ram_gb": 0.0, "vram_gb": 0.0, "disk_gb": 0.0}

    def _baseline_budgets(self, nodes: list[dict], role_estimates: dict[str, dict] | None = None) -> dict[str, dict]:
        """Remaining RAM / VRAM / disk per node before any service is placed (hub cost already deducted)."""
        budgets: dict[str, dict] = {}
        for node in nodes:
            base = ["hub"] if self._node_keeps_hub(node) else []
            usage = self.estimate_node_usage(node, base, role_estimates=role_estimates)
            budgets[node["node_id"]] = {
                "ram": usage["ram_total_gb"] - usage["ram_used_gb"],
                "vram": usage["vram_total_gb"] - usage["vram_used_gb"],
                "disk": usage["disk_free_gb"] - usage["disk_used_gb"],
                "ram_total": usage["ram_total_gb"],
                "vram_total": usage["vram_total_gb"],
                "disk_total": usage["disk_free_gb"],
            }
        return budgets

    def _role_fits_budget(self, budget: dict, role: str, role_estimates: dict[str, dict] | None = None) -> bool:
        est = self._role_estimate(role, role_estimates)
        eps = 1e-6
        if est["vram_gb"] > 0 and est["vram_gb"] > budget["vram"] + eps:
            return False
        if budget["ram_total"] > 0 and est["ram_gb"] > budget["ram"] + eps:
            return False
        if budget["disk_total"] > 0 and est["disk_gb"] > budget["disk"] + eps:
            return False
        return True

    @staticmethod
    def _deduct_role(budget: dict, est: dict) -> None:
        budget["ram"] -= est["ram_gb"]
        budget["vram"] -= est["vram_gb"]
        budget["disk"] -= est["disk_gb"]

    def sandbox_node_headroom(
        self,
        node: dict,
        *,
        assigned_contacts: int = 0,
        role_estimates: dict[str, dict] | None = None,
    ) -> dict[str, float | bool]:
        """Remaining RAM & disk headroom on node for agent sandboxes after reserving all configured services
        (whether currently running or idle) plus an allowance for already-assigned contacts."""
        configured = [
            str(r).strip().lower()
            for r in (node.get("roles") or [])
            if str(r).strip().lower() != "sandbox"
        ]
        if self._node_keeps_hub(node) and "hub" not in configured:
            configured.insert(0, "hub")
        usage = self.estimate_node_usage(node, configured, role_estimates=role_estimates)
        count = max(0, int(assigned_contacts))
        ram_total = float(usage["ram_total_gb"])
        disk_total = float(usage["disk_free_gb"])
        ram_reserved = float(usage["ram_used_gb"]) + count * self.SANDBOX_CONTACT_RAM_GB
        disk_reserved = float(usage["disk_used_gb"]) + count * self.SANDBOX_CONTACT_DISK_GB
        ram_headroom = (ram_total - ram_reserved) if ram_total > 0 else (-count * self.SANDBOX_CONTACT_RAM_GB)
        disk_headroom = (disk_total - disk_reserved) if disk_total > 0 else (-count * self.SANDBOX_CONTACT_DISK_GB)
        ram_ok = ram_total <= 0 or ram_headroom >= self.SANDBOX_CONTACT_RAM_GB - 1e-6
        disk_ok = disk_total <= 0 or disk_headroom >= self.SANDBOX_CONTACT_DISK_GB - 1e-6
        return {
            "ram_headroom_gb": round(ram_headroom, 2),
            "disk_headroom_gb": round(disk_headroom, 2),
            "has_headroom": bool(ram_ok and disk_ok),
        }

    def suggest_role_assignments(
        self,
        nodes: list[dict],
        selected_roles: list[str],
        *,
        role_estimates: dict[str, dict] | None = None,
    ) -> dict[str, str | list[str]]:
        """VRAM-aware first-fit-decreasing bin packing of individual services onto nodes.
        For multi-node roles like 'sandbox', automatically suggests all nodes with spare headroom
        after reserving all other configured services."""
        wanted = {self._check_role(r) for r in (selected_roles or [])}
        order = [r for r in self.get_service_roles() if r in wanted]
        if not nodes or not order:
            return {}

        budgets = self._baseline_budgets(nodes, role_estimates=role_estimates)
        has_gpu = any(self.get_node_vram_gb(n) > 0 for n in nodes)
        non_multi = [r for r in order if r not in self.MULTI_NODE_ROLES]
        multi = [r for r in order if r in self.MULTI_NODE_ROLES]
        ordered_roles = sorted(
            non_multi,
            key=lambda r: (
                -self._role_estimate(r, role_estimates)["vram_gb"],
                -self._role_estimate(r, role_estimates)["ram_gb"],
                order.index(r),
            ),
        )

        assignments: dict[str, str | list[str]] = {}
        for role in ordered_roles:
            fitting = [n for n in nodes if self._role_fits_budget(budgets[n["node_id"]], role, role_estimates)]
            if fitting:
                # on a cluster without any GPU, a CPU-only service (0 VRAM) goes where the most RAM is free:
                # a node that runs a GPU-estimated service on its CPU has a negative VRAM budget
                by_ram = not has_gpu and self._role_estimate(role, role_estimates)["vram_gb"] <= 0
                target = max(
                    fitting,
                    key=lambda n: (
                        budgets[n["node_id"]]["vram"] if not by_ram else budgets[n["node_id"]]["ram"],
                        budgets[n["node_id"]]["ram"] if not by_ram else budgets[n["node_id"]]["vram"],
                        -nodes.index(n),
                    ),
                )
            else:
                if has_gpu and self._role_estimate(role, role_estimates)["vram_gb"] > 0:
                    pool = [n for n in nodes if self.get_node_vram_gb(n) > 0] or list(nodes)
                    target = max(pool, key=lambda n: (budgets[n["node_id"]]["vram"], budgets[n["node_id"]]["ram"]))
                else:
                    target = max(nodes, key=lambda n: (budgets[n["node_id"]]["ram"], budgets[n["node_id"]]["vram"]))
            assignments[role] = target["node_id"]
            self._deduct_role(budgets[target["node_id"]], self._role_estimate(role, role_estimates))

        for role in multi:
            fitting = [n for n in nodes if self._role_fits_budget(budgets[n["node_id"]], role, role_estimates)]
            if fitting:
                chosen = sorted(
                    fitting,
                    key=lambda n: (
                        -budgets[n["node_id"]]["ram"],
                        -budgets[n["node_id"]]["disk"],
                        nodes.index(n),
                    ),
                )
            else:
                best = max(
                    nodes,
                    key=lambda n: (
                        budgets[n["node_id"]]["ram"],
                        budgets[n["node_id"]]["disk"],
                        1 if self._node_keeps_hub(n) else 0,
                        -nodes.index(n),
                    ),
                )
                chosen = [best]
            assignments[role] = [n["node_id"] for n in chosen]
            est = self._role_estimate(role, role_estimates)
            for n in chosen:
                self._deduct_role(budgets[n["node_id"]], est)

        return {role: assignments[role] for role in order}

    @staticmethod
    def _normalize_target_nodes(value: str | list[str] | None) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            v = value.strip()
            return [v] if v else []
        if isinstance(value, (list, tuple, set)):
            out: list[str] = []
            for item in value:
                v = str(item or "").strip()
                if v and v not in out:
                    out.append(v)
            return out
        return []

    def build_node_roles_from_role_assignments(
        self, nodes: list[dict], role_assignments: dict[str, str | list[str]]
    ) -> dict[str, list[str]]:
        node_ids = {n["node_id"] for n in nodes}
        role_sets: dict[str, set[str]] = {}
        for node in nodes:
            role_sets[node["node_id"]] = {"hub"} if self._node_keeps_hub(node) else set()

        for role, target in (role_assignments or {}).items():
            name = self._check_role(role)
            targets = self._normalize_target_nodes(target)
            if not targets:
                continue
            if name not in self.MULTI_NODE_ROLES and len(targets) > 1:
                targets = targets[:1]
            for node_id in targets:
                if node_id not in node_ids:
                    raise ValueError(f"Unknown node: {node_id}")
                role_sets[node_id].add(name)

        return {
            node_id: [role for role in StackRenderer.VALID_ROLES if role in roles]
            for node_id, roles in role_sets.items()
        }

    def infer_active_role_assignments(self, nodes: list[dict]) -> dict[str, str | list[str]]:
        assignments: dict[str, str | list[str]] = {}
        for role in self.get_service_roles():
            matched = [
                node["node_id"]
                for node in nodes
                if role in {str(r).strip().lower() for r in (node.get("roles") or [])}
            ]
            if not matched:
                continue
            if role in self.MULTI_NODE_ROLES:
                assignments[role] = matched
            else:
                assignments[role] = matched[0]
        return assignments

    def _feature_assignments_from_roles(self, role_assignments: dict[str, str | list[str]]) -> dict[str, str]:
        """Feature -> node for compatibility; a split feature reports the node of its first placed service."""
        assignments: dict[str, str] = {}
        for feature in self.FEATURES:
            order = self.FEATURE_SERVICE_ORDER.get(feature["id"], feature["roles"])
            for role in order:
                target = role_assignments.get(role)
                if isinstance(target, list):
                    if target:
                        assignments[feature["id"]] = target[0]
                        break
                elif target:
                    assignments[feature["id"]] = target
                    break
        return assignments

    def _plan_roles(
        self,
        nodes: list[dict],
        selected_roles: list[str] | None,
        role_assignments: dict[str, str | list[str]] | None,
        role_estimates: dict[str, dict] | None = None,
    ) -> tuple[dict[str, str | list[str]], dict[str, list[str]]]:
        if selected_roles is None:
            selected = [self._check_role(r) for r in (role_assignments or {}).keys()]
        else:
            selected = [self._check_role(r) for r in selected_roles]
        assignments: dict[str, str | list[str]] = self.suggest_role_assignments(nodes, selected, role_estimates=role_estimates)
        selected_set = set(selected)
        node_ids = {n["node_id"] for n in nodes}
        for role, target in (role_assignments or {}).items():
            name = self._check_role(role)
            targets = self._normalize_target_nodes(target)
            for node_id in targets:
                if node_id not in node_ids:
                    raise ValueError(f"Unknown node: {node_id}")
            if name in selected_set:
                if name in self.MULTI_NODE_ROLES:
                    assignments[name] = targets
                else:
                    assignments[name] = targets[0] if targets else ""
        order = self.get_service_roles()
        assignments = {r: assignments[r] for r in order if r in assignments}
        return assignments, self.build_node_roles_from_role_assignments(nodes, assignments)

    def plan(
        self,
        nodes: list[dict],
        selected_features: list[str] | None = None,
        feature_assignments: dict[str, str] | None = None,
        selected_roles: list[str] | None = None,
        role_assignments: dict[str, str] | None = None,
        models: dict[str, str] | None = None,
    ) -> dict:
        for feature_id in selected_features or []:
            if self._get_feature(feature_id) is None:
                raise ValueError(f"Unknown feature: {feature_id}")

        role_estimates = self.role_estimates_for(models) if models is not None else self._role_estimates

        role_mode = selected_roles is not None or role_assignments is not None
        if role_mode:
            role_result, node_roles = self._plan_roles(nodes, selected_roles, role_assignments, role_estimates=role_estimates)
            assignments = self._feature_assignments_from_roles(role_result)
            return self._plan_result(nodes, assignments, role_result, node_roles, role_estimates=role_estimates)

        if selected_features is None and feature_assignments is None:
            assignments = self.infer_active_feature_assignments(nodes)
            role_result = self.infer_active_role_assignments(nodes)
            node_roles = {
                node["node_id"]: [
                    role
                    for role in StackRenderer.VALID_ROLES
                    if role in {str(r).strip().lower() for r in (node.get("roles") or [])}
                ]
                for node in nodes
            }
            return self._plan_result(nodes, assignments, role_result, node_roles, role_estimates=role_estimates)
        if selected_features is None:
            selected = list((feature_assignments or {}).keys())
        else:
            selected = list(selected_features)
        assignments = self.suggest_feature_assignments(nodes, selected)
        selected_set = set(selected)
        for feature_id, node_id in (feature_assignments or {}).items():
            if self._get_feature(feature_id) is None:
                raise ValueError(f"Unknown feature: {feature_id}")
            if feature_id in selected_set and node_id:
                assignments[feature_id] = node_id
        assignments = {f["id"]: assignments[f["id"]] for f in self.FEATURES if f["id"] in assignments}

        node_roles = self.build_node_roles(nodes, assignments)
        role_result = {}
        for feature in self.FEATURES:
            node_id = assignments.get(feature["id"])
            if not node_id:
                continue
            for role in self.FEATURE_SERVICE_ORDER.get(feature["id"], feature["roles"]):
                role_result[role] = node_id
        return self._plan_result(nodes, assignments, role_result, node_roles, role_estimates=role_estimates)

    def _plan_result(
        self,
        nodes: list[dict],
        feature_assignments: dict[str, str],
        role_assignments: dict[str, str],
        node_roles: dict[str, list[str]],
        *,
        role_estimates: dict[str, dict] | None = None,
    ) -> dict:
        node_estimates = {
            node["node_id"]: self.estimate_node_usage(
                node, node_roles.get(node["node_id"], []), role_estimates=role_estimates
            )
            for node in nodes
        }
        return {
            "features": self.get_features(),
            "feature_assignments": feature_assignments,
            "role_assignments": role_assignments,
            "node_roles": node_roles,
            "node_estimates": node_estimates,
            "fits_all": all(est["fits"] for est in node_estimates.values()),
        }
