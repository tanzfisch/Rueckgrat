
import asyncio
import base64
import json
import os
import requests
import threading
import time
import uuid
from tqdm import tqdm
from urllib.parse import urlparse
from requests.models import Response
from pathlib import Path
from typing import Optional, Dict, Callable, Tuple
from dataclasses import dataclass
from ..tasks.image_task import ImageRequest
from .tts_cache import TtsCache
from .hub_settings import HubSettings
from .nomad import Nomad
from .llm_telemetry import get_llm_telemetry

from app.common import get_logger, set_log_level, ChatRequestLlama, DownloadQueue, WebSocketClient
logger = get_logger()

INFRASTRUCTURE_CONFIG_PATH = Path("/hub/config/infrastructure.json")
CLUSTER_CA_CERT_PATH = Path("/hub/config/cluster-ca.crt")
LONG_REPLY_SHARE = 0.5          # of a llama slot's context for a long reply (tool setup, code, job), the rest is the prompt
MIN_LONG_REPLY_TOKENS = 4096    # also when the context is unknown
DECIDE_BATCH = 64               # questions per /decide request, the node's MAX_DECIDE_QUESTIONS
DECIDE_MAX_CHARS = 4000         # the state of a /decide request, the node's MAX_DECIDE_CHARS
DECIDE_GAP = "\n…\n"            # stands for the middle of a longer state, which is left out
HUB_IMAGE_DIR = Path("/hub/images")
LLMS = ("llm", "instruct_llm")  # the llms chat() can use: the general one, the small instruct one

# capabilities: what the system can do right now, by the names the hub and the app use -> the node service type of each
CAPABILITY_SERVICES = {
    "llm": "text_to_text",
    "instruct_llm": "text_to_instruct",     # the optional small instruct llm (its own llama-server), chat(llm="instruct_llm")
    "tts": "text_to_speech",
    "stt": "speech_to_text",
    "image": "text_to_image",
    "decision": "text_to_decision",
    "cameras": "camera_relay",              # #273 camera discovery and the go2rtc relay (CameraBroker)
    "embedding": "text_to_embedding",
    "sandbox": "sandbox",                   # #245 remote agent sandboxes
}
INTERNET = "internet"               # the capability of the tools that fetch from the web, the hub probes it
LIBRARY = "library"                 # the offline library (Project NOMAD's kiwix), the fallback of the web lookups
OFFLINE_MAP = "offline_map"         # NOMAD's map files, the map bubble's tiles without the internet
SIMULATE_OFFLINE = "simulate_offline"   # hub setting: "1" -> the internet counts as not there (testing the offline paths)
LOG_LEVEL = "log_level"                 # #281 hub setting: the log level of the hub and its nodes, set on the Hub Management Logs page
CAPABILITY_TICK_SECONDS = 2         # how often the watcher looks at the node connections, a (re)connect asks the node right away
CAPABILITY_REFRESH_SECONDS = 30     # a connected node is asked for its loaded modules this often
CAPABILITY_TIMEOUT = 5              # seconds for a node's /capabilities
INTERNET_PROBE_SECONDS = 60
INTERNET_PROBE_TIMEOUT = 3
CHAT_TIMEOUT = 615                  # seconds the hub waits for a non-streamed chat without its own timeout: the node waits 600 for llama.cpp, so it answers first
TTS_TIMEOUT = 240                   # seconds for one spoken chunk of a chat (its speech, the app's /tts): the user waits for it
TTS_BACKGROUND_TIMEOUT = 28800      # seconds for one chunk of a background request (agent job, task or companion pass): it may wait
                                    # behind the other speakers in the node's queue, bounded by the job (AgentJob DEFAULT_TIME_LIMIT)
TTS_BUSY_WAIT = 5                   # seconds a background request waits when the node's speech queue is full (503 Retry-After), if it gives none
INTERNET_PROBE_URLS = ("https://1.1.1.1", "https://www.google.com/generate_204")     # any answer of one of them: online

@dataclass
class ServerResult:
    url: str
    ok: bool
    error: Optional[str] = None

@dataclass
class StatusResult:
    def __init__(self, servers: list[ServerResult] = None):
        self.nodes = servers if servers else []

    nodes : list[ServerResult]

class WebSocketClientNode(WebSocketClient):
    def __init__(self, addr: str, port: int, *, tls: bool = False, ca_cert: Optional[str] = None, node_id: Optional[str] = None):
        self.addr = addr
        self.port = port
        self.node_id = (str(node_id).strip() if node_id else "") or f"{addr}:{port}"
        self.tls = bool(tls)
        self.ca_cert = ca_cert if self.tls else None
        self.http_base = f"https://{self.addr}:{self.port}" if self.tls else f"http://{self.addr}:{self.port}"
        self.uri = f"wss://{self.addr}:{self.port}/ws" if self.tls else f"ws://{self.addr}:{self.port}/ws"
        logger.debug(f"connecting to node at {self.uri}")
        super().__init__(self.uri, server_cert=self.ca_cert)
        # the node's GET /capabilities: service type -> its module is loaded. None: not asked yet or an older node
        # without it, then its configured services count as loaded
        self.services: Optional[dict[str, bool]] = None

    def verify_arg(self) -> str | bool:
        if self.tls and self.ca_cert:
            return self.ca_cert
        return True

    @staticmethod
    def _auth_headers() -> dict[str, str]:
        token = os.environ.get("NODE_AUTH_TOKEN", "").strip()
        return {"Authorization": f"Bearer {token}"} if token else {}

    def fetch_services(self) -> None:
        """asks the node which of its modules can serve now. the node does not know the hub, the hub asks.
        not reachable or an error: the last answer stays, the websocket tells whether the node is there"""
        try:
            req_kw: dict = {"headers": self._auth_headers(), "timeout": CAPABILITY_TIMEOUT}
            if self.tls:
                req_kw["verify"] = self.verify_arg()
            response = requests.get(f"{self.http_base}/capabilities", **req_kw)
            if response.status_code == 404:
                self.services = None    # an older node
            elif response.status_code == 200:
                self.services = {str(k): bool(v) for k, v in (response.json().get("services") or {}).items()}
            else:
                logger.warning(f"capabilities of node {self.uri}: {response.status_code} {response.reason}")
        except Exception as e:
            logger.debug(f"capabilities of node {self.uri} not fetched {repr(e)}")

    def runs_at(self, addresses: set[str]) -> bool:
        """this connection goes to the node at one of addresses (lower case)"""
        return str(self.addr).strip().lower() in addresses

    def has(self, service_type: str) -> bool:
        """the node's module of service_type is loaded, by its last answer"""
        return self.services is None or self.services.get(service_type, False)

