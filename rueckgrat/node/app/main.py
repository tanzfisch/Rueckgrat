import json
import re
import os
import asyncio
import concurrent.futures
import requests

from tqdm import tqdm
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from starlette.requests import ClientDisconnect
from fastapi.responses import JSONResponse, StreamingResponse, Response
from contextlib import asynccontextmanager
from pathlib import Path

TTS_VOICES_DIR = Path("/node/voices")  # same folder as VOICES_DIR in utils/tts.py
import os
from pydantic import BaseModel
from typing import Any, Dict, List, Optional
from app.utils import ModelRegistry, LLamaCppInterface, CleanupWorker
from app.utils.capabilities import Modules
from app.utils.node_auth import NodeAuth

from app.common import (
    get_logger, set_log_level, ChatRequestLlama, ChatResponse, ImageRequest, ImageResponse, 
    ModelInfo, GetModelsResponse, InstallModelResponse, InstallModelRequest, 
    GetModelURLResponse, GetModelResponse, RegisteredModel, GetRegisteredModelsResponse,
    MessageQueue, NodeTTSRequest
)
logger = get_logger()

def _llama():
    return LLamaCppInterface(os.getenv("LLAMA_SERVER_HOST") or "host.docker.internal", os.getenv("LLAMA_SERVER_PORT"))

def _instruct():
    return LLamaCppInterface(os.getenv("INSTRUCT_SERVER_HOST") or "host.docker.internal", os.getenv("INSTRUCT_SERVER_PORT"))

def _image_gen():
    from app.utils.image_gen import ImageGen
    return ImageGen()

def _tts():
    from app.utils.tts import TextToSpeech
    return TextToSpeech()

def _stt():
    from app.utils.stt import SpeechToText
    return SpeechToText()

def _embedder():
    from app.utils.embedding import TextEmbedder
    return TextEmbedder()

def _decision():
    from app.utils.decision import DecisionModel
    return DecisionModel()

def _camera_relay():
    from app.utils.camera_relay import CameraRelay
    return CameraRelay()

def _sandbox():
    from app.utils.sandbox_service import SandboxService
    return SandboxService()

# the modules of a node: (service type the hub knows it by, the env flag that installs it, how it is made)
MODULES = [
    ("text_to_text", "USE_LLAMA", _llama),
    ("text_to_instruct", "USE_INSTRUCT_LLAMA", _instruct),
    ("text_to_image", "USE_IMAGE_GEN", _image_gen),
    ("text_to_speech", "USE_TTS", _tts),
    ("speech_to_text", "USE_STT", _stt),
    ("text_to_embedding", "USE_EMBEDDING", _embedder),
    ("text_to_decision", "USE_DECISION", _decision),
    ("camera_relay", "USE_CAMERAS", _camera_relay),     # #273 camera discovery and the go2rtc relay
    ("sandbox", "USE_SANDBOX", _sandbox),               # #245 remote agent sandboxes
]

@asynccontextmanager
async def lifespan(app: FastAPI):
    # every module by the service type the hub knows it by. a module that fails to start or load its model is logged and
    # reported as not loaded (GET /capabilities), it never stops the node: the other modules, the llm too, keep working
    app.state.ready = False     # true once every module is loaded and the node serves (GET /health)
    app.state.modules = modules = Modules()
    for service, flag, factory in MODULES:
        modules.add(service, factory if os.getenv(flag) == "true" else None)
    app.state.llamacpp = modules.get("text_to_text")
    app.state.instruct = modules.get("text_to_instruct")
    app.state.image_gen = modules.get("text_to_image")
    app.state.tts = modules.get("text_to_speech")
    app.state.stt = modules.get("speech_to_text")
    app.state.embedder = modules.get("text_to_embedding")
    app.state.decision = modules.get("text_to_decision")
    app.state.cameras = modules.get("camera_relay")
    app.state.sandbox = modules.get("sandbox")

    # keep image cache clean
    app.state.cleanup_worker = CleanupWorker(folder="/node/images")
    app.state.cleanup_worker.start()

    logger.info("\n"
    "          ╭───────────────────────────╮\n"
    "          │     🚀   Rückgrat   🚀    │\n"
    "          │                           │\n"
    "          │      Node initialized     │\n"
    "          ╰───────────────────────────╯")

    app.state.ready = True
    yield

    app.state.ready = False
    app.state.cleanup_worker.stop()
    if app.state.cameras:
        app.state.cameras.stop()
    if app.state.sandbox:
        app.state.sandbox.stop()
    
    logger.info("node shut down")

