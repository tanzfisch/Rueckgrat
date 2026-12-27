from __future__ import annotations

import ipaddress
import json
import os
import re
from app.utils.storage_retention import STORAGE_SETTING_DEFAULTS
from pathlib import Path
from urllib.parse import urlparse


class StackRenderer:
    """Renders local-build docker compose files, .env, and infrastructure.json for a cluster node."""

    DEFAULT_SOURCE_URL = "https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/master.tar.gz"
    VALID_ROLES = (
        "hub",
        "image_gen",
        "tts",
        "stt",
        "embedding",
        "decision",
        "cameras",
        "llama",
        "instruct_llama",
        "sandbox",
    )
    NODE_ROLES = (
        "image_gen",
        "tts",
        "stt",
        "embedding",
        "decision",
        "cameras",
        "llama",
        "instruct_llama",
        "sandbox",
    )
    VALID_GPU_BACKENDS = ("cpu", "nvidia", "amd")
    DEFAULT_TORCH_CUDA_INDEX = "cu128"
    DEFAULT_TORCH_ROCM_INDEX = "rocm6.3"

    REGISTRY_PATH_ENV = "RUECKGRAT_REGISTRY_PATH"
    CONTAINER_REGISTRY_PATH = Path("/app/data/registry.json")
    CONTAINER_MODELS_DIR = "/models"

    DEFAULT_MODELS = {
        "llama": "cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L",
        "instruct_llama": "Qwen3-4B-Instruct-2507-Q4_K_M",
        "tts": "chatterbox_multilingual",
        "image_sfw": "DreamShaperXL_Turbo_V2-SFW",
        "image_nsfw": "lustifyNSFWCheckpoint_zenithV9",
        "camera_detection": "camera-detection",     # #315 the person and animal detector, D-FINE-S
    }

    ROLE_FIXED_MODELS = {
        "stt": ("faster-whisper-medium", "faster-whisper-small"),
        "embedding": ("bge-small-en-v1.5",),
        "decision": ("laya",),
        "cameras": ("camera-faces", "camera-audio", "camera-fire"),   # #315 the faces apart from the chosen detector
    }
    FACEID_ADAPTER_MODEL = "faceid-plusv2-sdxl"
    HF_HOST = "huggingface.co"

    LLAMA_DEFAULTS = {
        "max_context": 4096,
        "gpu_layers": -1,
        "flash_attn": "on",
        "temp": 0.7,
        "n_parallel": 2,
        "extra_args": "",
    }

    INSTRUCT_DEFAULTS = {
        "max_context": 16384,
        "gpu_layers": -1,
        "flash_attn": "on",
        "temp": 0.0,
        "n_parallel": 2,
        "extra_args": "--cache-type-k q8_0 --cache-type-v q8_0",
    }

    NODE_DEFAULTS = {
        "host_models_dir": "/var/lib/Rueckgrat/models",
        "node_port": 8001,
        "llama_server_port": 8080,
        "instruct_server_port": 8081,
        "stt_workers": 4,
    }

    CLUSTER_ADVANCED_DEFAULTS = {
        "hub_port": 14223,
        "signup_mode": "invite",
        "maintenance_start": "02:00",
        "maintenance_end": "05:00",
        "maintenance_batch": 50,
        "maintenance_interval": 15,
        "maintenance_small_batch": 10,
        "tasks_max": 20,
        "tasks_min_interval": 15,
        "file_share": "none",
        "file_share_exclude": ".venv,venv,__pycache__,node_modules,.mypy_cache,.pytest_cache,.ruff_cache,.tox,.nox,.gradle,.cache",
        "smb_port": 445,
        "nomad_url": "",
        "nomad_meilisearch_port": "",
        "nomad_enabled": "",
        "hub_fetch_allow": "",
        "hub_docs": "false",
        "job_worker_calls": 1000,
        "job_worker_minutes": 480,
        "job_worker_json": "true",
        "sandbox_runtime": "runsc",
        "sandbox_idle_minutes": 1440,
        "sandbox_backup_max_mb": 0,
        "index_max_kb": 256,
        **STORAGE_SETTING_DEFAULTS,
        "camera_detection": "true",
        "go2rtc_api_port": 1984,
        "caddy_enabled": "true",
        "caddy_http_port": 80,
        "caddy_https_port": 443,
        "caddy_host": "rueckgrat.hub",
        "caddy_extra_hosts": "",
        "cloudflare_enabled": "false",
        "cloudflare_hostname": "",
        # node that runs cloudflared; "" (or the hub node's id) means the hub node
        "cloudflare_node_id": "",
        # #339 the self-hosted Matrix homeserver (Tuwunel) next to the hub, and the port Matrix clients reach it on
        "matrix_enabled": "false",
        "matrix_server_name": "rueckgrat.local",
        "matrix_port": 6167,
        # #338 Proton Mail Bridge next to the hub (IMAP/SMTP bound to 127.0.0.1 on host; hub uses protonmail_bridge:143/25)
        "protonmail_enabled": "false",
        "protonmail_imap_port": 1143,
        "protonmail_smtp_port": 1025,
    }

    AGENT_RESERVED_PORT = 8443

    # Project NOMAD (offline knowledge) is an external server Rückgrat only connects to: its Command Center
    # (NOMAD_URL, port 8080 unless changed) and Meilisearch next to it (NOMAD_MEILISEARCH_PORT, 8600 unless changed).
    NOMAD_DEFAULT_PORT = 8080
    NOMAD_MEILISEARCH_DEFAULT_PORT = 8600

    def __init__(self, registry_path: Path | None = None) -> None:
        self._registry_path = Path(registry_path) if registry_path is not None else None
        self._registry = self._load_registry()

    def _registry_candidates(self) -> list[Path]:
        if self._registry_path is not None:
            return [self._registry_path]
        candidates: list[Path] = []
        env_path = os.environ.get(self.REGISTRY_PATH_ENV, "").strip()
        if env_path:
            candidates.append(Path(env_path))
        candidates.append(self.CONTAINER_REGISTRY_PATH)
        candidates.append(Path(__file__).resolve().parents[3] / "node" / "data" / "registry.json")
        return candidates

    def _load_registry(self) -> dict:
        for candidate in self._registry_candidates():
            try:
                if not candidate.is_file():
                    continue
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                return data
        return {}

    def get_registry(self) -> dict:
        return self._registry

    @classmethod
    def validate_models_dir(cls, raw: str | None) -> str:
        """Validates a host models directory path (must be a clean absolute POSIX path without '..')."""
        value = str(raw or "").strip()
        if not value:
            return cls.NODE_DEFAULTS["host_models_dir"]
        if "\x00" in value or "\n" in value or "\r" in value:
            raise ValueError("Models directory must not contain control characters")
        if not value.startswith("/"):
            raise ValueError("Models directory must be an absolute path starting with '/'")
        parts = [seg for seg in value.split("/") if seg]
        if not parts:
            raise ValueError("Models directory must not be '/'")
        if any(seg in ("..", ".") for seg in parts):
            raise ValueError("Models directory must not contain '.' or '..' segments")
        return "/" + "/".join(parts)

    def model_requires_hf_token(self, model_id: str) -> bool:
        """Returns True if registry metadata marks the model as gated / requiring an HF token."""
        entry = self._registry.get((model_id or "").strip())
        if not isinstance(entry, dict):
            return False
        if entry.get("requires_hf_token") or entry.get("gated"):
            return True
        text = f"{entry.get('comment') or ''} {entry.get('description') or ''}".lower()
        return any(marker in text for marker in ("gated", "hugging face login", "hf_token"))

    @classmethod
    def _is_hf_url(cls, url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return host == cls.HF_HOST or host.endswith("." + cls.HF_HOST)

    def resolve_required_models(self, roles: list[str], models: dict | None = None) -> list[str]:
        """Resolves the ordered, deduplicated list of registry model IDs needed for a node's roles."""
        if not self._registry:
            return []
        resolved_models = self._resolve_models(models)
        requested: list[str] = []
        role_set = set(roles)
        if "llama" in role_set:
            requested.append(resolved_models["llama"])
        if "instruct_llama" in role_set:
            requested.append(resolved_models["instruct_llama"])
        if "tts" in role_set:
            requested.append(resolved_models["tts"])
        if "cameras" in role_set:
            requested.append(resolved_models["camera_detection"])
        if "image_gen" in role_set:
            img_models = [resolved_models["image_sfw"], resolved_models["image_nsfw"]]
            requested.extend(img_models)
            if self.FACEID_ADAPTER_MODEL in self._registry and any(
                isinstance(self._registry.get(mid), dict) and self._registry[mid].get("faceid")
                for mid in img_models
            ):
                requested.append(self.FACEID_ADAPTER_MODEL)
        for fixed_role, fixed_ids in self.ROLE_FIXED_MODELS.items():
            if fixed_role in role_set:
                requested.extend(fixed_ids)

        ordered: list[str] = []
        visited: set[str] = set()

        def visit(model_id: str) -> None:
            mid = (model_id or "").strip()
            if not mid or mid in visited:
                return
            entry = self._registry.get(mid)
            if not isinstance(entry, dict):
                return
            visited.add(mid)
            for dep in entry.get("requires") or []:
                if isinstance(dep, str):
                    visit(dep)
            ordered.append(mid)

        for mid in requested:
            visit(mid)
        return ordered

    def resolve_model_downloads(self, roles: list[str], models: dict | None = None) -> list[dict]:
        """Expands required registry models into concrete file download descriptors for the node agent."""
        downloads: list[dict] = []
        seen_paths: set[str] = set()
        for model_id in self.resolve_required_models(roles, models):
            entry = self._registry.get(model_id)
            if not isinstance(entry, dict):
                continue
            install_path = str(entry.get("install_path") or "").strip().strip("/")
            for item in entry.get("files") or []:
                if not isinstance(item, dict):
                    continue
                source = str(item.get("source") or "").strip()
                if not source:
                    continue
                sub_path = str(item.get("path") or "").strip().strip("/")
                filename = os.path.basename(urlparse(source).path)
                if not filename:
                    continue
                rel_parts = [part for part in (install_path, sub_path, filename) if part]
                rel_path = "/".join(rel_parts)
                if rel_path in seen_paths:
                    continue
                seen_paths.add(rel_path)
                downloads.append({
                    "model_id": model_id,
                    "url": source,
                    "rel_path": rel_path,
                    "use_hf_auth": self._is_hf_url(source),
                })
        return downloads

    def resolve_model_file(self, model_name: str, container_models_dir: str = CONTAINER_MODELS_DIR) -> str:
        """Resolves a registry LLM model name to its container .gguf path."""
        key = (model_name or "").strip()
        if not key:
            return ""
        entry = self._registry.get(key)
        if not isinstance(entry, dict):
            return ""
        install_path = str(entry.get("install_path") or "").strip().strip("/")
        if not install_path:
            return ""
        llama_block = entry.get("llama") if isinstance(entry.get("llama"), dict) else {}
        rel_file = str(llama_block.get("model_file") or "").strip()
        if not rel_file:
            for item in entry.get("files") or []:
                if not isinstance(item, dict):
                    continue
                source = str(item.get("source") or "")
                if not source.endswith(".gguf"):
                    continue
                sub_path = str(item.get("path") or "").strip().strip("/")
                filename = source.split("/")[-1]
                rel_file = f"{sub_path}/{filename}" if sub_path else filename
                break
        if not rel_file:
            return ""
        base = container_models_dir.rstrip("/")
        return f"{base}/{install_path}/{rel_file.lstrip('/')}"

    def get_model_llama_defaults(self, model_name: str) -> dict:
        entry = self._registry.get((model_name or "").strip())
        if not isinstance(entry, dict):
            return {}
        llama_block = entry.get("llama")
        return dict(llama_block) if isinstance(llama_block, dict) else {}

    def resolve_llama_tuning(self, model_name: str, overrides: dict | None, *, instruct: bool) -> dict:
        """Precedence: per-node override > registry llama block > default."""
        base = dict(self.INSTRUCT_DEFAULTS if instruct else self.LLAMA_DEFAULTS)
        reg_llama = self.get_model_llama_defaults(model_name)
        node_ov = overrides if isinstance(overrides, dict) else {}
        resolved: dict = {}
        for key, default_val in base.items():
            raw = node_ov.get(key)
            if raw is None or (isinstance(raw, str) and raw.strip() == ""):
                raw = reg_llama.get(key)
            if raw is None or (isinstance(raw, str) and raw.strip() == ""):
                raw = default_val
            resolved[key] = raw
        return resolved

    def _service_block(self, cluster_advanced: dict | None, service: str) -> dict:
        adv = cluster_advanced if isinstance(cluster_advanced, dict) else {}
        services = adv.get("service_settings")
        block = services.get(service) if isinstance(services, dict) else None
        return block if isinstance(block, dict) else {}

    def _service_runtime(self, node_runtime: dict, cluster_advanced: dict | None) -> dict:
        """LLM / instruct ports and STT workers are service settings: cluster value > legacy node value > default."""
        out = dict(node_runtime)
        for service, key in (("llama", "llama_server_port"), ("instruct_llama", "instruct_server_port"), ("stt", "stt_workers")):
            if self._service_saved(cluster_advanced, service):
                out[key] = self.NODE_DEFAULTS[key]
            raw = self._service_block(cluster_advanced, service).get(key)
            if raw is None or (isinstance(raw, str) and raw.strip() == ""):
                continue
            try:
                parsed = int(raw)
            except (TypeError, ValueError):
                continue
            if parsed > 0:
                out[key] = parsed
        return out

    def _service_tuning_overrides(self, service: str, node_overrides, cluster_advanced: dict | None):
        block = self._service_block(cluster_advanced, service)
        tuning = {k: v for k, v in block.items() if k in self.LLAMA_DEFAULTS}
        if self._service_saved(cluster_advanced, service):
            return tuning
        return tuning if tuning else node_overrides

    def _service_saved(self, cluster_advanced: dict | None, service: str) -> bool:
        """True once the service's settings were saved at cluster level (legacy node values no longer apply)."""
        adv = cluster_advanced if isinstance(cluster_advanced, dict) else {}
        services = adv.get("service_settings")
        return isinstance(services, dict) and isinstance(services.get(service), dict)

    def _resolve_node_runtime(self, node_settings: dict | None) -> dict:
        ov = node_settings if isinstance(node_settings, dict) else {}
        out = dict(self.NODE_DEFAULTS)
        for key, default_val in self.NODE_DEFAULTS.items():
            raw = ov.get(key)
            if raw is None or (isinstance(raw, str) and raw.strip() == ""):
                continue
            if isinstance(default_val, int):
                try:
                    out[key] = int(raw)
                except (TypeError, ValueError):
                    pass
            else:
                out[key] = str(raw).strip()
        return out

    @classmethod
    def normalize_nomad_url(cls, raw: str | None) -> str:
        """NOMAD's address as http(s)://host[:port] without a path.
        A bare host or IP gets the Command Center port 8080. "" stays ""."""
        text = "".join(str(raw or "").split())
        if not text:
            return ""
        if not re.match(r"https?://", text, re.IGNORECASE):
            text = "http://" + text
        parsed = urlparse(text)
        host = parsed.hostname
        if not host:
            return ""
        try:
            port = parsed.port
        except ValueError:
            return ""
        if ":" in host:
            host = f"[{host}]"
        if port is None:
            port = cls.NOMAD_DEFAULT_PORT
        return f"{parsed.scheme.lower()}://{host}:{port}"

    @classmethod
    def nomad_url_for_host(cls, host: str) -> str:
        host = str(host or "").strip()
        if not host:
            return ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{cls.NOMAD_DEFAULT_PORT}"

    def resolve_nomad(self, cluster_advanced: dict | None) -> dict:
        """The NOMAD the hub should use: enabled, url, meilisearch_port. Older settings that pointed NOMAD at a
        paired node (nomad_source "node") keep that node's address (nomad_node_url, filled in by ClusterManager)
        only as long as they have no nomad_url."""
        adv = cluster_advanced if isinstance(cluster_advanced, dict) else {}
        enabled_raw = str(adv.get("nomad_enabled") or "").strip().lower()
        url = self.normalize_nomad_url(adv.get("nomad_url"))
        if not url and str(adv.get("nomad_source") or "").strip().lower() == "node":
            url = self.normalize_nomad_url(adv.get("nomad_node_url"))
        if enabled_raw:
            enabled = enabled_raw in ("true", "1", "yes", "on")
        else:
            enabled = bool(url)
        if not enabled:
            url = ""
        port_text = str(adv.get("nomad_meilisearch_port") or "").strip()
        meili_port = int(port_text) if port_text.isdigit() else self.NOMAD_MEILISEARCH_DEFAULT_PORT
        return {
            "enabled": enabled,
            "url": url,
            "meilisearch_port": meili_port,
        }

    # a Cloudflare tunnel token is base64 JSON ({"a": ...}), so it starts with eyJ; a pasted install command
    # (cloudflared.exe service install eyJ..., sudo cloudflared service install eyJ..., docker run ... --token eyJ...)
    # contains it as one word, possibly quoted
    CLOUDFLARE_TUNNEL_TOKEN_RE = re.compile(r"eyJ[A-Za-z0-9+/_-]+={0,2}")

    @classmethod
    def extract_cloudflare_tunnel_token(cls, raw) -> str:
        """The tunnel token itself when raw is (or contains) an eyJ... token, e.g. a pasted Cloudflare install
        command; otherwise raw stripped, so other values are kept as entered."""
        text = "" if raw is None else str(raw)
        match = cls.CLOUDFLARE_TUNNEL_TOKEN_RE.search(text)
        return match.group(0) if match else text.strip()

    def _resolve_cluster_advanced(self, cluster_advanced: dict | None) -> dict:
        ov = cluster_advanced if isinstance(cluster_advanced, dict) else {}
        out = dict(self.CLUSTER_ADVANCED_DEFAULTS)
        for key, default_val in self.CLUSTER_ADVANCED_DEFAULTS.items():
            raw = ov.get(key)
            if raw is None or (isinstance(raw, str) and raw.strip() == ""):
                continue
            if isinstance(default_val, int):
                try:
                    out[key] = int(raw)
                except (TypeError, ValueError):
                    pass
            else:
                out[key] = str(raw).strip()
        if isinstance(ov.get("service_settings"), dict):
            out["service_settings"] = ov["service_settings"]
        out["hf_token"] = str(ov.get("hf_token") or "").strip()
        out["cloudflare_tunnel_token"] = self.extract_cloudflare_tunnel_token(ov.get("cloudflare_tunnel_token"))
        out["matrix_registration_token"] = str(ov.get("matrix_registration_token") or "").strip()
        out["hub_secret_key"] = str(ov.get("hub_secret_key") or "").strip()
        out["node_auth_token"] = str(ov.get("node_auth_token") or "").strip()
        out["llama_api_key"] = str(ov.get("llama_api_key") or "").strip()
        # older paired-node NOMAD settings: keep the address ClusterManager filled in for resolve_nomad
        for key in ("nomad_source", "nomad_node_url"):
            if ov.get(key):
                out[key] = str(ov[key]).strip()
        return out

    @staticmethod
    def _extract_hostname(url: str) -> str:
        text = (url or "").strip()
        if not text:
            return ""
        parsed = urlparse(text if "://" in text else f"https://{text}")
        return (parsed.hostname or "").strip()

    def collect_caddy_hosts(
        self,
        *,
        cluster_advanced: dict | None = None,
        hub_url: str = "",
        cluster_nodes: list[dict] | None = None,
    ) -> list[str]:
        adv = self._resolve_cluster_advanced(cluster_advanced)
        candidates: list[str] = [
            str(adv.get("caddy_host") or "rueckgrat.hub").strip(),
            "localhost",
            "127.0.0.1",
        ]
        hub_host = self._extract_hostname(hub_url)
        if hub_host:
            candidates.append(hub_host)
        for node in cluster_nodes or []:
            roles = node.get("roles") or []
            if node.get("mode") == "hub" or "hub" in roles:
                ip = str(node.get("ip") or "").strip()
                if ip:
                    candidates.append(ip)
                hostname = str(node.get("hostname") or "").strip()
                if hostname:
                    candidates.append(hostname)
        extra = str(adv.get("caddy_extra_hosts") or "")
        for item in re.split(r"[\s,;]+", extra):
            token = item.strip()
            if token:
                candidates.append(token)
        seen: set[str] = set()
        hosts: list[str] = []
        for host in candidates:
            cleaned = host.strip().rstrip(".")
            if not cleaned:
                continue
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                hosts.append(cleaned)
        return hosts

    def caddy_cert_san(self, hosts: list[str]) -> str:
        entries: list[str] = []
        for host in hosts:
            try:
                ipaddress.ip_address(host)
                entries.append(f"IP:{host}")
            except ValueError:
                entries.append(f"DNS:{host}")
        return ",".join(entries)

    def _resolve_models(self, models: dict | None) -> dict:
        ov = models if isinstance(models, dict) else {}
        out = dict(self.DEFAULT_MODELS)
        if "chatterbox_multilingual" not in self._registry and "chatterbox" in self._registry:
            out["tts"] = "chatterbox"
        for key in out:
            val = ov.get(key)
            if isinstance(val, str) and val.strip():
                out[key] = val.strip()
        return out

    def validate_roles(self, roles: list[str]) -> list[str]:
        cleaned: list[str] = []
        for role in roles:
            name = str(role).strip().lower()
            if name not in self.VALID_ROLES:
                raise ValueError(f"Unknown role: {role}")
            if name not in cleaned:
                cleaned.append(name)
        return cleaned

    def torch_cuda_index(self, cuda_version: str | None) -> str:
        version = str(cuda_version or "").strip()
        if version.startswith(("12.8", "12.9", "13.")):
            return "cu128"
        if version.startswith(("12.6", "12.7")):
            return "cu126"
        if version.startswith(("12.4", "12.5")):
            return "cu124"
        if re.fullmatch(r"12\.[123](\..*)?", version):
            return "cu121"
        if version.startswith("11."):
            return "cu118"
        return self.DEFAULT_TORCH_CUDA_INDEX

    def torch_rocm_index(self, amd_gfx: str | None = None, gpus: list[dict] | None = None) -> str:
        gfx = str(amd_gfx or "").strip().lower()
        if gfx:
            if gfx.startswith("gfx120"):
                return "rocm6.4"
            return self.DEFAULT_TORCH_ROCM_INDEX
        for gpu in gpus or []:
            if not isinstance(gpu, dict):
                continue
            name = str(gpu.get("name") or "").lower()
            if any(token in name for token in ("navi 4", "rx 9060", "rx 9070", "r9700", "gfx120")):
                return "rocm6.4"
        return self.DEFAULT_TORCH_ROCM_INDEX

    def validate_gpu_backend(self, backend: str | None) -> str:
        value = (backend or "cpu").strip().lower()
        if value not in self.VALID_GPU_BACKENDS:
            raise ValueError(f"Unknown GPU backend: {backend}")
        return value

    def render(
        self,
        *,
        revision: str,
        roles: list[str],
        gpu_backend: str,
        cluster_name: str,
        source_url: str,
        source_sha256: str = "",
        hub_url: str = "",
        models: dict | None = None,
        node_settings: dict | None = None,
        cluster_advanced: dict | None = None,
        cluster_nodes: list[dict] | None = None,
        current_node_id: str = "",
        caddy_cert_pem: str = "",
        caddy_key_pem: str = "",
        cluster_ca_cert_pem: str = "",
        node_tls_cert_pem: str = "",
        node_tls_key_pem: str = "",
        cuda_version: str = "",
        amd_gfx: str = "",
        gpus: list[dict] | None = None,
    ) -> dict:
        clean_roles = self.validate_roles(roles)
        backend = self.validate_gpu_backend(gpu_backend)
        resolved_source = (source_url or self.DEFAULT_SOURCE_URL).strip()
        resolved_models = self._resolve_models(models)
        resolved_adv = self._resolve_cluster_advanced(cluster_advanced)
        resolved_node = self._service_runtime(self._resolve_node_runtime(node_settings), resolved_adv)
        resolved_node["host_models_dir"] = self.validate_models_dir(resolved_node.get("host_models_dir"))
        nomad = self.resolve_nomad(resolved_adv)
        resolved_adv["nomad_url"] = nomad["url"]
        if not nomad["url"]:
            resolved_adv["nomad_meilisearch_port"] = ""

        has_hub = "hub" in clean_roles
        has_node = any(role in self.NODE_ROLES for role in clean_roles)
        has_cameras = "cameras" in clean_roles
        has_sandbox = "sandbox" in clean_roles
        has_llama = "llama" in clean_roles
        has_instruct = "instruct_llama" in clean_roles
        any_cluster_sandbox = has_sandbox or any(
            "sandbox" in [str(r).strip().lower() for r in (p.get("roles") or [])]
            for p in (cluster_nodes or [])
        )
        hub_local_sandbox = has_hub and (has_sandbox or not any_cluster_sandbox)

        services: list[str] = []
        volumes: list[str] = []

        has_caddy = has_hub and str(resolved_adv.get("caddy_enabled", "true")).lower() == "true"
        cf_enabled = str(resolved_adv.get("cloudflare_enabled", "false")).lower() == "true"
        cf_on_hub = self.cloudflare_runs_on_hub(resolved_adv, cluster_nodes)
        cf_target = self.resolve_cloudflare_node_id(resolved_adv, cluster_nodes)
        has_cloudflare = cf_enabled and (
            (has_hub and cf_on_hub)
            or (not has_hub and not cf_on_hub and bool(current_node_id) and current_node_id == cf_target)
        )
        # an old manual cloudflare_hub_addr is ignored: the address follows from where cloudflared runs
        if cf_enabled and not cf_on_hub:
            resolved_adv["cloudflare_hub_addr"] = self.hub_lan_address(cluster_nodes, hub_url) or "host-gateway"
        else:
            resolved_adv["cloudflare_hub_addr"] = "host-gateway"

        if has_hub:
            if has_caddy:
                services.append(self._render_caddy_service())
                volumes.extend(["caddy_data", "caddy_config"])
            services.append(self._render_hub_service(include_docker=not any_cluster_sandbox))
            volumes.extend(["hub_db", "hub_images", "hub_voices", "hub_files", "hub_smb"])
            if hub_local_sandbox:
                # the image of the contacts' sandbox containers: built on deploy, never started (scale 0)
                services.append(self._render_sandbox_image_service())
            if str(resolved_adv.get("file_share", "none")).lower() == "smb" and hub_local_sandbox:
                services.append(self._render_smb_service())
            if has_cloudflare:
                services.append(self._render_cloudflared_service(on_hub=True, has_caddy=has_caddy))
            if str(resolved_adv.get("matrix_enabled", "false")).lower() == "true":
                services.append(self._render_matrix_service())
                volumes.append("matrix_data")
            if str(resolved_adv.get("protonmail_enabled", "false")).lower() == "true":
                services.append(self._render_protonmail_service())
                volumes.append("protonmail_data")

        if has_node:
            services.append(self._render_node_service(
                backend=backend,
                host_network=has_cameras,
                has_sandbox=has_sandbox,
                torch_cuda_index=self.torch_cuda_index(cuda_version),
                torch_rocm_index=self.torch_rocm_index(amd_gfx, gpus),
            ))
            volumes.extend(["node_images", "node_voices"])
            if has_sandbox and not hub_local_sandbox:
                services.append(self._render_sandbox_image_service())

        if has_llama:
            services.append(self._render_llama_service(backend=backend, instruct=False))

        if has_instruct:
            services.append(self._render_llama_service(backend=backend, instruct=True))

        if has_cloudflare and not has_hub:
            services.append(self._render_cloudflared_service(on_hub=False, has_caddy=False))

        compose_parts = ["services:\n"]
        if services:
            compose_parts.append("\n".join(services))
        else:
            compose_parts.append("  {}\n")

        if volumes:
            compose_parts.append("\nvolumes:\n")
            for vol in volumes:
                compose_parts.append(f"  {vol}:\n")

        env_file = self._render_env_file(
            roles=clean_roles,
            backend=backend,
            cluster_name=cluster_name,
            models=resolved_models,
            node_settings=node_settings,
            node_runtime=resolved_node,
            cluster_advanced=resolved_adv,
            cluster_nodes=cluster_nodes,
            torch_cuda_index=self.torch_cuda_index(cuda_version),
            torch_rocm_index=self.torch_rocm_index(amd_gfx, gpus),
            has_cluster_ca=bool(cluster_ca_cert_pem),
            has_node_tls=bool(node_tls_cert_pem and node_tls_key_pem),
        )
        extra_files = self._render_extra_files(
            has_hub=has_hub,
            has_node=has_node,
            hub_url=hub_url,
            models=resolved_models,
            node_settings=node_settings,
            node_runtime=resolved_node,
            cluster_advanced=resolved_adv,
            cluster_nodes=cluster_nodes,
            current_node_id=current_node_id,
            roles=clean_roles,
            caddy_cert_pem=caddy_cert_pem,
            caddy_key_pem=caddy_key_pem,
            cluster_ca_cert_pem=cluster_ca_cert_pem,
            node_tls_cert_pem=node_tls_cert_pem,
            node_tls_key_pem=node_tls_key_pem,
        )

        return {
            "revision": revision,
            "compose_yml": "".join(compose_parts),
            "env_file": env_file,
            "extra_files": extra_files,
            "source_url": resolved_source,
            "source_sha256": (source_sha256 or "").strip(),
            "models_dir": resolved_node["host_models_dir"],
            "model_downloads": self.resolve_model_downloads(clean_roles, resolved_models),
            "hf_token": resolved_adv["hf_token"],
        }

    def _render_caddy_service(self) -> str:
        return (
            "  caddy:\n"
            "    container_name: rueckgrat_caddy\n"
            "    image: caddy:latest\n"
            "    ports:\n"
            "      - \"${CADDY_HTTP_PORT:-80}:80\"\n"
            "      - \"${CADDY_HTTPS_PORT:-443}:443\"\n"
            "      - \"127.0.0.1:2019:2019\"\n"
            "    volumes:\n"
            "      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro\n"
            "      - ./caddy/certs:/etc/caddy/certs:ro\n"
            "      - caddy_data:/data\n"
            "      - caddy_config:/config\n"
            "    environment:\n"
            "      HUB_PORT: ${HUB_PORT:-14223}\n"
            "    depends_on:\n"
            "      - hub\n"
            "    restart: unless-stopped\n"
        )

    @staticmethod
    def _is_hub_node(node: dict) -> bool:
        return node.get("mode") == "hub" or "hub" in (node.get("roles") or [])

    def resolve_cloudflare_node_id(self, cluster_advanced: dict | None, cluster_nodes: list[dict] | None) -> str:
        """The node that runs cloudflared while the Cloudflare tunnel is enabled, "" when it is disabled.
        cloudflare_node_id "", the hub node's own id, or the id of a node that is no longer paired all mean
        the hub node, so the tunnel keeps running somewhere instead of disappearing."""
        adv = cluster_advanced if isinstance(cluster_advanced, dict) else {}
        if str(adv.get("cloudflare_enabled", "false")).strip().lower() != "true":
            return ""
        nodes = [n for n in (cluster_nodes or []) if isinstance(n, dict)]
        hub = next((n for n in nodes if self._is_hub_node(n)), None)
        hub_id = str(hub.get("node_id") or "") if hub else ""
        wanted = str(adv.get("cloudflare_node_id") or "").strip()
        if not wanted or wanted == hub_id:
            return hub_id
        if any(str(n.get("node_id") or "") == wanted for n in nodes):
            return wanted
        return hub_id

    def cloudflare_runs_on_hub(self, cluster_advanced: dict | None, cluster_nodes: list[dict] | None) -> bool:
        """True when cloudflared runs on the hub node (the default)."""
        nodes = [n for n in (cluster_nodes or []) if isinstance(n, dict)]
        target = self.resolve_cloudflare_node_id(cluster_advanced, nodes)
        hub = next((n for n in nodes if self._is_hub_node(n)), None)
        return hub is None or target == str(hub.get("node_id") or "")

    def hub_lan_address(self, cluster_nodes: list[dict] | None, hub_url: str = "") -> str:
        """The hub machine's LAN address as other nodes reach it: the hub node's agent address, else the
        hub_url host. Loopback addresses are skipped; "" when nothing usable is known."""
        loopback = ("127.0.0.1", "localhost", "::1")
        nodes = [n for n in (cluster_nodes or []) if isinstance(n, dict)]
        hub = next((n for n in nodes if self._is_hub_node(n)), None)
        candidates = []
        if hub is not None:
            candidates.append(str(hub.get("ip") or "").strip())
        candidates.append(self._extract_hostname(hub_url))
        for candidate in candidates:
            if candidate and candidate not in loopback:
                return candidate
        if hub is not None:
            hostname = str(hub.get("hostname") or "").strip()
            if hostname:
                return hostname
        return ""

    def _render_sandbox_image_service(self) -> str:
        """#227 the image of the contacts' sandbox containers and of the hub's reader and backup containers
        (SandboxVolume.SANDBOX_IMAGE). scale 0: docker compose up --build builds it with the stack but starts no
        container, the hub starts the sandbox containers itself"""
        return (
            "  # the contacts' sandbox image, built only (scale 0), the hub starts its containers itself\n"
            "  sandbox:\n"
            "    image: rueckgrat-sandbox:latest\n"
            "    build:\n"
            "      context: ${RUECKGRAT_SRC_DIR}/rueckgrat/sandbox\n"
            "      dockerfile: Dockerfile\n"
            "    scale: 0\n"
        )

    def _render_smb_service(self) -> str:
        """#225 the contacts' files as SMB shares (HUB_FILE_SHARE=smb): samba next to the hub, its users and shares
        from the hub in the volume hub_smb, the contacts' volumes in docker's volumes folder"""
        return (
            "  smb:\n"
            "    container_name: rueckgrat_smb\n"
            "    build:\n"
            "      context: ${RUECKGRAT_SRC_DIR}/rueckgrat/smb\n"
            "      dockerfile: Dockerfile\n"
            "    ports:\n"
            '      - "0.0.0.0:${HUB_SMB_PORT:-445}:445"\n'
            "    volumes:\n"
            "      - hub_smb:/state\n"
            "      - ${HUB_SMB_VOLUMES:-/var/lib/docker/volumes}:/volumes\n"
            "    depends_on:\n"
            "      - hub\n"
            "    restart: unless-stopped\n"
        )

    def _render_matrix_service(self) -> str:
        """#339 the self-hosted Matrix homeserver (Tuwunel) next to the hub: its database in the volume matrix_data, its
        client port published for Matrix clients (Element), the hub reaches it as http://matrix:6167. registration only
        with the registration token. stop_grace_period: an upgrade's database migration must not be killed"""
        return (
            '  # the self-hosted Matrix homeserver (#339)\n'
            '  matrix:\n'
            '    container_name: rueckgrat_matrix\n'
            '    image: ghcr.io/matrix-construct/tuwunel:latest\n'
            '    ports:\n'
            '      - "0.0.0.0:${MATRIX_PORT:-6167}:6167"\n'
            '    volumes:\n'
            '      - matrix_data:/var/lib/tuwunel\n'
            '    environment:\n'
            '      TUWUNEL_SERVER_NAME: ${MATRIX_SERVER_NAME:-rueckgrat.local}\n'
            '      TUWUNEL_DATABASE_PATH: /var/lib/tuwunel\n'
            '      TUWUNEL_ADDRESS: 0.0.0.0\n'
            '      TUWUNEL_PORT: 6167\n'
            '      TUWUNEL_ALLOW_REGISTRATION: "true"\n'
            '      TUWUNEL_REGISTRATION_TOKEN: ${MATRIX_REGISTRATION_TOKEN:-}\n'
            '      TUWUNEL_ALLOW_FEDERATION: "false"\n'
            '    stop_grace_period: 30m\n'
            '    restart: unless-stopped\n'
        )

    def _render_protonmail_service(self) -> str:
        """#338 Proton Mail Bridge (shenxn/protonmail-bridge) next to the hub: account state in protonmail_data (/root),
        socat inside the container exposes IMAP on 143 and SMTP on 25 on the compose network (protonmail_bridge:143/25).
        Host ports bind to 127.0.0.1 only for safety."""
        return (
            '  # Proton Mail Bridge (#338)\n'
            '  protonmail_bridge:\n'
            '    container_name: rueckgrat_protonmail_bridge\n'
            '    image: shenxn/protonmail-bridge:latest\n'
            '    ports:\n'
            '      - "127.0.0.1:${PROTONMAIL_IMAP_PORT:-1143}:143/tcp"\n'
            '      - "127.0.0.1:${PROTONMAIL_SMTP_PORT:-1025}:25/tcp"\n'
            '    volumes:\n'
            '      - protonmail_data:/root\n'
            '    restart: unless-stopped\n'
        )

    def _render_cloudflared_service(self, *, on_hub: bool, has_caddy: bool) -> str:
        lines = [
            "  cloudflared:\n",
            "    container_name: rueckgrat_cloudflared\n",
            "    image: cloudflare/cloudflared:latest\n",
            "    command: tunnel --no-autoupdate run\n",
            "    environment:\n",
            "      TUNNEL_TOKEN: ${CLOUDFLARE_TUNNEL_TOKEN:-}\n",
            "    extra_hosts:\n",
            '      - "${HUB_HOST:-rueckgrat.hub}:${CLOUDFLARE_HUB_ADDR:-host-gateway}"\n',
        ]
        if on_hub:
            # on another node caddy and the hub run elsewhere, so there is nothing local to wait for
            dep = "caddy" if has_caddy else "hub"
            lines.extend(["    depends_on:\n", f"      - {dep}\n"])
        lines.append("    restart: unless-stopped\n")
        return "".join(lines)

    def _render_caddyfile(self, hosts: list[str]) -> str:
        site_list = ", ".join(hosts) if hosts else "rueckgrat.hub, localhost"
        default_sni = hosts[0] if hosts else "rueckgrat.hub"
        return (
            "{\n"
            f"    default_sni {default_sni}\n"
            "    admin 0.0.0.0:2019 {\n"
            "        origins http://localhost:2019\n"
            "    }\n"
            "}\n\n"
            f"{site_list} {{\n"
            "    reverse_proxy /ws* http://hub:{$HUB_PORT} {\n"
            "        header_up Host {host}\n"
            "        header_up X-Real-IP {remote_host}\n"
            "        header_up X-Forwarded-For {remote_host}\n"
            "        header_up X-Forwarded-Proto {scheme}\n"
            "    }\n\n"
            "    tls /etc/caddy/certs/rueckgrat-caddy.cert /etc/caddy/certs/rueckgrat-caddy.key\n"
            "    reverse_proxy http://hub:{$HUB_PORT}\n"
            "}\n"
        )

    def _render_hub_service(self, *, include_docker: bool = True) -> str:
        docker_vol = "      - /var/run/docker.sock:/var/run/docker.sock\n" if include_docker else ""
        docker_grp = (
            "    group_add:\n"
            "      - \"${HOST_DOCKER_GID:-989}\"\n"
        ) if include_docker else ""
        return (
            "  hub:\n"
            "    container_name: rueckgrat_hub\n"
            "    build:\n"
            "      context: ${RUECKGRAT_SRC_DIR}/rueckgrat/hub\n"
            "      dockerfile: Dockerfile\n"
            "    ports:\n"
            "      - \"${HUB_PORT:-14223}:${HUB_PORT:-14223}\"\n"
            "    volumes:\n"
            "      - hub_db:/hub/db\n"
            "      - hub_images:/hub/images\n"
            "      - hub_voices:/hub/voices\n"
            "      - hub_files:/hub/files\n"
            "      - hub_smb:/hub/smb\n"
            "      - ${RUECKGRAT_SRC_DIR}/characters:/hub/characters:ro\n"
            "      - ${RUECKGRAT_SRC_DIR}/changelog.md:/hub/changelog.md:ro\n"
            "      - ./config:/hub/config\n"
            "      - ${RUECKGRAT_SRC_DIR}/rueckgrat/client_common/rueckgrat_client/common:/hub/app/common\n"
            "      - ${RUECKGRAT_SRC_DIR}/rueckgrat/node/data/registry.json:/app/data/registry.json:ro\n"
            "      - ${HOST_MODELS_DIR:-/var/lib/Rueckgrat/models}:/hub/models\n"
            # #325 the hub machine's CUPS socket, for the print tool. the folder, not the socket: a host without CUPS
            # gets an empty folder instead of a folder named cups.sock, and a restarted CUPS makes a new socket
            "      - /run/cups:/run/cups\n"
            + docker_vol
            + docker_grp
            + "    environment:\n"
            "      SIGNUP_MODE: ${SIGNUP_MODE:-invite}\n"
            "      HUB_PORT: ${HUB_PORT:-14223}\n"
            "      HUB_SECRET_KEY: ${HUB_SECRET_KEY:-}\n"
            "      NODE_AUTH_TOKEN: ${NODE_AUTH_TOKEN:-}\n"
            "      CLUSTER_CA_CERT: ${CLUSTER_CA_CERT:-/hub/config/cluster-ca.crt}\n"
            "      RUECKGRAT_CLUSTER_NAME: ${RUECKGRAT_CLUSTER_NAME}\n"
            "      HUB_DOCS: ${HUB_DOCS:-false}\n"
            "      HUB_FILE_SHARE: ${HUB_FILE_SHARE:-none}\n"
            "      HUB_FILE_SHARE_EXCLUDE: ${HUB_FILE_SHARE_EXCLUDE:-}\n"
            "      HUB_SMB_PORT: ${HUB_SMB_PORT:-445}\n"
            "      HUB_FETCH_ALLOW: ${HUB_FETCH_ALLOW:-}\n"
            "      NOMAD_URL: ${NOMAD_URL:-}\n"
            "      NOMAD_MEILISEARCH_PORT: ${NOMAD_MEILISEARCH_PORT:-}\n"
            '      MATRIX_ENABLED: ${MATRIX_ENABLED:-false}\n'
            '      MATRIX_SERVER_NAME: ${MATRIX_SERVER_NAME:-rueckgrat.local}\n'
            '      MATRIX_PORT: ${MATRIX_PORT:-6167}\n'
            '      MATRIX_REGISTRATION_TOKEN: ${MATRIX_REGISTRATION_TOKEN:-}\n'
            '      PROTONMAIL_ENABLED: ${PROTONMAIL_ENABLED:-false}\n'
            '      PROTONMAIL_IMAP_PORT: ${PROTONMAIL_IMAP_PORT:-1143}\n'
            '      PROTONMAIL_SMTP_PORT: ${PROTONMAIL_SMTP_PORT:-1025}\n'
            "      HUB_MAINTENANCE_START: ${HUB_MAINTENANCE_START:-02:00}\n"
            "      HUB_MAINTENANCE_END: ${HUB_MAINTENANCE_END:-05:00}\n"
            "      HUB_MAINTENANCE_BATCH: ${HUB_MAINTENANCE_BATCH:-50}\n"
            "      HUB_MAINTENANCE_INTERVAL: ${HUB_MAINTENANCE_INTERVAL:-15}\n"
            "      HUB_MAINTENANCE_SMALL_BATCH: ${HUB_MAINTENANCE_SMALL_BATCH:-10}\n"
            "      HUB_TASKS_MAX: ${HUB_TASKS_MAX:-20}\n"
            "      HUB_TASKS_MIN_INTERVAL: ${HUB_TASKS_MIN_INTERVAL:-15}\n"
            "      HUB_JOB_WORKER_CALLS: ${HUB_JOB_WORKER_CALLS:-1000}\n"
            "      HUB_JOB_WORKER_MINUTES: ${HUB_JOB_WORKER_MINUTES:-480}\n"
            "      HUB_JOB_WORKER_JSON: ${HUB_JOB_WORKER_JSON:-true}\n"
            "      HUB_SANDBOX_RUNTIME: ${HUB_SANDBOX_RUNTIME:-runsc}\n"
            "      HUB_SANDBOX_IDLE_MINUTES: ${HUB_SANDBOX_IDLE_MINUTES:-1440}\n"
            "      HUB_SANDBOX_BACKUP_MAX_MB: ${HUB_SANDBOX_BACKUP_MAX_MB:-0}\n"
            "      HUB_INDEX_MAX_KB: ${HUB_INDEX_MAX_KB:-256}\n"
            "      LLAMA_SERVER_MAX_CONTEXT: ${LLAMA_SERVER_MAX_CONTEXT:-}\n"
            "      LLAMA_SERVER_N_PARALLEL: ${LLAMA_SERVER_N_PARALLEL:-}\n"
            "      IMAGE_MODEL_SFW: ${IMAGE_MODEL_SFW:-DreamShaperXL_Turbo_V2-SFW}\n"
            "      IMAGE_MODEL_NSFW: ${IMAGE_MODEL_NSFW:-lustifyNSFWCheckpoint_zenithV9}\n"
            "    extra_hosts:\n"
            "      - \"host.docker.internal:host-gateway\"\n"
            "    restart: unless-stopped\n"
            "    stdin_open: true\n"
            "    tty: true\n"
        )

    def _render_node_service(
        self, *, backend: str, host_network: bool, has_sandbox: bool = False, torch_cuda_index: str, torch_rocm_index: str
    ) -> str:
        lines = [
            "  node:",
            "    container_name: rueckgrat_node",
            "    build:",
            "      context: ${RUECKGRAT_SRC_DIR}/rueckgrat/node",
            "      dockerfile: Dockerfile",
            "      args:",
            "        INSTALL_IMAGE_GEN: ${INSTALL_IMAGE_GEN:-false}",
            "        INSTALL_TTS: ${INSTALL_TTS:-false}",
            "        INSTALL_STT: ${INSTALL_STT:-false}",
            "        INSTALL_EMBEDDING: ${INSTALL_EMBEDDING:-false}",
            "        INSTALL_DECISION: ${INSTALL_DECISION:-false}",
            "        INSTALL_CAMERAS: ${INSTALL_CAMERAS:-false}",
            "        INSTALL_LLAMA: ${INSTALL_LLAMA:-false}",
            "        INSTALL_INSTRUCT_LLAMA: ${INSTALL_INSTRUCT_LLAMA:-false}",
            "        INSTALL_SANDBOX: ${INSTALL_SANDBOX:-false}",
            "        TORCH_BACKEND: ${TORCH_BACKEND:-cpu}",
            f"        TORCH_CUDA_INDEX: ${{TORCH_CUDA_INDEX:-{torch_cuda_index}}}",
            f"        TORCH_ROCM_INDEX: ${{TORCH_ROCM_INDEX:-{torch_rocm_index}}}",
        ]
        if host_network:
            lines.append("    network_mode: host")
        else:
            lines.extend([
                "    ports:",
                "      - \"${NODE_PORT:-8001}:${NODE_PORT:-8001}\"",
            ])

        lines.extend([
            "    volumes:",
            "      - node_images:/node/images",
            "      - ./config:/node/config",
            "      - ${HOST_MODELS_DIR:-/var/lib/Rueckgrat/models}:/node/models",
            "      - node_voices:/node/voices",
            "      - ${RUECKGRAT_SRC_DIR}/rueckgrat/client_common/rueckgrat_client/common:/node/app/common",
        ])
        if has_sandbox:
            lines.append("      - /var/run/docker.sock:/var/run/docker.sock")
        lines.extend([
            "    environment:",
            "      NODE_PORT: ${NODE_PORT:-8001}",
            "      NODE_AUTH_TOKEN: ${NODE_AUTH_TOKEN:-}",
            "      NODE_TLS_CERT: ${NODE_TLS_CERT:-}",
            "      NODE_TLS_KEY: ${NODE_TLS_KEY:-}",
            "      LLAMA_API_KEY: ${LLAMA_API_KEY:-}",
            "      LLAMA_SERVER_HOST: " + ("127.0.0.1" if host_network else "llama-server"),
            "      INSTRUCT_SERVER_HOST: " + ("127.0.0.1" if host_network else "instruct-server"),
            "      LLAMA_SERVER_PORT: ${LLAMA_SERVER_PORT:-8080}",
            "      INSTRUCT_SERVER_PORT: ${INSTRUCT_SERVER_PORT:-8081}",
            "      HF_TOKEN: ${HF_TOKEN:-}",
            "      TTS_MODEL: ${TTS_MODEL:-chatterbox_multilingual}",
            "      STT_WORKERS: ${STT_WORKERS:-4}",
            "      CAMERA_DETECTION: ${CAMERA_DETECTION:-true}",
            "      CAMERA_DETECTION_MODEL: ${CAMERA_DETECTION_MODEL:-camera-detection}",
            "      GO2RTC_API_PORT: ${GO2RTC_API_PORT:-1984}",
        ])
        if has_sandbox:
            lines.extend([
                "      HUB_SANDBOX_RUNTIME: ${HUB_SANDBOX_RUNTIME:-runsc}",
                "      HUB_SANDBOX_IDLE_MINUTES: ${HUB_SANDBOX_IDLE_MINUTES:-1440}",
                "      HUB_SANDBOX_BACKUP_MAX_MB: ${HUB_SANDBOX_BACKUP_MAX_MB:-0}",
            ])

        if backend == "nvidia":
            lines.extend([
                "      NVIDIA_VISIBLE_DEVICES: all",
                "      PYTORCH_CUDA_ALLOC_CONF: expandable_segments:True",
                "    runtime: nvidia",
                "    deploy:",
                "      resources:",
                "        reservations:",
                "          devices:",
                "            - driver: nvidia",
                "              count: all",
                "              capabilities: [gpu]",
            ])
        elif backend == "amd":
            amd_groups = [
                "      - \"${HOST_AMD_VIDEO:-video}\"",
                "      - \"${HOST_AMD_RENDER:-render}\"",
            ]
            if has_sandbox:
                amd_groups.append("      - \"${HOST_DOCKER_GID:-989}\"")
            lines.extend([
                "      PYTORCH_HIP_ALLOC_CONF: expandable_segments:True",
                "    devices:",
                "      - /dev/kfd",
                "      - /dev/dri",
                "    group_add:",
                *amd_groups,
                "    ipc: host",
                "    security_opt:",
                "      - seccomp:unconfined",
            ])
        if has_sandbox and backend != "amd":
            lines.extend([
                "    group_add:",
                "      - \"${HOST_DOCKER_GID:-989}\"",
            ])

        lines.extend([
            "    stdin_open: true",
            "    tty: true",
            "    restart: unless-stopped",
        ])
        if not host_network:
            lines.extend([
                "    extra_hosts:",
                "      - \"host.docker.internal:host-gateway\"",
            ])
        return "\n".join(lines) + "\n"

    def _render_llama_service(self, *, backend: str, instruct: bool) -> str:
        name = "instruct-server" if instruct else "llama-server"
        container = "rueckgrat_instruct_server" if instruct else "rueckgrat_llama_server"
        prefix = "INSTRUCT_SERVER" if instruct else "LLAMA_SERVER"
        default_port = "8081" if instruct else "8080"
        default_ctx = "16384" if instruct else "32768"
        default_temp = "0.0" if instruct else "0.7"
        default_parallel = "2" if instruct else "4"

        lines = [
            f"  {name}:",
            f"    container_name: {container}",
            "    image: ghcr.io/ggml-org/llama.cpp:server-${LLAMA_SERVER_BACKEND:-cpu}",
            "    privileged: true",
            "    volumes:",
            "      - ${HOST_MODELS_DIR:-/var/lib/Rueckgrat/models}:/models",
            "    ports:",
            f"      - \"127.0.0.1:${{{prefix}_PORT:-{default_port}}}:${{{prefix}_PORT:-{default_port}}}\"",
            "    restart: unless-stopped",
            "    environment:",
            f"      LLAMA_ARG_MODEL: ${{{prefix}_MODEL:-}}",
            "      LLAMA_ARG_HOST: 0.0.0.0",
            "      LLAMA_ARG_API_KEY: ${LLAMA_API_KEY:-}",
            f"      LLAMA_ARG_PORT: ${{{prefix}_PORT:-{default_port}}}",
            f"      LLAMA_ARG_CTX_SIZE: ${{{prefix}_MAX_CONTEXT:-{default_ctx}}}",
            f"      LLAMA_ARG_N_GPU_LAYERS: ${{{prefix}_GPU_LAYERS:--1}}",
            f"      LLAMA_ARG_FLASH_ATTN: ${{{prefix}_FLASH_ATTN:-on}}",
            f"      LLAMA_ARG_TEMP: ${{{prefix}_TEMP:-{default_temp}}}",
            f"      LLAMA_ARG_N_PARALLEL: ${{{prefix}_N_PARALLEL:-{default_parallel}}}",
            "    entrypoint: [\"/bin/sh\", \"-c\"]",
            "    command:",
            f"      - \"exec /app/llama-server ${{{prefix}_EXTRA_ARGS:-}}\"",
            "    healthcheck:",
            f"      test: [\"CMD\", \"curl\", \"-f\", \"http://localhost:${{{prefix}_PORT:-{default_port}}}/health\"]",
        ]
        if backend == "nvidia":
            lines.append("    gpus: all")
        elif backend == "amd":
            lines.extend([
                "    devices:",
                "      - /dev/kfd",
                "      - /dev/dri",
                "    group_add:",
                "      - \"${HOST_AMD_VIDEO:-video}\"",
                "      - \"${HOST_AMD_RENDER:-render}\"",
                "    ipc: host",
                "    security_opt:",
                "      - seccomp:unconfined",
            ])
        return "\n".join(lines) + "\n"

    @staticmethod
    def _env_line(key: str, value) -> str:
        text = "" if value is None else str(value).replace("\r", "").replace("\n", " ")
        return f"{key}={text}"

    def _find_llama_node_settings(self, cluster_nodes: list[dict] | None) -> dict | None:
        for node in cluster_nodes or []:
            if "llama" in (node.get("roles") or []):
                settings = node.get("settings")
                return settings if isinstance(settings, dict) else {}
        return None

    def _render_env_file(
        self,
        *,
        roles: list[str],
        backend: str,
        cluster_name: str,
        models: dict,
        node_settings: dict | None,
        node_runtime: dict,
        cluster_advanced: dict,
        cluster_nodes: list[dict] | None,
        torch_cuda_index: str,
        torch_rocm_index: str,
        has_cluster_ca: bool = False,
        has_node_tls: bool = False,
    ) -> str:
        torch_backend = {"nvidia": "cuda", "amd": "rocm", "cpu": "cpu"}[backend]
        llama_backend = {"nvidia": "cuda", "amd": "rocm", "cpu": "cpu"}[backend]
        role_set = set(roles)
        ov = node_settings if isinstance(node_settings, dict) else {}

        llama_ov = ov.get("llama") if isinstance(ov.get("llama"), dict) else None
        if "llama" not in role_set and "hub" in role_set:
            peer_settings = self._find_llama_node_settings(cluster_nodes)
            if isinstance(peer_settings, dict) and isinstance(peer_settings.get("llama"), dict):
                llama_ov = peer_settings["llama"]

        llama_ov = self._service_tuning_overrides("llama", llama_ov, cluster_advanced)
        llama_tuning = self.resolve_llama_tuning(models["llama"], llama_ov, instruct=False)
        instruct_ov = ov.get("instruct_llama") if isinstance(ov.get("instruct_llama"), dict) else None
        instruct_ov = self._service_tuning_overrides("instruct_llama", instruct_ov, cluster_advanced)
        instruct_tuning = self.resolve_llama_tuning(models["instruct_llama"], instruct_ov, instruct=True)

        llama_model_path = self.resolve_model_file(models["llama"])
        instruct_model_path = self.resolve_model_file(models["instruct_llama"])

        flags = [
            self._env_line("RUECKGRAT_CLUSTER_NAME", cluster_name),
            self._env_line("HUB_PORT", cluster_advanced["hub_port"]),
            self._env_line("SIGNUP_MODE", cluster_advanced["signup_mode"]),
            self._env_line("HOST_MODELS_DIR", node_runtime["host_models_dir"]),
            self._env_line("NODE_PORT", node_runtime["node_port"]),
            self._env_line("LLAMA_SERVER_PORT", node_runtime["llama_server_port"]),
            self._env_line("INSTRUCT_SERVER_PORT", node_runtime["instruct_server_port"]),
            self._env_line("TORCH_BACKEND", torch_backend),
            self._env_line("TORCH_CUDA_INDEX", torch_cuda_index),
            self._env_line("TORCH_ROCM_INDEX", torch_rocm_index),
            self._env_line("LLAMA_SERVER_BACKEND", llama_backend),
            self._env_line("INSTALL_IMAGE_GEN", "true" if "image_gen" in role_set else "false"),
            self._env_line("INSTALL_TTS", "true" if "tts" in role_set else "false"),
            self._env_line("INSTALL_STT", "true" if "stt" in role_set else "false"),
            self._env_line("INSTALL_EMBEDDING", "true" if "embedding" in role_set else "false"),
            self._env_line("INSTALL_DECISION", "true" if "decision" in role_set else "false"),
            self._env_line("INSTALL_CAMERAS", "true" if "cameras" in role_set else "false"),
            self._env_line("INSTALL_LLAMA", "true" if "llama" in role_set else "false"),
            self._env_line("INSTALL_INSTRUCT_LLAMA", "true" if "instruct_llama" in role_set else "false"),
            self._env_line("INSTALL_SANDBOX", "true" if "sandbox" in role_set else "false"),
            self._env_line("LLAMA_SERVER_MODEL", llama_model_path),
            self._env_line("LLAMA_SERVER_MAX_CONTEXT", llama_tuning["max_context"]),
            self._env_line("LLAMA_SERVER_GPU_LAYERS", llama_tuning["gpu_layers"]),
            self._env_line("LLAMA_SERVER_FLASH_ATTN", llama_tuning["flash_attn"]),
            self._env_line("LLAMA_SERVER_TEMP", llama_tuning["temp"]),
            self._env_line("LLAMA_SERVER_N_PARALLEL", llama_tuning["n_parallel"]),
            self._env_line("LLAMA_SERVER_EXTRA_ARGS", llama_tuning["extra_args"]),
            self._env_line("INSTRUCT_SERVER_MODEL", instruct_model_path),
            self._env_line("INSTRUCT_SERVER_MAX_CONTEXT", instruct_tuning["max_context"]),
            self._env_line("INSTRUCT_SERVER_GPU_LAYERS", instruct_tuning["gpu_layers"]),
            self._env_line("INSTRUCT_SERVER_FLASH_ATTN", instruct_tuning["flash_attn"]),
            self._env_line("INSTRUCT_SERVER_TEMP", instruct_tuning["temp"]),
            self._env_line("INSTRUCT_SERVER_N_PARALLEL", instruct_tuning["n_parallel"]),
            self._env_line("INSTRUCT_SERVER_EXTRA_ARGS", instruct_tuning["extra_args"]),
            self._env_line("TTS_MODEL", models["tts"]),
            self._env_line("CAMERA_DETECTION_MODEL", models["camera_detection"]),
            self._env_line("STT_WORKERS", node_runtime["stt_workers"]),
            self._env_line("IMAGE_MODEL_SFW", models["image_sfw"]),
            self._env_line("IMAGE_MODEL_NSFW", models["image_nsfw"]),
            self._env_line("HF_TOKEN", cluster_advanced["hf_token"]),
            self._env_line("CAMERA_DETECTION", cluster_advanced["camera_detection"]),
            self._env_line("GO2RTC_API_PORT", cluster_advanced["go2rtc_api_port"]),
            self._env_line("CADDY_HTTP_PORT", cluster_advanced["caddy_http_port"]),
            self._env_line("CADDY_HTTPS_PORT", cluster_advanced["caddy_https_port"]),
            self._env_line("HUB_HOST", cluster_advanced["caddy_host"]),
            self._env_line("CLOUDFLARE_HUB_ADDR", cluster_advanced["cloudflare_hub_addr"]),
            self._env_line("CLOUDFLARE_TUNNEL_TOKEN", cluster_advanced["cloudflare_tunnel_token"]),
        ]
        if "hub" in role_set or any(r in self.NODE_ROLES for r in role_set):
            if cluster_advanced.get("node_auth_token"):
                flags.append(self._env_line("NODE_AUTH_TOKEN", cluster_advanced["node_auth_token"]))
        if any(r in self.NODE_ROLES for r in role_set) and has_node_tls:
            flags.append(self._env_line("NODE_TLS_CERT", "/node/config/node-tls.crt"))
            flags.append(self._env_line("NODE_TLS_KEY", "/node/config/node-tls.key.pem"))
        if "hub" in role_set and has_cluster_ca:
            flags.append(self._env_line("CLUSTER_CA_CERT", "/hub/config/cluster-ca.crt"))
        if any(r in self.NODE_ROLES for r in role_set) or "llama" in role_set or "instruct_llama" in role_set:
            if cluster_advanced.get("llama_api_key"):
                flags.append(self._env_line("LLAMA_API_KEY", cluster_advanced["llama_api_key"]))
        if "hub" in role_set:
            if cluster_advanced.get("hub_secret_key"):
                flags.append(self._env_line("HUB_SECRET_KEY", cluster_advanced["hub_secret_key"]))
            flags.extend([
                self._env_line("HUB_DOCS", cluster_advanced["hub_docs"]),
                self._env_line("HUB_FILE_SHARE", cluster_advanced["file_share"]),
                self._env_line("HUB_FILE_SHARE_EXCLUDE", cluster_advanced["file_share_exclude"]),
                self._env_line("HUB_SMB_PORT", cluster_advanced["smb_port"]),
                self._env_line("HUB_FETCH_ALLOW", cluster_advanced["hub_fetch_allow"]),
                self._env_line("NOMAD_URL", cluster_advanced["nomad_url"]),
                self._env_line("NOMAD_MEILISEARCH_PORT", cluster_advanced["nomad_meilisearch_port"]),
                self._env_line("MATRIX_ENABLED", "true" if str(cluster_advanced.get("matrix_enabled", "false")).lower() == "true" else "false"),
                self._env_line("MATRIX_SERVER_NAME", cluster_advanced["matrix_server_name"]),
                self._env_line("MATRIX_PORT", cluster_advanced["matrix_port"]),
                self._env_line("MATRIX_REGISTRATION_TOKEN", cluster_advanced.get("matrix_registration_token", "")),
                self._env_line("PROTONMAIL_ENABLED", "true" if str(cluster_advanced.get("protonmail_enabled", "false")).lower() == "true" else "false"),
                self._env_line("PROTONMAIL_IMAP_PORT", cluster_advanced["protonmail_imap_port"]),
                self._env_line("PROTONMAIL_SMTP_PORT", cluster_advanced["protonmail_smtp_port"]),
                self._env_line("HUB_MAINTENANCE_START", cluster_advanced["maintenance_start"]),
                self._env_line("HUB_MAINTENANCE_END", cluster_advanced["maintenance_end"]),
                self._env_line("HUB_MAINTENANCE_BATCH", cluster_advanced["maintenance_batch"]),
                self._env_line("HUB_MAINTENANCE_INTERVAL", cluster_advanced["maintenance_interval"]),
                self._env_line("HUB_MAINTENANCE_SMALL_BATCH", cluster_advanced["maintenance_small_batch"]),
                self._env_line("HUB_TASKS_MAX", cluster_advanced["tasks_max"]),
                self._env_line("HUB_TASKS_MIN_INTERVAL", cluster_advanced["tasks_min_interval"]),
                self._env_line("HUB_JOB_WORKER_CALLS", cluster_advanced["job_worker_calls"]),
                self._env_line("HUB_JOB_WORKER_MINUTES", cluster_advanced["job_worker_minutes"]),
                self._env_line("HUB_JOB_WORKER_JSON", cluster_advanced["job_worker_json"]),
                self._env_line("HUB_SANDBOX_RUNTIME", cluster_advanced["sandbox_runtime"]),
                self._env_line("HUB_SANDBOX_IDLE_MINUTES", cluster_advanced["sandbox_idle_minutes"]),
                self._env_line("HUB_SANDBOX_BACKUP_MAX_MB", cluster_advanced["sandbox_backup_max_mb"]),
                self._env_line("HUB_INDEX_MAX_KB", cluster_advanced["index_max_kb"]),
            ])
        if "sandbox" in role_set and "hub" not in role_set:
            flags.extend([
                self._env_line("HUB_SANDBOX_RUNTIME", cluster_advanced["sandbox_runtime"]),
                self._env_line("HUB_SANDBOX_IDLE_MINUTES", cluster_advanced["sandbox_idle_minutes"]),
                self._env_line("HUB_SANDBOX_BACKUP_MAX_MB", cluster_advanced["sandbox_backup_max_mb"]),
            ])
        return "\n".join(flags) + "\n"

    def _build_node_services(self, roles: list[str], models: dict, node_settings: dict | None, node_runtime: dict, cluster_advanced: dict | None = None) -> list[dict]:
        """Maps cluster roles to infrastructure.json node.services entries (matching infrastructure.py)."""
        role_set = set(roles)
        ov = node_settings if isinstance(node_settings, dict) else {}
        services: list[dict] = []
        if "llama" in role_set:
            t = self.resolve_llama_tuning(
                models["llama"], self._service_tuning_overrides("llama", ov.get("llama"), cluster_advanced), instruct=False
            )
            services.append({
                "type": "text_to_text",
                "port": int(node_runtime["llama_server_port"]),
                "model": models["llama"],
                "max_context": int(t["max_context"]),
                "gpu_layers": int(t["gpu_layers"]),
                "flash_attn": str(t["flash_attn"]),
                "temp": float(t["temp"]),
                "n_parallel": int(t["n_parallel"]),
                "extra_args": str(t["extra_args"]),
            })
        if "instruct_llama" in role_set:
            t = self.resolve_llama_tuning(
                models["instruct_llama"],
                self._service_tuning_overrides("instruct_llama", ov.get("instruct_llama"), cluster_advanced),
                instruct=True,
            )
            services.append({
                "type": "text_to_instruct",
                "port": int(node_runtime["instruct_server_port"]),
                "model": models["instruct_llama"],
                "max_context": int(t["max_context"]),
                "gpu_layers": int(t["gpu_layers"]),
                "flash_attn": str(t["flash_attn"]),
                "temp": float(t["temp"]),
                "n_parallel": int(t["n_parallel"]),
                "extra_args": str(t["extra_args"]),
            })
        if "image_gen" in role_set:
            services.append({"type": "text_to_image"})
        if "tts" in role_set:
            services.append({"type": "text_to_speech", "model": models["tts"]})
        if "stt" in role_set:
            services.append({"type": "speech_to_text", "workers": int(node_runtime["stt_workers"])})
        if "embedding" in role_set:
            services.append({"type": "text_to_embedding"})
        if "decision" in role_set:
            services.append({"type": "text_to_decision"})
        if "cameras" in role_set:
            services.append({"type": "camera_relay"})
        if "sandbox" in role_set:
            services.append({"type": "sandbox"})
        return services

    def _render_extra_files(
        self,
        *,
        has_hub: bool,
        has_node: bool,
        hub_url: str,
        models: dict,
        node_settings: dict | None,
        node_runtime: dict,
        cluster_advanced: dict,
        cluster_nodes: list[dict] | None,
        current_node_id: str,
        roles: list[str],
        caddy_cert_pem: str = "",
        caddy_key_pem: str = "",
        cluster_ca_cert_pem: str = "",
        node_tls_cert_pem: str = "",
        node_tls_key_pem: str = "",
    ) -> dict[str, str]:
        if not has_hub and not has_node:
            return {}
        parsed = urlparse(hub_url) if hub_url else None
        hub_host = (parsed.hostname if parsed and parsed.hostname else "host.docker.internal")
        hub_port = int(cluster_advanced["hub_port"])
        signup_mode = cluster_advanced["signup_mode"]
        node_tls_enabled = bool(cluster_ca_cert_pem or (node_tls_cert_pem and node_tls_key_pem))

        hosts: list[dict] = []
        if cluster_nodes:
            for peer in cluster_nodes:
                peer_roles = [str(r).strip().lower() for r in (peer.get("roles") or [])]
                peer_has_hub = "hub" in peer_roles or peer.get("mode") == "hub"
                peer_node_roles = [r for r in peer_roles if r in self.NODE_ROLES]
                if not peer_has_hub and not peer_node_roles:
                    continue
                peer_settings = peer.get("settings") if isinstance(peer.get("settings"), dict) else {}
                peer_runtime = self._service_runtime(self._resolve_node_runtime(peer_settings), cluster_advanced)
                is_hub_node = peer.get("mode") == "hub" or "hub" in peer_roles
                if is_hub_node:
                    addr = "host.docker.internal" if has_hub else hub_host
                else:
                    addr = str(peer.get("ip") or "").strip() or str(peer.get("hostname") or "").strip() or hub_host
                host_entry: dict = {
                    "addr": addr,
                    "models_dir": peer_runtime["host_models_dir"],
                }
                if peer.get("node_id"):
                    host_entry["node_id"] = str(peer["node_id"])
                if peer_has_hub:
                    host_entry["hub"] = {
                        "port": hub_port,
                        "signup_mode": signup_mode,
                    }
                if peer_node_roles:
                    node_entry: dict = {
                        "port": int(peer_runtime["node_port"]),
                        "services": self._build_node_services(peer_node_roles, models, peer_settings, peer_runtime, cluster_advanced),
                    }
                    if node_tls_enabled:
                        node_entry["tls"] = True
                    host_entry["node"] = node_entry
                hosts.append(host_entry)
        else:
            host_entry = {
                "addr": hub_host,
                "hub": {
                    "port": hub_port,
                    "signup_mode": signup_mode,
                },
            }
            node_roles = [r for r in roles if r in self.NODE_ROLES]
            if node_roles:
                host_entry["models_dir"] = node_runtime["host_models_dir"]
                node_entry = {
                    "port": int(node_runtime["node_port"]),
                    "services": self._build_node_services(node_roles, models, node_settings, node_runtime, cluster_advanced),
                }
                if node_tls_enabled:
                    node_entry["tls"] = True
                host_entry["node"] = node_entry
            hosts.append(host_entry)

        infra = {"hosts": hosts}
        files: dict[str, str] = {"config/infrastructure.json": json.dumps(infra, indent=2) + "\n"}
        if has_hub and str(cluster_advanced.get("caddy_enabled", "true")).lower() == "true":
            caddy_hosts = self.collect_caddy_hosts(
                cluster_advanced=cluster_advanced,
                hub_url=hub_url,
                cluster_nodes=cluster_nodes,
            )
            files["caddy/Caddyfile"] = self._render_caddyfile(caddy_hosts)
            if caddy_cert_pem:
                files["caddy/certs/rueckgrat-caddy.cert"] = caddy_cert_pem
            if caddy_key_pem:
                files["caddy/certs/rueckgrat-caddy.key"] = caddy_key_pem
        if has_hub and cluster_ca_cert_pem:
            files["config/cluster-ca.crt"] = cluster_ca_cert_pem
        if has_node and node_tls_cert_pem and node_tls_key_pem:
            files["config/node-tls.crt"] = node_tls_cert_pem
            files["config/node-tls.key.pem"] = node_tls_key_pem
        return files
