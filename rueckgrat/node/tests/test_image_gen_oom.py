"""Unit tests for ImageGen OOM recovery / GPU cleanup."""
import sys
import types
from contextlib import contextmanager
from pathlib import Path
import pytest


class _FakeOOM(RuntimeError):
    pass


def _make_fake_torch(hip="6.2"):
    state = {"sync": 0, "empty": 0, "ipc": 0, "inference_mode_entries": 0}

    @contextmanager
    def inference_mode():
        state["inference_mode_entries"] += 1
        yield

    cuda = types.SimpleNamespace(
        is_available=lambda: True,
        get_device_name=lambda _i: "AMD Radeon RX 7900",
        synchronize=lambda: state.__setitem__("sync", state["sync"] + 1),
        empty_cache=lambda: state.__setitem__("empty", state["empty"] + 1),
        ipc_collect=lambda: state.__setitem__("ipc", state["ipc"] + 1),
    )
    class _Gen:
        def __init__(self, device=None): self.device = device
        def manual_seed(self, seed): return self

    fake_torch = types.ModuleType("torch")
    fake_torch.cuda = cuda
    fake_torch.version = types.SimpleNamespace(hip=hip, cuda=None)
    fake_torch.bfloat16 = "bf16"
    fake_torch.float16 = "fp16"
    fake_torch.float32 = "fp32"
    fake_torch.OutOfMemoryError = _FakeOOM
    fake_torch.Generator = _Gen
    fake_torch.inference_mode = inference_mode
    return fake_torch, state


def _load_image_gen_module(monkeypatch, hip="6.2"):
    fake_torch, state = _make_fake_torch(hip=hip)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    fake_diffusers = types.ModuleType("diffusers")
    for name in ("DPMSolverMultistepScheduler", "FluxPipeline", "FluxTransformer2DModel", "StableDiffusionXLPipeline"):
        setattr(fake_diffusers, name, type(name, (), {}))
    monkeypatch.setitem(sys.modules, "diffusers", fake_diffusers)
    sys.modules.pop("app.utils.image_gen", None)
    import app.utils.image_gen as mod
    return mod, state


def test_image_gen_frees_memory_and_uses_inference_mode(monkeypatch, tmp_path):
    mod, state = _load_image_gen_module(monkeypatch)
    gen = object.__new__(mod.ImageGen)
    gen.device = "cuda"
    gen.model = Path("m.safetensors")
    gen.faceid = None
    gen.faceid_attached = False
    gen.compel = lambda p: ("emb", "pool")
    gen.pipe = lambda **kw: types.SimpleNamespace(images=["IMG_OK"])
    gen._load = lambda model, model_name="": gen.pipe

    img = gen._generate("a boat", model=Path("m.safetensors"), width=1024, height=768)
    assert img == "IMG_OK"
    assert state["inference_mode_entries"] == 1
    assert state["empty"] >= 1
    assert state["ipc"] >= 1


def test_image_gen_oom_unloads_and_retries_once(monkeypatch):
    mod, state = _load_image_gen_module(monkeypatch)
    gen = object.__new__(mod.ImageGen)
    gen.device = "cuda"
    gen.model = Path("m.safetensors")
    gen.faceid = None
    gen.faceid_attached = False
    gen.compel = None
    calls = {"n": 0, "unloads": 0}

    def fake_pipe(prompt, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _FakeOOM("HIP out of memory. Tried to allocate 1.12 GiB")
        return types.SimpleNamespace(images=["RECOVERED_IMG"])

    gen.pipe = fake_pipe
    gen._load = lambda model, model_name="": fake_pipe
    orig_unload = mod.ImageGen._unload
    def tracked_unload(self):
        calls["unloads"] += 1
        orig_unload(self)
    monkeypatch.setattr(mod.ImageGen, "_unload", tracked_unload)

    img = gen._generate("a boat", model=Path("m.safetensors"))
    assert img == "RECOVERED_IMG"
    assert calls["n"] == 2
    assert calls["unloads"] == 1
    assert state["empty"] >= 2


def test_image_gen_persistent_oom_unloads_and_raises_clear_error(monkeypatch):
    mod, state = _load_image_gen_module(monkeypatch)
    gen = object.__new__(mod.ImageGen)
    gen.device = "cuda"
    gen.model = Path("m.safetensors")
    gen.faceid = None
    gen.faceid_attached = False
    gen.compel = None
    unloads = {"n": 0}

    def always_oom(prompt, **kw):
        raise _FakeOOM("HIP out of memory")

    gen.pipe = always_oom
    gen._load = lambda model, model_name="": always_oom
    orig_unload = mod.ImageGen._unload
    def tracked_unload(self):
        unloads["n"] += 1
        orig_unload(self)
    monkeypatch.setattr(mod.ImageGen, "_unload", tracked_unload)

    with pytest.raises(RuntimeError, match="out of GPU memory"):
        gen._generate("a boat", model=Path("m.safetensors"))
    assert unloads["n"] == 2
    assert gen.pipe is None