from app.utils.sandbox_service import create_sandbox_router

app = FastAPI(lifespan=lifespan)
app.include_router(create_sandbox_router())
node_auth = NodeAuth()

@app.middleware("http")
async def _enforce_node_auth(request: Request, call_next):
    if not node_auth.allows_http_path(request.url.path) and not node_auth.is_authorized(request.headers.get("authorization")):
        return JSONResponse(
            status_code=401,
            content={"detail": "Unauthorized"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await call_next(request)

@app.get("/health")
def health():
    return {"status": "ok", "ready": bool(getattr(app.state, "ready", False))}

@app.get("/capabilities")
def capabilities():
    """which modules can serve now, by service type: {"services": {"text_to_speech": true, ...}}. the hub asks (the node
    does not know the hub): when it connects, after a reconnect and every 30 s"""
    return {"services": app.state.modules.report()}

@app.put("/log-level/{level}")
def _set_log_level(level: str):
    name = level.upper()
    try:
        set_log_level(name)
    except ValueError:
        logger.error("failed to set log level %s", level)
        raise HTTPException(status_code=400, detail=f"invalid log level: {level}")
    return {"log_level": name}

def _llm(request: ChatRequestLlama):
    """the llama-server a chat request asks for (request.llm). "instruct_llm" on a node without the instruct llm: the general one"""
    return app.state.instruct if request.llm == "instruct_llm" and app.state.instruct else app.state.llamacpp

@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequestLlama):
    return _llm(request).chat(request)

@app.post("/image", response_model=ImageResponse)
def image(request: ImageRequest):
    if not app.state.image_gen:
        logger.error(f"Node has not image_gen module loaded")
        return ImageResponse(output="")
    
    registry = ModelRegistry()
    if not registry.has_model(request.model):
        logger.error(f"model {request.model} not found in registry")
        return ImageResponse(output="")

    if not registry.is_installed(request.model):
        try:
            _install_model(name=request.model)
        except Exception as e:
            logger.error(f"Model installation failed for {request.model}: {e}")
            return ImageResponse(output="")
    
    try:
        response = app.state.image_gen.image(request)
    except Exception as e:
        logger.error(f"image generation failed: {e}")
        return ImageResponse(output="", error=str(e))
    if not response:
        logger.error("failed to generate image")
        return ImageResponse(output="", error="image generation failed")
    return response

class CameraScanRequest(BaseModel):
    timeout: float = 6.0

class CameraResolveRequest(BaseModel):
    camera: Dict[str, Any]
    username: str = ""
    password: str = ""


class CameraZoomRequest(CameraResolveRequest):
    """#309 direction "in" or "out" (a step), or position 0.0 wide to 1.0 tele. neither: only where the zoom is"""
    direction: str = ""
    position: Optional[float] = None


class CameraDeterrenceRequest(CameraResolveRequest):
    """#310 trigger or stop camera spotlight/floodlight and/or integrated siren"""
    spotlight: bool = False
    siren: bool = False
    active: bool = True


class CameraSyncRequest(BaseModel):
    cameras: List[Dict[str, Any]]

CAMERA_SCAN_MAX_SECONDS = 30
CAMERA_CHUNK = 64 * 1024

def _cameras():
    """#273 the camera_relay module, 503 when this node has none or its go2rtc does not run"""
    if not app.state.modules.ready("camera_relay"):
        raise HTTPException(status_code=503, detail="no camera relay on this node")
    return app.state.cameras

@app.post("/cameras/scan")
def scan_cameras(request: CameraScanRequest):
    """#273 the cameras on this node's local network: {"cameras": [Camera.to_dict]}. runs when the hub asks (a user's scan)"""
    return {"cameras": _cameras().scan(min(max(request.timeout, 1.0), CAMERA_SCAN_MAX_SECONDS))}

@app.post("/cameras/resolve")
def resolve_camera(request: CameraResolveRequest):
    """#273 a camera's streams with its login: {"streams": [CameraStream.to_dict]}, the urls without credentials, and
    {"info": ...} what the camera tells about itself for its settings (CameraRelay.info), {} if it tells nothing"""
    streams = _cameras().resolve(request.camera, request.username, request.password)
    try:
        info = _cameras().info(request.camera, request.username, request.password, streams)
    except Exception:
        info = {}       # the streams are what matters: a camera whose info fails still gets them
    return {"streams": streams, "info": info}

@app.post("/cameras/zoom")
def camera_zoom(request: CameraZoomRequest):
    """#309 the camera's zoom (ONVIF PTZ): {"supported", "position"}, moved if a direction or position is given. 404 if
    the camera has no ONVIF, 400 for a direction other than in or out"""
    if request.direction not in ("", "in", "out"):
        raise HTTPException(status_code=400, detail="direction must be in or out")
    position = None if request.position is None else min(max(request.position, 0.0), 1.0)
    zoom = _cameras().zoom(request.camera, request.username, request.password, request.direction, position)
    if zoom is None:
        raise HTTPException(status_code=404, detail="the camera has no ONVIF")
    return zoom

@app.post("/cameras/deterrence")
def camera_deterrence(request: CameraDeterrenceRequest):
    """#310 trigger or stop the camera's spotlight/floodlight or siren via ONVIF / vendor command"""
    result = _cameras().deterrence(
        request.camera, request.username, request.password,
        spotlight=request.spotlight, siren=request.siren, active=request.active,
    )
    if result is None:
        return {"supported": False, "spotlight": False, "siren": False, "detail": "the camera has no ONVIF"}
    return result

class CameraFlipRequest(CameraResolveRequest):
    """flipped true or false: the camera turns its picture by 180 degrees itself, or back. None: only whether it does"""
    flipped: Optional[bool] = None


@app.post("/cameras/flip")
def camera_flip(request: CameraFlipRequest):
    """a camera mounted upside down: whether it turns its picture by 180 degrees itself (its own rotation setting, via
    the vendor command or ONVIF), set so first if flipped is given: {"supported", "flipped", "detail"}"""
    result = _cameras().flip(request.camera, request.username, request.password, request.flipped)
    if result is None:
        return {"supported": False, "flipped": None, "detail": "the camera has no ONVIF"}
    return result

class CameraPrivacyRequest(CameraResolveRequest):
    """privacy true or false: the camera turns its privacy mode on or off. None: only whether it is on. cloud_password:
    a Tapo camera's TP-Link cloud account password, if one is stored (newer firmware wants it), never logged"""
    privacy: Optional[bool] = None
    cloud_password: str = ""


@app.post("/cameras/privacy")
def camera_privacy(request: CameraPrivacyRequest):
    """a camera's privacy mode (its lens covered, no picture and no stream), switched by the camera itself (its vendor's
    command): {"supported", "privacy", "detail"}"""
    return _cameras().privacy(request.camera, request.username, request.password, request.cloud_password,
                              request.privacy)

@app.put("/cameras/streams")
def sync_cameras(request: CameraSyncRequest):
    """#273 every camera go2rtc relays, from the hub's db (with the credentials, never logged)"""
    if not _cameras().sync(request.cameras):
        raise HTTPException(status_code=502, detail="go2rtc did not take the streams")
    return {"status": "ok"}

@app.get("/cameras/events")
def camera_events(since: int = 0):
    """#273 the detection's events (movement, people, faces) that changed after the revision since: {"boot", "revision",
    "events": [CameraEvent.to_dict, the snapshot as base64 JPEG], "detection"}. the hub asks every few seconds"""
    return _cameras().events_since(max(0, since))

@app.get("/cameras/detections")
def camera_live_detections():
    """what the detection found last on each camera, for the live view: {"cameras": {name: {"boxes": [{kind,
    label, box, score}]}}, "detection"}. the hub asks while a live view shows the boxes"""
    return _cameras().live_detections()

@app.get("/cameras/events/{uid}/clip")
def camera_event_clip(uid: str, chunk: int | None = None):
    """#273 a chunk of the clip of an event, 5 frames a second (#302, before: one) from 5 s before its start to 5 s after its end, in
    chunks of about 2 minutes: {"chunk": its number, "frames": [{at, image (base64 JPEG)}], "audio": {at, wav (base64)} or None
    (#301 the camera's sound, none without a microphone)}. the hub fetches each chunk (0, 1, ...) once it is sealed
    (the event's clip_chunks), it is forgotten here then. without chunk: the oldest one kept (a hub from before the
    chunks, once the event's clip_complete). 404 while it records or when it is gone"""
    clip = _cameras().event_clip(uid, chunk)
    if clip is None:
        raise HTTPException(status_code=404, detail="no clip")
    return clip

@app.get("/cameras/{name}/{kind}.mp4")
def camera_stream(name: str, kind: str):
    """#273 the camera's live stream as fragmented MP4 from go2rtc, for the hub to pass on, with the camera's privacy
    zones painted black (CameraRelay.live_stream). 404 if it is not relayed"""
    cameras = _cameras()
    stream = cameras.live_stream(name, kind)
    if stream is None:
        raise HTTPException(status_code=404, detail="stream not relayed")
    if stream is False:
        raise HTTPException(status_code=502, detail="live stream not available")

    def chunks():
        try:
            yield from (stream.chunks() if hasattr(stream, "chunks") else stream.iter_content(CAMERA_CHUNK))
        except requests.RequestException:
            pass    # the camera or go2rtc stopped the stream
        finally:
            cameras.close_live_stream(name, stream)
    return StreamingResponse(chunks(), media_type="video/mp4")

@app.post("/cameras/{name}/talk")
def start_camera_talk(name: str):
    """#273 push-to-talk to the camera's speaker: {"token"} of the session the audio goes through (PUT /cameras/talk/{token}).
    409 if the camera takes no audio (no RTSP backchannel), 404 if go2rtc does not relay it"""
    cameras = _cameras()
    token = cameras.start_talk(name)
    if token is None:
        status = 409 if cameras.mp4_url(name, "main") else 404
        raise HTTPException(status_code=status, detail="the camera takes no audio" if status == 409 else "stream not relayed")
    return {"token": token}

@app.put("/cameras/talk/{token}")
async def camera_talk(token: str, request: Request):
    """#273 the talk's audio from the hub as it is recorded (a streamed body, raw PCM 16 bit 16 kHz mono): its end ends the talk"""
    cameras = _cameras()
    session = cameras.talk_session(token)
    if session is None:
        raise HTTPException(status_code=404, detail="no such talk")
    try:
        async for chunk in request.stream():
            session.feed(chunk)
    except ClientDisconnect:
        pass    # the hub went away: the talk is over
    finally:
        cameras.stop_talk(token)
    return {"status": "ok"}

@app.get("/cameras/talk/{token}")
def camera_talk_audio(token: str, request: Request):
    """#273 the talk's audio for go2rtc's ffmpeg (loopback only), as it comes in"""
    session = _cameras().talk_session(token)
    if session is None or request.client is None or request.client.host != "127.0.0.1":
        raise HTTPException(status_code=404, detail="no such talk")
    return StreamingResponse(session.chunks(), media_type="application/octet-stream")

@app.get("/cameras/{name}/snapshot")
def camera_snapshot(name: str):
    """#273 one still image of the camera (its ONVIF snapshot url, else go2rtc's frame), 404 if there is none"""
    image = _cameras().snapshot(name)
    if image is None:
        raise HTTPException(status_code=404, detail="no snapshot")
    return Response(content=image, media_type="image/jpeg")

TTS_BUSY_RETRY_AFTER = 5    # seconds, the Retry-After of a busy answer (the speech queue is full)

@app.post("/tts")
async def tts(body: NodeTTSRequest, request: Request):
    """queued (SpeechQueue): a chat's request (priority "chat") before the background ones, one generation at a time.
    503 with Retry-After when the queue is full: busy, ask again. a request whose client is gone is skipped"""
    if not app.state.tts:
        raise HTTPException(status_code=503, detail="Node has no tts module loaded")
    from app.utils.tts import TTS_MODEL
    from app.utils.speech_queue import QueueBusy
    try:
        # the tts class installs its own model through the registry if it is missing (blocking: not on the event loop)
        await asyncio.to_thread(app.state.tts.install)
    except Exception as e:
        logger.error(f"Model installation failed for {TTS_MODEL}: {e}")
        raise HTTPException(status_code=503, detail=f"tts model {TTS_MODEL} not installed")
    try:
        future = app.state.tts.submit(body.priority, body.text, body.voice, body.exaggeration, body.cfg_weight, body.language)
    except QueueBusy as e:
        logger.warning(f"tts busy: {e}")
        raise HTTPException(status_code=503, detail="tts busy", headers={"Retry-After": str(TTS_BUSY_RETRY_AFTER)})
    try:
        wav = await app.state.tts.wait(future, request.is_disconnected)
    except concurrent.futures.CancelledError:
        return Response(status_code=499)     # the client is gone, no one reads it
    except Exception as e:
        logger.error(f"tts failed: {e!r}")
        raise HTTPException(status_code=500, detail="tts failed")
    return Response(content=wav, media_type="audio/wav")

@app.post("/stt")
async def stt(request: Request, kind: str = "final", language: str = "", vad: bool = False):
    """body: raw 16 kHz mono pcm_s16le audio. kind: final (accurate model) or partial (fast model).
    language: whisper language code, "" = detect it. vad: #301 only the speech, "" when there is none"""
    if not app.state.stt:
        raise HTTPException(status_code=503, detail="Node has no stt module loaded")
    from app.utils.stt import STT_MODELS
    if kind not in STT_MODELS:
        raise HTTPException(status_code=400, detail=f"unknown kind {kind}")
    model_name = STT_MODELS[kind]
    try:
        # the stt class installs its own models through the registry if they are missing
        install_path = await asyncio.to_thread(app.state.stt.install, kind)
    except Exception as e:
        logger.error(f"Model installation failed for {model_name}: {e}")
        raise HTTPException(status_code=503, detail=f"stt model {model_name} not installed")

    pcm16 = await request.body()
    try:
        text = await asyncio.to_thread(app.state.stt.transcribe, pcm16, kind, install_path, language, vad)
    except Exception as e:
        logger.error(f"stt failed: {e!r}")
        raise HTTPException(status_code=500, detail="stt failed")
    return {"text": text}

MAX_EMBED_TEXTS = 64
MAX_EMBED_CHARS = 2000

class EmbedRequest(BaseModel):
    texts: List[str]
    query: bool = False    # True: search queries, False: passages that are stored

@app.post("/embed")
async def embed(request: EmbedRequest):
    """text embeddings, one vector per text in order: {"vectors": [[floats], ...]}"""
    if not app.state.embedder:
        raise HTTPException(status_code=503, detail="Node has no embedding module loaded")
    if not request.texts or len(request.texts) > MAX_EMBED_TEXTS or any(len(t) > MAX_EMBED_CHARS for t in request.texts):
        raise HTTPException(status_code=400, detail=f"1 to {MAX_EMBED_TEXTS} texts of max {MAX_EMBED_CHARS} characters")
    try:
        vectors = await asyncio.to_thread(app.state.embedder.embed, request.texts, request.query)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        logger.error(f"embedding failed: {e!r}")
        raise HTTPException(status_code=500, detail="embedding failed")
    return {"vectors": vectors}

MAX_DECIDE_QUESTIONS = 64
MAX_DECIDE_CHARS = 4000

class DecideRequest(BaseModel):
    state: str                              # the text the questions are about
    questions: Dict[str, Dict[str, Any]]    # laya questions by id: {"type": "choice"|"score"|"noul", "instructions": ..., "criteria": ...}
    whole: List[str] = []                   # ids of questions also judged on the whole state, not only chunk by chunk

@app.post("/decide")
async def decide(request: DecideRequest):
    """laya typed decisions, all questions in one forward pass per chunk of the state: {"answers": {id: {"type": "noul",
    "noul": P(true), ...}}, "whole_answers": {id: ...}}. whole_answers: the whole ids judged on the whole state, {} for a
    state of a single chunk"""
    if not app.state.decision:
        raise HTTPException(status_code=503, detail="Node has no decision module loaded")
    if not request.state or len(request.state) > MAX_DECIDE_CHARS or not request.questions or len(request.questions) > MAX_DECIDE_QUESTIONS:
        raise HTTPException(status_code=400, detail=f"a state of max {MAX_DECIDE_CHARS} characters and 1 to {MAX_DECIDE_QUESTIONS} questions")
    try:
        answers, whole_answers = await asyncio.to_thread(app.state.decision.decide, request.state, request.questions, tuple(request.whole))
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))    # laya refuses malformed questions with ValueError
    except Exception as e:
        logger.error(f"decision failed: {e!r}")
        raise HTTPException(status_code=500, detail="decision failed")
    return {"answers": answers, "whole_answers": whole_answers}

