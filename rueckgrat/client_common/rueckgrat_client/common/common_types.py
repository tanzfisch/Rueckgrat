from pydantic import BaseModel, Field, model_serializer
from typing import List, Optional

class ChatRequest(BaseModel):
    contact_id: int
    conversation_id: int
    role: str
    name: str
    content: str
    temperature: float
    poll_answer: Optional[dict] = None   # {"message_id", "chosen": [options]}: the content answers that message's poll
    language: str = ""                    # user UI language code (e.g. "de", "en"), fallback for reply language

class ChatResponse(BaseModel):
    role: str
    content: str
    think: str = ""
    finish_reason: str = ""     # llama.cpp's: "stop", "length" (max_tokens reached, cut off); "" when unknown
    prompt_tokens: int = 0      # the llm's token counts of the call, 0 when unknown
    completion_tokens: int = 0
    model: str = ""             # the model llama.cpp answered with, "" when unknown

class ChatRequestLlama(BaseModel):
    messages: list[dict]
    temperature: float
    seed: int
    max_new_tokens: int
    context_size: int
    stream: bool = False
    conversation_id: int = -1
    stream_id: str | None = None
    timeout: float | None = None     # seconds the node waits for llama.cpp, None = its default (600 non-streamed, 240 streamed)
    json_schema: dict | None = None  # the reply must be json matching this schema (llama.cpp grammar), None = free text
    llm: str = "llm"                  # which llm answers: "llm" (the general one) or "instruct_llm" (the small instruct one, the node's text_to_instruct)

class ImageRequest(BaseModel):
    positive_prompt: str
    negative_prompt: str = "low quality, artifacts, missing limbs, bad hands"
    seed: int = 1337
    width: int = 256
    height: int = 256
    steps: int = 10         
    cfg: float = 7.5        
    model: str
    output: str
    reference_image_key: str = ""                               # face reference (FaceID): file key of the current profile image on the hub (contact or user)
    reference_image_b64: str = Field(default="", exclude=True)  # the image bytes of reference_image_key (base64)

    @model_serializer(mode="wrap")
    def _drop_empty_reference(self, handler):
        data = handler(self)
        if isinstance(data, dict) and not self.reference_image_key:
            data.pop("reference_image_key", None)
        return data

# #271 the resolution presets of the image tool: aspect ratio -> (width, height), about 1 MP, multiples of 64.
# the app's dropdown and the hub's check of a request use this one list (app/common is mounted into the hub and the node)
IMAGE_RESOLUTIONS: dict[str, tuple[int, int]] = {
    "1:1": (1024, 1024),
    "4:3": (1152, 896),
    "3:4": (896, 1152),
    "3:2": (1216, 832),
    "2:3": (832, 1216),
    "16:9": (1344, 768),
    "9:16": (768, 1344),
}
DEFAULT_IMAGE_RESOLUTION = "1:1"


def image_resolution(width, height) -> tuple[int, int]:
    """(width, height) if both are positive ints (a preset or a custom size), else the default 1:1"""
    try:
        size = (int(width), int(height))
    except (TypeError, ValueError):
        size = None
    if size is not None and size[0] > 0 and size[1] > 0:
        return size
    return IMAGE_RESOLUTIONS[DEFAULT_IMAGE_RESOLUTION]


def resolution_text(width, height) -> str:
    return f"{width}\u00d7{height}"


# #271 the quality presets of the image tool: name -> steps, Normal (40) is the default
IMAGE_QUALITIES: dict[str, int] = {"Fast": 20, "Normal": 40, "High": 60}
DEFAULT_IMAGE_QUALITY = "Normal"


def image_steps(quality) -> int:
    """the steps of a quality preset, Normal for anything else"""
    return IMAGE_QUALITIES.get(quality, IMAGE_QUALITIES[DEFAULT_IMAGE_QUALITY])


def image_quality(steps) -> str:
    """the preset with these steps (an image's stored generation), Normal if there is none"""
    return next((name for name, value in IMAGE_QUALITIES.items() if value == steps), DEFAULT_IMAGE_QUALITY)


def exact_steps(steps) -> int | None:
    """#272 the steps if it is a positive int, else None (the quality preset decides)"""
    try:
        steps = int(steps)
    except (TypeError, ValueError):
        return None
    return steps if steps > 0 else None


# #271 how many images one request may make: one per seed (seed, seed + 1, ...), each its own file and generation
MAX_IMAGE_BATCH = 4
MAX_IMAGE_SEED = 2**31 - 1


def image_batch(batch) -> int:
    """the batch size 1..MAX_IMAGE_BATCH, 1 for anything else"""
    try:
        batch = int(batch)
    except (TypeError, ValueError):
        return 1
    return batch if 1 <= batch <= MAX_IMAGE_BATCH else 1


def image_seed(seed) -> int | None:
    """the seed if it is an int in 0..MAX_IMAGE_SEED, else None (the hub picks a random one)"""
    try:
        seed = int(seed)
    except (TypeError, ValueError):
        return None
    return seed if 0 <= seed <= MAX_IMAGE_SEED else None


class ImageResponse(BaseModel):
    output: str
    error: str = ""

class GetMessagesRequest(BaseModel):
    max_messages: int = 100

class ModelInfo(BaseModel):
    name: str
    type: str
    installed: bool
    size_gb: Optional[float] = None
    description: Optional[str] = None

class GetModelsResponse(BaseModel):
    models: List[ModelInfo]

class InstallModelRequest(BaseModel):
    name: str
    source: Optional[str] = None
    force: bool = False

class InstallModelResponse(BaseModel):
    name: str
    size_gb: Optional[float] = None

class GetModelURLResponse(BaseModel):
    model_urls: list[str]

class GetModelResponse(BaseModel):
    name: str
    type: Optional[str] = None
    description: str = ""
    comment: str = ""
    compatibility: Optional[dict | list | str] = None
    install_path: str = ""
    files: list[dict] = []
    installed: bool = False
    size_bytes: int = 0

class RegisteredModel(BaseModel):
    name: str
    type: Optional[str] = None

class GetRegisteredModelsResponse(BaseModel):
    models: list[RegisteredModel]    

class NodeTTSRequest(BaseModel):
    text: str
    voice: str = ""
    exaggeration: float = 0.5
    cfg_weight: float = 0.5
    language: str = ""  # multilingual model only, "" or unsupported = detected from the text
    priority: str = "chat"  # "chat" (someone waits: first in the node's queue) or "background" (a job, task or companion pass)

class HubTTSRequest(BaseModel):
    text: str
    voice: str = ""