class Infrastructure:
    callback_handlers: Dict[str, tuple[int, Callable[[str], None]]] = {}
    _tts_cache = TtsCache()  # generated speech, 1 h, max 100 MB
    # class defaults, so an instance without __init__ (laya_tune: Infrastructure.__new__ and node_by_type for decide) works too
    internet: Optional[bool] = None     # the last internet probe, None: not probed yet (counts as online)
    _live = False                       # connected to the nodes' websockets and watching their capabilities
    _settings: Optional[HubSettings] = None
    _nomad: Optional[Nomad] = None
    _simulated_offline = False          # the hub setting SIMULATE_OFFLINE, read by refresh_settings
    _log_level = ""                     # #281 the hub setting LOG_LEVEL last applied to the hub, "" none yet
    _log_level_nodes: set = set()       # the (addr, port) of the nodes that have _log_level, a node that comes (back) gets it when it connects
    _ca_cert_path: Optional[str] = None
    _sandbox_nodes: list = []

    def _resolve_ca_cert(self) -> Optional[str]:
        for candidate in (self._ca_cert_path, os.environ.get("CLUSTER_CA_CERT", "").strip(), str(CLUSTER_CA_CERT_PATH)):
            if candidate and Path(candidate).is_file():
                return str(candidate)
        return None

    @staticmethod
    def _node_auth_token() -> str:
        return os.environ.get("NODE_AUTH_TOKEN", "").strip()

    @classmethod
    def _node_headers(cls, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
        headers = dict(extra) if extra else {}
        token = cls._node_auth_token()
        if token and "Authorization" not in headers:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    @classmethod
    def _node_header_kw(cls, extra: Optional[dict[str, str]] = None) -> dict:
        headers = cls._node_headers(extra)
        return {"headers": headers} if headers else {}

    @staticmethod
    def _node_http_base(node) -> str:
        base = getattr(node, "http_base", None)
        if base:
            return base
        scheme = "https" if getattr(node, "tls", False) else "http"
        return f"{scheme}://{node.addr}:{node.port}"

    @classmethod
    def _node_request_kw(cls, node: Optional[WebSocketClientNode], extra: Optional[dict[str, str]] = None) -> dict:
        kw = cls._node_header_kw(extra)
        if node is not None and getattr(node, "tls", False):
            kw["verify"] = node.verify_arg()
        return kw

    def sandbox_nodes(self) -> list[WebSocketClientNode]:
        """#245 All configured nodes serving the sandbox role."""
        return list(self._sandbox_nodes)

    def sandbox_node(self, node_id: str) -> Optional[WebSocketClientNode]:
        """#245 Looks up a configured sandbox node by its stable node_id."""
        target = str(node_id or "").strip()
        for node in self._sandbox_nodes:
            if node.node_id == target:
                return node
        return None

    def has_remote_sandbox_nodes(self) -> bool:
        """#245 True when at least one configured sandbox node is on a host other than the hub."""
        local_addrs = {"host.docker.internal", "127.0.0.1", "localhost", "::1"}
        return any(str(node.addr).strip().lower() not in local_addrs for node in self._sandbox_nodes)

    @staticmethod
    def slot_context() -> Optional[int]:
        """the context of one llama-server slot: LLAMA_SERVER_MAX_CONTEXT / LLAMA_SERVER_N_PARALLEL, the values compose
        starts the llama server with (.env). None when they are not set"""
        try:
            context = int(os.getenv("LLAMA_SERVER_MAX_CONTEXT") or 0)
            parallel = max(1, int(os.getenv("LLAMA_SERVER_N_PARALLEL") or 1))
        except ValueError:
            return None
        return context // parallel if context > 0 else None

    @classmethod
    def long_reply_tokens(cls) -> int:
        """max_new_tokens of a long reply (a tool setup writing files, a program, an agent job's step): LONG_REPLY_SHARE
        of a slot's context, so it grows with the hardware the llm is started with. at least MIN_LONG_REPLY_TOKENS"""
        slot = cls.slot_context()
        return max(MIN_LONG_REPLY_TOKENS, int(slot * LONG_REPLY_SHARE)) if slot else MIN_LONG_REPLY_TOKENS

    def __init__(self):
        self.node_by_type: dict[str, WebSocketClientNode] = {}
        self.nodes: list[WebSocketClientNode] = []
        self._sandbox_nodes: list[WebSocketClientNode] = []
        self._capability_state: dict = {}
        self._watch_stop = threading.Event()
        self._settings = HubSettings()
        self._nomad = Nomad(lambda: self._settings.get("nomad_url"),
                            meilisearch_port_source=lambda: self._settings.get("meilisearch_port"))
        self.refresh_settings()
        logger.info(f"llm slot context {self.slot_context() or 'unknown'}, long replies {self.long_reply_tokens()} tokens")
        if not INFRASTRUCTURE_CONFIG_PATH.exists():
            logger.error(f"no infrastructure config found at {INFRASTRUCTURE_CONFIG_PATH}")
            return

        with open(INFRASTRUCTURE_CONFIG_PATH, "r") as f:
            data = json.load(f)

        self.hosts = data["hosts"]
        self.nodes: list[WebSocketClientNode] = []
        self.node_by_type: dict[str, WebSocketClientNode] = {}
        self._sandbox_nodes: list[WebSocketClientNode] = []

        self.download_queue = DownloadQueue()

    async def connect_nodes(self, connect: bool = True):
        """connect=False: only looks up the nodes, for the http calls (chat without streaming, embed), e.g. the installer's default users"""
        for host in self.hosts:
            if "node" in host:
                node = host["node"]
                node_tls = bool(node.get("tls", False)) or str(node.get("scheme", "")).strip().lower() == "https"
                ca_cert = self._resolve_ca_cert() if node_tls else None
                websocket_node = WebSocketClientNode(host["addr"], node["port"], tls=node_tls, ca_cert=ca_cert, node_id=host.get("node_id"))
                self.nodes.append(websocket_node)
                # non-blocking: connects whenever the node comes up, reconnects if it restarts
                if connect:
                    websocket_node.start(token=self._node_auth_token() or None)
                logger.debug(f"connecting with node {host['addr']}:{node['port']} in background")

                if "services" in node:
                    services = node["services"]
                    for service in services:
                        self.node_by_type[service["type"]] = websocket_node
                        if service["type"] == "sandbox" and websocket_node not in self._sandbox_nodes:
                            self._sandbox_nodes.append(websocket_node)
                        logger.debug(f"found service {service['type']} on node {host['addr']}:{node['port']}")

                if "modules" in node:
                    modules = node["modules"]
                    for module in modules:
                        self.node_by_type[module["type"]] = websocket_node
                        logger.debug(f"found module {module['type']} on node {host['addr']}:{node['port']}")  

        if not "text_to_text" in self.node_by_type:
            logger.error("couldn't find text_to_text generator")
        for node in self._llm_nodes():
            node.register_incomming_message(self._on_incomming_message)
            node.register_disconnect(self._fail_pending_streams)

        if not "text_to_instruct" in self.node_by_type:
            logger.info("couldn't find text_to_instruct service, no instruct llm")

        if not "text_to_image" in self.node_by_type:
            logger.warning("couldn't find text_to_image generator")        

        if not "text_to_speech" in self.node_by_type:
            logger.warning("couldn't find text_to_speech generator")

        if not "speech_to_text" in self.node_by_type:
            logger.warning("couldn't find speech_to_text recognizer")

        if not "text_to_embedding" in self.node_by_type:
            logger.warning("couldn't find text_to_embedding service, no memory vectors and no memory search")

        if not "text_to_decision" in self.node_by_type:
            logger.info("couldn't find text_to_decision service, no laya decisions")

        if not "camera_relay" in self.node_by_type:
            logger.info("couldn't find camera_relay service, no cameras")

        if connect:
            self._live = True
            threading.Thread(target=self._watch_capabilities, name="capabilities", daemon=True).start()

    ########### capabilities: which optional parts are there right now. only the llm is mandatory
    def nomad(self) -> Optional[Nomad]:
        """the configured Project NOMAD (offline library and map), None in an instance without __init__"""
        return self._nomad

    def settings(self) -> Optional[HubSettings]:
        return self._settings

    def simulated_offline(self) -> bool:
        """the hub setting SIMULATE_OFFLINE is on: the internet counts as not there, whatever the probe says"""
        return self._simulated_offline

    def refresh_settings(self) -> None:
        """reads the runtime hub settings again (Hub Management changes them without a restart)"""
        if self._settings is not None:
            simulated = self._settings.get(SIMULATE_OFFLINE) == "1"
            if simulated != self._simulated_offline:
                logger.info(f"simulated offline {'on: the internet counts as not there' if simulated else 'off'}")
            self._simulated_offline = simulated
            level = (self._settings.stored(LOG_LEVEL) or "").upper()
            if level and level != self._log_level:
                try:
                    set_log_level(level)
                    logger.info(f"log level {level} (Hub Management)")
                    self._log_level = level
                    self._log_level_nodes = set()
                except ValueError:
                    logger.error(f"invalid log level in the hub settings: {level}")
                    self._settings.reset(LOG_LEVEL)

    def send_log_level(self, node) -> None:
        """#281 a connected node gets the log level set in Hub Management, once per level (the node's PUT /log-level/{level},
        on the local network like its other routes). a node that fails gets it again on the next tick"""
        level = self._log_level
        if not level or (node.addr, node.port) in self._log_level_nodes:
            return
        try:
            if requests.put(f"{self._node_http_base(node)}/log-level/{level}", **self._node_request_kw(node), timeout=5).status_code == 200:
                self._log_level_nodes.add((node.addr, node.port))
            else:
                logger.error(f"failed to set the log level of the node {node.addr}:{node.port}")
        except Exception as e:
            logger.error(f"failed to set the log level of the node {node.addr}:{node.port}: {e!r}")

    def available(self, name: str) -> bool:
        """capability name (CAPABILITY_SERVICES, INTERNET, LIBRARY or OFFLINE_MAP) can be used now: its service is configured,
        its node connected and the module loaded there (the node's last /capabilities). a separate process (connect_nodes(connect=False))
        has no websockets and does not watch: configured is enough there"""
        if name == INTERNET:
            return self.internet is not False and not self._simulated_offline
        if name == LIBRARY:
            return self._nomad is not None and self._nomad.library() is not None
        if name == OFFLINE_MAP:
            return self._nomad is not None and self._nomad.offline_map() is not None
        service_type = CAPABILITY_SERVICES.get(name)
        node = self.node_by_type.get(service_type) if service_type else None
        if node is None:
            return False
        if not self._live:
            return True
        return node.is_connected() and node.has(service_type)

    def capabilities(self) -> dict[str, bool]:
        """every capability -> available(), for the hub's /capabilities and /health"""
        return {name: self.available(name) for name in [*CAPABILITY_SERVICES, INTERNET, LIBRARY, OFFLINE_MAP]}

    def internet_mode(self) -> str:
        """how the internet capability is decided, for /capabilities: "simulated offline" (hub setting) or "probed" """
        return "simulated offline" if self._simulated_offline else "probed"

    def expected(self) -> list[str]:
        """the capabilities this system is set up for: its service is configured in infrastructure.json, the internet always,
        the library and the offline map when a NOMAD is configured. one of them not available is missing (the app shows it),
        one not configured is simply not installed"""
        offline = [LIBRARY, OFFLINE_MAP] if self._nomad is not None and self._nomad.configured() else []
        return [name for name, service_type in CAPABILITY_SERVICES.items() if service_type in self.node_by_type] + [INTERNET] + offline

    async def wait_available(self, name: str, seconds: float) -> bool:
        """available(name), waiting up to seconds for it (a node that is reconnecting). False when it is not there by then"""
        deadline = time.monotonic() + seconds
        while not self.available(name):
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.5)
        return True

    def probe_internet(self) -> bool:
        """online when one of INTERNET_PROBE_URLS answers at all, sets self.internet. simulated offline: no request,
        False (self.internet keeps the last real probe)"""
        if self._simulated_offline:
            return False
        for url in INTERNET_PROBE_URLS:
            try:
                requests.head(url, timeout=INTERNET_PROBE_TIMEOUT, allow_redirects=False)
                self.internet = True
                return True
            except requests.exceptions.RequestException:
                continue
        self.internet = False
        return False

    def _watch_capabilities(self):
        """asks a node for its loaded modules when it connects or reconnects and every CAPABILITY_REFRESH_SECONDS while it is
        connected, probes the internet and NOMAD every INTERNET_PROBE_SECONDS (NOMAD also right after its url changed), reads
        the hub settings every tick. a change is logged"""
        connected: dict[WebSocketClientNode, bool] = {}
        asked: dict[WebSocketClientNode, float] = {}
        probed = None
        nomad_url = None
        while True:
            try:
                now = time.monotonic()
                self.refresh_settings()
                configured = self._settings.get("nomad_url")
                if configured != nomad_url:
                    nomad_url = configured
                    probed = None
                for node in self.nodes:
                    up = node.is_connected()
                    if up and (not connected.get(node) or now - asked.get(node, 0.0) >= CAPABILITY_REFRESH_SECONDS):
                        node.fetch_services()
                        asked[node] = now
                    connected[node] = up
                    if up and self._live:
                        self.send_log_level(node)
                    elif not up:
                        self._log_level_nodes.discard((node.addr, node.port))
                if probed is None or now - probed >= INTERNET_PROBE_SECONDS:
                    self.probe_internet()
                    self._nomad.probe()
                    probed = now
                self._log_capabilities()
            except Exception as e:
                logger.error(f"capability watcher {repr(e)}")
            if self._watch_stop.wait(CAPABILITY_TICK_SECONDS):
                return

    def _log_capabilities(self):
        state = self.capabilities()
        if state != self._capability_state:
            missing = [name for name, ok in state.items() if not ok]
            logger.info(f"capabilities changed, not available: {', '.join(missing) or 'none'}")
            self._capability_state = state

    def node_connected(self, addresses: set[str]) -> Optional[bool]:
        """whether the hub's websocket to the node at one of addresses is open. the node accepts websocket connections
        only once its startup (loading its modules) is done, so connected means the node is ready. None: the hub has no
        connection to that node (not in its infrastructure, or this process has no websockets)"""
        if not self._live:
            return None
        wanted = {str(a).strip().lower() for a in addresses if str(a or "").strip()}
        matches = [node for node in self.nodes if node.runs_at(wanted)]
        if not matches:
            return None
        return any(node.is_connected() for node in matches)

    def get_status(self) -> StatusResult:
        # the websocket supervisor already tracks every node, no need to poll them over http
        return StatusResult([
            ServerResult(node.uri, node.is_connected(), None if node.is_connected() else "not connected")
            for node in self.nodes
        ])

    def _find_node_for_url(self, url) -> Optional[WebSocketClientNode]:
        """Returns the matching WebSocketClientNode when url targets a cluster node's address and port."""
        try:
            parsed = urlparse(str(url))
            port = parsed.port
        except ValueError:
            return None
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return None
        host = parsed.hostname.strip().lower()
        if port is None:
            port = 443 if parsed.scheme == "https" else 80
        for node in self.nodes:
            if str(node.addr).strip().lower().strip("[]") == host and int(node.port) == port:
                return node
        return None

    def _is_node_url(self, url) -> bool:
        """#331 True when url is http(s) on a cluster node (its address and port from the infrastructure config), the
        only places that expect NODE_AUTH_TOKEN. Model files come from a node (/downloads/models/...) or straight from
        their source (e.g. huggingface.co), which must never get the token"""
        return self._find_node_for_url(url) is not None

    def _download_file(self, url, filepath) -> int:
        if os.path.exists(filepath):
            return
        
        target_node = self._find_node_for_url(url)
        req_kw = self._node_request_kw(target_node) if target_node is not None else {}
        if target_node is not None and str(url).lower().startswith("https://") and "verify" not in req_kw:
            ca_cert = self._resolve_ca_cert()
            if ca_cert:
                req_kw["verify"] = ca_cert
        r = requests.get(url, **req_kw, stream=True)
        r.raise_for_status()

        total_size = int(r.headers.get("content-length", 0))

        with open(filepath, "wb") as f:
            with tqdm(total=total_size, unit="B", unit_scale=True, desc=f"Downloading {url}", unit_divisor=1024) as pbar:
                for chunk in r.iter_content(chunk_size=64*1024):
                    if chunk:
                        f.write(chunk)
                        pbar.update(len(chunk))

        return total_size    

    def _image_payload(self, image_request: ImageRequest) -> dict:
        """the json the node gets. a request with a face reference (reference_image_key) also gets the bytes of that
        hub image, the node can't read /hub/images. without a reference this is exactly model_dump() as before"""
        payload = image_request.model_dump()
        key = image_request.reference_image_key
        if not key:
            return payload

        b64 = image_request.reference_image_b64
        if not b64:
            path = (HUB_IMAGE_DIR / key).resolve()
            if "/" in key or "\\" in key or key.startswith(".") or path.parent != HUB_IMAGE_DIR.resolve():
                logger.warning(f"invalid reference image key {key!r}, generating without face reference")
                return payload
            try:
                b64 = base64.b64encode(path.read_bytes()).decode("ascii")
            except OSError as e:
                # the node falls back to plain generation when it gets a key without bytes
                logger.warning(f"reference image {key} not readable ({e!r}), generating without face reference")
                return payload

        payload["reference_image_b64"] = b64
        return payload

    def image(self, image_request: ImageRequest) -> str:
        if not self.available("image"):
            logger.error("no text to image generator available")
            return None
        
        node = self.node_by_type["text_to_image"]
        url_image_request = f"{self._node_http_base(node)}/image"

        try:
            response = requests.post(
                url_image_request,
                json=self._image_payload(image_request),
                **self._node_request_kw(node),
                timeout=480,
            )
        
            if response.status_code == 200:
                data = response.json()
                filepath = Path(data.get("output") or "")
                if not data.get("output"):
                    err = data.get("error")
                    logger.error(f"image generation failed on node: {err}" if err else "got invalid file path from image response")
                    return None
            else:
                logger.error(f"failed image request: {response.status_code} {response.reason}")
                return None

        except Exception as e:
            logger.error(f"failed to get a image response {repr(e)}")
            return None        

        return str(filepath)

    def cameras(self, method: str, route: str, timeout=30, **kwargs) -> Optional[Response]:
        """#273 a request to the node's camera relay (CameraBroker), its response whatever the status. None when there is
        no camera relay or it can't be reached. kwargs go to requests (json, stream): never logged, they hold logins"""
        if not self.available("cameras"):
            logger.error("no camera relay available")
            return None
        node = self.node_by_type["camera_relay"]
        try:
            kwargs = dict(kwargs); h = self._node_headers(kwargs.get("headers"));
            if h:
                kwargs["headers"] = h
            if getattr(node, "tls", False) and "verify" not in kwargs:
                kwargs["verify"] = node.verify_arg()
            return requests.request(method, f"{self._node_http_base(node)}{route}", timeout=timeout, **kwargs)
        except Exception as e:
            logger.error(f"camera relay {method} {route} failed: {type(e).__name__}")
        return None

    def tts(self, text: str, voice: str = "", language: str = "", cache: bool = True, background: bool = False) -> Optional[bytes]:
        """forward a speech request to the tts node, returns wav bytes or None. language "" = the node detects it.
        cache: the wav is cached for an hour, so replaying a recent message does not generate it again. False for speech
        no one replays (the text_to_speech tool's audio files), it would push the chat's speech out of the cache.
        background: a request no one waits for: the node queues it after the chats' (priority), it may wait up to
        TTS_BACKGROUND_TIMEOUT and asks again while the node is busy. a chat's gets TTS_TIMEOUT and fails when it is busy"""
        key = (text, voice, language)
        if cache and (wav := self._tts_cache.get(key)) is not None:
            logger.debug("tts: using cached wav")
            return wav
        if not self.available("tts"):
            logger.error("no text to speech generator available")
            return None

        node = self.node_by_type["text_to_speech"]
        base = self._node_http_base(node)
        if voice and not self._push_voice(base, voice, node=node):
            logger.warning(f"voice {voice} not available on the tts node, using default voice")
        url = f"{base}/tts"
        payload = {"text": text, "voice": voice, "language": language, "priority": "background" if background else "chat"}
        deadline = time.monotonic() + (TTS_BACKGROUND_TIMEOUT if background else TTS_TIMEOUT)
        try:
            while True:
                response = requests.post(url, json=payload, **self._node_request_kw(node), timeout=max(1.0, deadline - time.monotonic()))
                wait = self._tts_busy(response)
                if wait is None or not background or time.monotonic() + wait >= deadline:
                    break
                logger.debug(f"tts node busy, the background request asks again in {wait}s")
                time.sleep(wait)
            if response.status_code != 200:
                logger.error(f"failed tts request: {response.status_code} {response.reason}")
                return None
            if cache:
                self._tts_cache.put(key, response.content)
            return response.content
        except Exception as e:
            logger.error(f"failed to get a tts response {repr(e)}")
            return None

    @staticmethod
    def _tts_busy(response) -> Optional[float]:
        """the seconds to wait when the tts node answered busy (503 with Retry-After: its speech queue is full), else None"""
        if response.status_code != 503 or "Retry-After" not in response.headers:
            return None
        try:
            return max(1.0, float(response.headers["Retry-After"]))
        except ValueError:
            return float(TTS_BUSY_WAIT)

    def stt(self, pcm16: bytes, kind: str, language: str = "", vad: bool = False) -> Optional[str]:
        """forward 16 kHz mono pcm_s16le audio to the stt node, returns the text or None.
        kind: final (accurate model) or partial (fast model). language "" = whisper detects it.
        vad: #301 only the speech in it, "" when there is none"""
        if not self.available("stt"):
            logger.error("no speech to text recognizer available")
            return None

        node = self.node_by_type["speech_to_text"]
        url = f"{self._node_http_base(node)}/stt"
        try:
            response = requests.post(
                url,
                params={"kind": kind, "language": language, **({"vad": "true"} if vad else {})},
                data=pcm16,
                **self._node_request_kw(node, {"Content-Type": "application/octet-stream"}),
                timeout=120,
            )
            if response.status_code != 200:
                logger.error(f"failed stt request: {response.status_code} {response.reason}")
                return None
            return response.json().get("text", "")
        except Exception as e:
            logger.error(f"failed to get a stt response {repr(e)}")
            return None

    def embed(self, texts: list[str], query: bool = False) -> Optional[list[list[float]]]:
        """text embeddings from the embedding node, one vector per text, or None.
        query: True for search queries, False for texts that are stored"""
        if not self.available("embedding"):
            return None    # not configured: warned once at startup, down: the capability watcher logs it

        node = self.node_by_type["text_to_embedding"]
        url = f"{self._node_http_base(node)}/embed"
        try:
            response = requests.post(url, json={"texts": texts, "query": query}, **self._node_request_kw(node), timeout=30)
            if response.status_code != 200:
                logger.error(f"failed embed request: {response.status_code} {response.reason}")
                return None
            return response.json().get("vectors")
        except Exception as e:
            logger.error(f"failed to get an embed response {repr(e)}")
            return None

    def decide(self, state: str, questions: dict) -> Optional[dict]:
        """laya typed decisions about state from the decision node, one forward pass per DECIDE_BATCH questions.
        questions: {id: {"type": "choice"|"score"|"noul", "instructions": ..., "criteria": ...}}
        returns the answers by id (noul: {"noul": P(true), ...}, choice: {"choice": label, ...}) or None when any batch failed"""
        decided = self.decide_whole(state, questions, ())
        return decided[0] if decided else None

    def decide_whole(self, state: str, questions: dict, whole: tuple) -> Optional[Tuple[dict, dict]]:
        """decide, and the questions of the ids in whole also judged on the whole state (the node judges a longer state
        chunk by chunk). returns (answers, whole_answers), whole_answers {} for a state of a single chunk, or None when any
        batch failed. a state longer than DECIDE_MAX_CHARS is judged by its start and end (decide_state)"""
        if not self.available("decision"):
            return None     # the callers go on without laya (tool detection: the regex and prompt tools, memory: all candidates)

        state = self.decide_state(state)
        items = list(questions.items())
        answers, whole_answers = {}, {}
        for start in range(0, len(items), DECIDE_BATCH):
            batch = dict(items[start:start + DECIDE_BATCH])
            decided = self._decide_batch(state, batch, [key for key in batch if key in whole])
            if decided is None:
                return None
            answers.update(decided[0])
            whole_answers.update(decided[1])
        return answers, whole_answers

    @staticmethod
    def decide_state(state: str) -> str:
        """the state as the node takes it: at most DECIDE_MAX_CHARS. a longer one keeps its start and its end, cut at words,
        and leaves out the middle, where a pasted text usually is: the request is mostly before or after it"""
        if len(state) <= DECIDE_MAX_CHARS:
            return state
        half = (DECIDE_MAX_CHARS - len(DECIDE_GAP)) // 2
        head, tail = state[:half], state[-half:]
        head = head[:head.rfind(" ")] if " " in head else head
        tail = tail[tail.find(" ") + 1:] if " " in tail else tail
        logger.debug(f"decide: a state of {len(state)} characters, judged by its first {len(head)} and last {len(tail)}")
        return f"{head.rstrip()}{DECIDE_GAP}{tail.lstrip()}"

    def _decide_batch(self, state: str, questions: dict, whole: list) -> Optional[Tuple[dict, dict]]:
        """one /decide request, at most DECIDE_BATCH questions (the node's limit): (answers, whole_answers)"""
        node = self.node_by_type["text_to_decision"]
        url = f"{self._node_http_base(node)}/decide"
        try:
            response = requests.post(url, json={"state": state, "questions": questions, "whole": whole}, **self._node_request_kw(node), timeout=30)
            if response.status_code != 200:
                logger.error(f"failed decide request: {response.status_code} {response.reason}")
                return None
            body = response.json()
            return body.get("answers") or {}, body.get("whole_answers") or {}
        except Exception as e:
            logger.error(f"failed to get a decide response {repr(e)}")
            return None

    def drop_voice(self, voice: str) -> bool:
        """removes a cached voice from the tts node after it was deleted on the hub. best effort"""
        if not "text_to_speech" in self.node_by_type:
            return False  # no tts node right now, nothing to clean up
        node = self.node_by_type["text_to_speech"]
        try:
            response = requests.delete(f"{self._node_http_base(node)}/voices/{voice}", **self._node_request_kw(node), timeout=10)
            if response.status_code != 200:
                logger.warning(f"failed dropping voice {voice} on tts node: {response.status_code} {response.reason}")
                return False
            return True
        except Exception as e:
            logger.warning(f"failed dropping voice {voice} on tts node {repr(e)}")
            return False

    @classmethod
    def _push_voice(cls, base: str, voice: str, *, node: Optional[WebSocketClientNode] = None) -> bool:
        """makes sure the node has the voice wav. hub to node only, the node never calls back"""
        path = Path("/hub/voices") / f"{voice}.wav"
        if not path.exists():
            return False  # not a hub stored voice, the node decides what to do with it
        try:
            if requests.head(f"{base}/voices/{voice}", **cls._node_request_kw(node), timeout=10).status_code == 200:
                return True  # already cached on the node
            response = requests.put(
                f"{base}/voices/{voice}",
                data=path.read_bytes(),
                **cls._node_request_kw(node, {"Content-Type": "audio/wav"}),
                timeout=60,
            )
            if response.status_code != 200:
                logger.error(f"failed pushing voice {voice}: {response.status_code} {response.reason}")
                return False
            logger.debug(f"pushed voice {voice} to tts node")
            return True
        except Exception as e:
            logger.error(f"failed pushing voice {voice} {repr(e)}")
            return False

    @staticmethod
    def _error_response(conversation_id: int, stream_id: str, error: str) -> str:
        return json.dumps({"conversation_id": conversation_id, "stream_id": stream_id, "response": "", "error": error})

    def _fail_pending_streams(self):
        """connection to the node dropped: in-flight streams will never finish, fail them now"""
        pending = list(self.callback_handlers.items())
        for stream_id in self.callback_handlers:
            self._end_stream_telemetry(stream_id)
        self.callback_handlers.clear()
        for stream_id, (conversation_id, callback) in pending:
            logger.error(f"connection lost during stream for conversation {conversation_id}")
            try:
                callback(self._error_response(conversation_id, stream_id, "connection to node lost"))
            except Exception as e:
                logger.error(f"failed to notify conversation {conversation_id}: {e!r}")

    def _on_incomming_message(self, message: str):
        try:
            data = json.loads(message)
            stream_id = data.get("stream_id")

            handler = self.callback_handlers.get(stream_id)  # gone once cancelled
            if handler:
                if "response" in data:
                    self._end_stream_telemetry(stream_id, data)
                handler[1](message)
                if "response" in data:
                    self.callback_handlers.pop(stream_id, None)

        except Exception as e:
            logger.error(f"failed to handle incomming message from node {repr(e)}")

    def _llm_nodes(self) -> set:
        """the nodes that run an llm (the general one, the instruct one): a set, both can be on the same node"""
        return {self.node_by_type[CAPABILITY_SERVICES[llm]] for llm in LLMS if CAPABILITY_SERVICES[llm] in self.node_by_type}

    def pick_llm(self, llm: str) -> str:
        """the llm a call to llm ("llm" or "instruct_llm") really goes to: the instruct llm when it is available
        (configured, its node connected, its llama-server loaded), else the general llm"""
        if llm == "llm":
            return llm
        if llm not in LLMS:
            logger.warning(f"unknown llm {llm!r}, using the general llm")
        elif self.available(llm):
            return llm
        else:
            logger.debug(f"{llm} not available, using the general llm")
        return "llm"

    def cancel(self, stream_id: str):
        """stops a stream: its late deltas are dropped here and the node stops generating"""
        if not stream_id or self.callback_handlers.pop(stream_id, None) is None:
            return
        self._end_stream_telemetry(stream_id)
        for node in self._llm_nodes():     # the node knows which of its llama-servers runs the stream
            if node.is_connected():
                node.send_message(json.dumps({"cancel": stream_id}))

    @staticmethod
    def _chat_failed(reason: str, info: Optional[dict]) -> None:
        """logs why a chat call got no reply and names it in info["error"], so a caller tells a node that did not answer
        (it asks again later) from one that answered empty (it asks again at once, with other settings)"""
        logger.error(reason)
        if info is not None:
            info["error"] = reason

    # live LLM telemetry: stream_id -> (llm slot, model, monotonic start, conversation_id, user_id)
    _stream_telemetry: Dict[str, tuple] = {}

    def _begin_stream_telemetry(self, stream_id: str, llm: str, conversation_id: int, user_id: Optional[int] = None) -> None:
        get_llm_telemetry().enter(llm)
        self._stream_telemetry[stream_id] = (llm, llm, time.monotonic(), conversation_id, user_id)

    def _end_stream_telemetry(self, stream_id: str, data: Optional[dict] = None) -> None:
        """the stream ended: leaves the queue depth once, and records its tokens/sec when the node sent token counts"""
        entry = self._stream_telemetry.pop(stream_id, None)
        if entry is None:
            return
        llm, _, started, conversation_id, user_id = entry
        telemetry = get_llm_telemetry()
        telemetry.exit(llm)
        if data and not data.get("error"):
            telemetry.record_inference(data.get("model") or llm, data.get("prompt_tokens") or 0,
                                       data.get("completion_tokens") or 0, time.monotonic() - started,
                                       user_id=user_id, conversation_id=conversation_id, llm=llm, stream=True)

    def chat(self, messages: list, temperature: float, seed: int, conversation_id: int = -1, stream: bool = False, callback = None, max_new_tokens: int = 1024, context_size: int=8192, timeout: Optional[float] = None, json_schema: Optional[dict] = None, info: Optional[dict] = None, llm: str = "llm", user_id: Optional[int] = None) -> str:
        """the llm's reply (text), None when the node did not answer: info then has "error", else the node's
        finish_reason, prompt_tokens and completion_tokens. stream: the stream id, the reply goes to callback.
        llm: "llm" (the general one) or "instruct_llm" (the small one, pick_llm: the general one when it is not available)"""
        try:
            llm = self.pick_llm(llm)
            chat_request = ChatRequestLlama(
                messages=messages,
                temperature=temperature,
                seed=seed,
                max_new_tokens=max_new_tokens,
                context_size=context_size,
                stream=stream,
                conversation_id=conversation_id,
                stream_id=uuid.uuid4().hex if stream else None,  # own routing key per stream
                timeout=timeout,
                json_schema=json_schema,
                llm=llm
            )

            #logger.debug(f"sending query to llm:\n{Utils.pretty_print(chat_request.model_dump())}")

            node = self.node_by_type[CAPABILITY_SERVICES[llm]]

            if stream:
                if not callback:
                    logger.error(f"need callback for streaming")
                    return None
                
                if not node.is_connected():
                    logger.error(f"node {node.uri} not connected, failing chat request")
                    callback(self._error_response(conversation_id, chat_request.stream_id, "node not connected"))
                    return None

                self.callback_handlers[chat_request.stream_id] = (conversation_id, callback)
                self._begin_stream_telemetry(chat_request.stream_id, llm, conversation_id, user_id)
                payload = {"chat": chat_request.model_dump()}
                try:
                    node.send_message(json.dumps(payload))
                except Exception:
                    self.callback_handlers.pop(chat_request.stream_id, None)
                    self._end_stream_telemetry(chat_request.stream_id)
                    raise
                return chat_request.stream_id
            else:
                url = f"{self._node_http_base(node)}/chat"
                started = time.monotonic()
                with get_llm_telemetry().track(llm):
                    response = requests.post(
                        url,
                        json=chat_request.model_dump(),
                        **self._node_request_kw(node),
                        timeout=CHAT_TIMEOUT if timeout is None else timeout + 15,     # the node times out first and says so
                    )

                if response.status_code == 200:
                    data = response.json()
                    if data.get("role") == "error":     # the node's llama call failed, content is the error, not a reply
                        return self._chat_failed(f"chat failed on the node: {data.get('content')}", info)
                    if info is not None:    # an older node sends none of them
                        info.update({key: data[key] for key in ("finish_reason", "prompt_tokens", "completion_tokens") if data.get(key)})
                    get_llm_telemetry().record_inference(
                        data.get("model") or llm, data.get("prompt_tokens") or 0, data.get("completion_tokens") or 0,
                        time.monotonic() - started, user_id=user_id, conversation_id=conversation_id, llm=llm, stream=False)
                    return data.get("content", "")
                return self._chat_failed(f"chat failed, the node answered {response.status_code}", info)

        except Exception as e:
            return self._chat_failed(f"failed to get a chat response {repr(e)}", info)

    def download(self, source_path: str, download_path: str, asynchronous: bool = True, callback=None, max_retry: int = 5, force_download: bool=False):
        node = self.node_by_type["text_to_image"] # not sure about this. how do we know from which node to download?
        url = f"{self._node_http_base(node)}/downloads/{source_path}"
        server_cert = getattr(node, "ca_cert", None) or ""
        if asynchronous:
            self.download_queue.add(
                url=url, 
                download_path=download_path,
                access_token=self._node_auth_token(),
                server_cert=server_cert,
                max_retry=max_retry,
                force_download=force_download,
                callback=callback)
        else:
            self.download_queue.download(
                url=url, 
                download_path=download_path, 
                access_token=self._node_auth_token(),
                server_cert=server_cert,
                force_download=force_download)    

    def get_model_url(self, model_name) -> Response:
        node = self._get_any_node()
        url = f"{self._node_http_base(node)}/models/{model_name}/url"
        logger.debug(f"get model urls for {model_name} from {url}")
        
        try:
            response = requests.get(
                url,
                **self._node_request_kw(node),
                timeout=30,
            )

            if response.status_code == 200:
                data = response.json()
                return data.get("model_urls", [])

            logger.error(f"failed to get model urls {response.status_code} {response.reason}")
            return []

        except Exception as e:
            logger.error(f"failed to get model urls {repr(e)}")

        return []

    def _get_any_node(self):
        if len(self.nodes) == 0:
            logger.error(f"no nodes contacted")

        # prefer a node we are actually connected to
        for node in self.nodes:
            if node.is_connected():
                return node
        return self.nodes[0]

    def get_registered_models(self) -> list:
        node = self._get_any_node()
        url = f"{self._node_http_base(node)}/models/registered"
        logger.debug(f"get registered models from {url}")

        try:
            response = requests.get(url, **self._node_request_kw(node), timeout=30)
            if response.status_code == 200:
                return response.json().get("models", [])
            logger.error(f"failed to get registered models {response.status_code} {response.reason}")
        except Exception as e:
            logger.error(f"failed to get registered models {repr(e)}")
        return []

    def get_model(self, model_name: str) -> Optional[dict]:
        """model info from a node. {} if the node doesn't know it, None if no node is reachable (yet)"""
        node = self._get_any_node()
        url = f"{self._node_http_base(node)}/models/{model_name}"
        logger.debug(f"get model for {model_name} from {url}")

        try:
            response = requests.get(url, **self._node_request_kw(node), timeout=30)
            if response.status_code == 200:
                return response.json()
            logger.error(f"failed to get model info {response.status_code} {response.reason}")
        except requests.exceptions.ConnectionError:
            logger.info(f"model info for {model_name} not available yet, node {node.addr}:{node.port} not reachable")
            return None
        except Exception as e:
            logger.error(f"failed to get model info {repr(e)}")
        return {}

    def install_model(self, model_name: str, force: bool = False) -> bool:
        if not force and self.is_installed(model_name):
                return True

        model = self.get_model(model_name)
        if model is None:
            logger.info(f"skipping install of {model_name}, no node reachable yet")
            return False
        if not model or not model.get("files"):
            logger.error(f"model {model_name} not registered")
            return False

        files = model["files"]
        install_path = model.get("install_path") or ""
        urls = self.get_model_url(model_name) or []
        url_by_name = {os.path.basename(urlparse(u).path): u for u in urls}

        base = Path("/hub/models")
        ok = True

        for file in files:
            source_url = file["source"]
            source_path = file.get("path") or ""
            filename = os.path.basename(urlparse(source_url).path)
            target_dir = base / install_path / source_path if source_path else base / install_path
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / filename

            if force and target.exists():
                target.unlink(missing_ok=True)

            url = url_by_name.get(filename, source_url)
            try:
                self._download_file(url, target)
            except Exception as e:
                logger.error(f"failed to install {model_name} ({filename}): {e}")
                ok = False

        return ok    

    def is_installed(self, model_name: str) -> bool:
        model = self.get_model(model_name)
        if not model or not model.get("files"):
            return False

        install_path = model.get("install_path") or ""
        base = Path("/hub/models")

        for file in model["files"]:
            source_path = file.get("path") or ""
            filename = os.path.basename(urlparse(file["source"]).path)
            target_dir = base / install_path / source_path if source_path else base / install_path
            if not (target_dir / filename).exists():
                return False

        return True    