VOICE_ID_PATTERN = r"[\w.-]+"
MAX_VOICE_BYTES = 20 * 1024 * 1024

@app.head("/voices/{voice_id}")
def has_voice(voice_id: str):
    """lets the hub check whether a voice wav is already in the local cache"""
    if not re.fullmatch(VOICE_ID_PATTERN, voice_id) or not (TTS_VOICES_DIR / f"{voice_id}.wav").exists():
        raise HTTPException(status_code=404, detail="voice not found")
    return Response(status_code=200)

@app.put("/voices/{voice_id}")
async def store_voice(voice_id: str, request: Request):
    """the hub pushes a voice wav here (raw body). the node never calls the hub"""
    if not re.fullmatch(VOICE_ID_PATTERN, voice_id):
        raise HTTPException(status_code=400, detail="invalid voice id")
    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="empty voice file")
    if len(data) > MAX_VOICE_BYTES:
        raise HTTPException(status_code=413, detail="voice file too large")
    TTS_VOICES_DIR.mkdir(parents=True, exist_ok=True)
    path = TTS_VOICES_DIR / f"{voice_id}.wav"
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)  # atomic, a half written file is never used by tts
    logger.debug(f"cached voice {voice_id} ({len(data)} bytes)")
    return {"status": "ok", "voice_id": voice_id}

