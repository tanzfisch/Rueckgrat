from pathlib import Path


DOCKERFILE = Path(__file__).resolve().parents[1] / "Dockerfile"


def test_stt_cuda_installs_cublas_and_cudnn_without_torch():
    """#333: STT-only CUDA nodes skip PyTorch, so faster-whisper/ctranslate2 still need cuBLAS/cuDNN."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "nvidia-cublas-cu12" in text
    assert "nvidia-cudnn-cu12" in text


def test_cuda_registers_pip_nvidia_libs_with_ldconfig():
    """#333: ctranslate2 dlopens libcublas.so.12 via the dynamic linker, not PyTorch's rpath."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "/etc/ld.so.conf.d/nvidia-pip.conf" in text
    assert "site-packages/nvidia/*/lib" in text
    assert "ldconfig" in text