@app.delete("/voices/{voice_id}")
def drop_voice(voice_id: str):
    """the hub removes a cached voice after it was deleted on the hub"""
    if re.fullmatch(VOICE_ID_PATTERN, voice_id):
        (TTS_VOICES_DIR / f"{voice_id}.wav").unlink(missing_ok=True)
    return {"status": "ok", "voice_id": voice_id}

@app.get("/downloads/{file_path:path}")
async def download_file(file_path: str):
    base_path = Path("/node").resolve()
    path = (base_path / file_path).resolve()

    # only what the hub fetches: generated images and model files. /node also holds the config
    # (infrastructure.json with the tunnel token) and the code, and this endpoint has no auth
    allowed = [base_path / "images", base_path / "models"]
    if not any(path.is_relative_to(folder) and path != folder for folder in allowed):
        raise HTTPException(status_code=400, detail="Invalid path")

    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File not found")

    file_size = os.path.getsize(path)
    filename = path.name

    def iterfile():
        with open(path, "rb") as f:
            with tqdm(total=file_size, unit="B", unit_scale=True, desc=filename) as pbar:
                while chunk := f.read(1024 * 64):  # 64KB chunks
                    yield chunk
                    pbar.update(len(chunk))

    return StreamingResponse(
        iterfile(),
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

# fixed paths before /models/{model_name}: fastapi matches routes in declaration order
@app.get("/models/registered", response_model=GetRegisteredModelsResponse)
def get_registered_models():
    registry = ModelRegistry()
    models = []
    for model_name in registry.get_models():
        model = registry.get_model(model_name) or {}
        models.append(RegisteredModel(name=model_name, type=model.get("type")))
    return GetRegisteredModelsResponse(models=models)

@app.get("/models/{model_name}", response_model=GetModelResponse)
def get_model(model_name: str):
    registry = ModelRegistry()
    model = registry.get_model(model_name)
    if not model:
        raise HTTPException(status_code=404, detail=f"Model '{model_name}' not registered")
    installed = bool(registry.is_installed(model_name))
    return GetModelResponse(
        name=model_name,
        type=model.get("type"),
        description=model.get("description") or "",
        comment=model.get("comment") or "",
        compatibility=model.get("compatibility"),
        install_path=model.get("install_path") or "",
        files=model.get("files") or [],
        installed=installed,
        size_bytes=registry.get_size(model_name) if installed else 0,
    )

@app.get("/models/{model_name}/url")
def get_model_url(model_name: str):
    registry = ModelRegistry()
    if not registry.has_model(model_name):
        raise HTTPException(status_code=404, detail=f"Model '{model_name}' not registered")
    sources = registry.get_urls(model_name) or []
    return GetModelURLResponse(
        model_urls=sources
    )

@app.get("/models", response_model=GetModelsResponse)
def get_models(type_filter: Optional[str] = None, verbose: bool = False):
    registry = ModelRegistry()
    
    models_list: List[ModelInfo] = []
    
    for model_name in registry.get_models(type_filter):
        installed = registry.is_installed(model_name)
        size_gb = registry.get_size(model_name) / 1024**3     # get_size is in bytes
        description = registry.get_description(model_name)
        
        models_list.append(ModelInfo(
            name=model_name,
            type=(registry.get_model(model_name) or {}).get("type") or "",
            installed=bool(installed),
            size_gb=size_gb,
            description=description
        ))
    
    return GetModelsResponse(
        models=models_list
    )

def _install_model(name: str, alternative_server: str=None, force_install: bool=False):
    registry = ModelRegistry()
    
    if not registry.has_model(name):
        logger.error(f"model {name} not found in registry")
        raise HTTPException(
            status_code=404, 
            detail=f"Model '{name}' not registered"
        )
    
    installed_cfg = registry.install_model(name, alternative_server, force_install)
    
    if not installed_cfg:
        logger.error(f"Failed to install model {name}")
        raise HTTPException(
            status_code=500, 
            detail=f"Failed to install model '{name}'"
        )

@app.post("/models/install", response_model=InstallModelResponse)
def install_model(request: InstallModelRequest):
    try:
        _install_model(request.name, request.source, request.force)
        size_bytes = ModelRegistry().get_size(request.name)
        return InstallModelResponse(
           name=request.name,
           size_gb=round(size_bytes / (1024 ** 3), 2)
        )
         
    except HTTPException:
        raise   # already has the right status (404 unknown model, 500 install failed)
    except Exception as e:
        logger.error(f"Model installation failed for {request.name}: {e}")
        raise HTTPException(
            status_code=500, 
            detail=f"Installation failed: {str(e)}"
        )

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    if not node_auth.is_authorized(websocket.headers.get("authorization")):
        await websocket.close(code=4001, reason="Unauthorized")
        return
    await websocket.accept()

    closed = asyncio.Event()
    chats = set()  # running chat threads, referenced so they aren't garbage collected
    llms = {}      # stream id -> the llama-server it runs on, a cancel goes there

    async def safe_close(code: int = 1000):
        if not closed.is_set():
            closed.set()
            try:
                await websocket.close(code=code)
            except RuntimeError:
                # already closed at ASGI level
                pass

    # recieve from client
    async def receiver():
        try:
            while not closed.is_set():
                text = await websocket.receive_text()
                data = json.loads(text)

                if "chat" in data:
                    # in a thread, so this keeps reading (cancels, a second chat for llama-server's other slot).
                    # MessageQueue is locked, safe to fill from the thread
                    chat_request = ChatRequestLlama(**data["chat"])
                    llm = llms[chat_request.stream_id] = _llm(chat_request)
                    chat = asyncio.create_task(asyncio.to_thread(llm.chat, chat_request, lambda message: MessageQueue().send_data(message)))
                    chats.add(chat)
                    chat.add_done_callback(chats.discard)
                    chat.add_done_callback(lambda _, stream_id=chat_request.stream_id: llms.pop(stream_id, None))

                elif "cancel" in data:
                    if data["cancel"] in llms:
                        llms[data["cancel"]].cancel(data["cancel"])
                
                else:                    
                    logger.error(f"unknown request")
                    MessageQueue().send_data({"error": "unknown request", "data": data})

        except WebSocketDisconnect:
            print("Client disconnected (receiver)")
            await safe_close()

        except Exception as e:
            logger.error(f"receiver failure {repr(e)}")
            await safe_close(code=1011)

    # send to client
    async def sender():
        try:
            while not closed.is_set():
                message = MessageQueue().pop_message()
                if message:
                    try:
                        await websocket.send_text(json.dumps(message))
                    except RuntimeError:
                        break
                else:
                    await asyncio.sleep(0.01)

        except WebSocketDisconnect:
            print("Client disconnected (sender)")
            await safe_close()

        except Exception as e:
            logger.error(f"sender failure {repr(e)}")
            await safe_close(code=1011)

    receiver_task = asyncio.create_task(receiver())
    sender_task = asyncio.create_task(sender())

    done, pending = await asyncio.wait(
        [receiver_task, sender_task],
        return_when=asyncio.FIRST_EXCEPTION
    )

    await safe_close()

    for task in pending:
        task.cancel()

    await asyncio.gather(*pending, return_exceptions=True)
