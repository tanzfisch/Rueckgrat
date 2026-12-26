FROM python:3.11-slim

WORKDIR /node

RUN useradd -m nodeuser \
 && groupadd -f video \
 && groupadd -f render \
 && usermod -aG video,render nodeuser \
 && mkdir -p /node/images /node/voices \
 && chown -R nodeuser:nodeuser /node/images /node/voices

COPY requirements_base.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements_base.txt

COPY requirements_image_gen.txt requirements_tts.txt requirements_stt.txt requirements_embedding.txt requirements_decision.txt ./
ARG INSTALL_IMAGE_GEN=false
ARG INSTALL_TTS=false
ARG INSTALL_STT=false
ARG INSTALL_EMBEDDING=false
ARG INSTALL_DECISION=false
ARG TORCH_BACKEND=cpu
ENV USE_IMAGE_GEN=$INSTALL_IMAGE_GEN
ENV USE_TTS=$INSTALL_TTS
ENV USE_STT=$INSTALL_STT
ENV USE_EMBEDDING=$INSTALL_EMBEDDING
ENV USE_DECISION=$INSTALL_DECISION
ENV TORCH_BACKEND=$TORCH_BACKEND

# insightface (face reference, requirements_image_gen.txt) ships as source only and compiles a c++ extension
RUN if [ "$INSTALL_IMAGE_GEN" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends build-essential && rm -rf /var/lib/apt/lists/*; \
    fi

ARG TORCH_CUDA_INDEX=cu128
ARG TORCH_ROCM_INDEX=rocm6.3

RUN --mount=type=cache,target=/root/.cache/pip \
    if [ "$INSTALL_IMAGE_GEN" = "true" ] || [ "$INSTALL_TTS" = "true" ] || [ "$INSTALL_DECISION" = "true" ]; then \
      case "$TORCH_BACKEND" in \
        rocm) IDX="https://download.pytorch.org/whl/${TORCH_ROCM_INDEX}" ;; \
        cuda) IDX="https://download.pytorch.org/whl/${TORCH_CUDA_INDEX}" ;; \
        xpu)  IDX="https://download.pytorch.org/whl/xpu" ;; \
        *)    IDX="https://download.pytorch.org/whl/cpu" ;; \
      esac; \
      pip install --index-url "$IDX" torch torchvision torchaudio; \
    fi && \
    if [ "$INSTALL_IMAGE_GEN" = "true" ]; then \
      pip install Cython numpy && \
      pip install --no-build-isolation -r requirements_image_gen.txt; \
    fi && \
    if [ "$INSTALL_TTS" = "true" ]; then \
      pip install -r requirements_tts.txt && \
      pip install --no-deps chatterbox-tts; \
    fi && \
    if [ "$INSTALL_STT" = "true" ]; then \
      pip install -r requirements_stt.txt && \
      { [ "$TORCH_BACKEND" != "cuda" ] || pip install nvidia-cublas-cu12 nvidia-cudnn-cu12; }; \
    fi && \
    if [ "$INSTALL_EMBEDDING" = "true" ]; then \
      pip install -r requirements_embedding.txt; \
    fi && \
    if [ "$INSTALL_DECISION" = "true" ]; then \
      pip install -r requirements_decision.txt; \
    fi && \
    if [ "$TORCH_BACKEND" = "cuda" ]; then \
      python -c "import glob, pathlib; dirs = sorted(glob.glob('/usr/local/lib/python*/site-packages/nvidia/*/lib')); pathlib.Path('/etc/ld.so.conf.d/nvidia-pip.conf').write_text(''.join(d + '\n' for d in dirs))" && \
      ldconfig; \
    fi

ARG INSTALL_LLAMA=false
ENV USE_LLAMA=$INSTALL_LLAMA
ARG INSTALL_INSTRUCT_LLAMA=false
ENV USE_INSTRUCT_LLAMA=$INSTALL_INSTRUCT_LLAMA

# #273 the camera relay: zeroconf (mDNS discovery), go2rtc, the unmodified release binary (MIT), checked against its sha256,
# and ffmpeg, which go2rtc runs to turn a camera's audio (G.711) into AAC for listening, video stays copied
ARG INSTALL_CAMERAS=false
ENV USE_CAMERAS=$INSTALL_CAMERAS
ARG GO2RTC_VERSION=1.10.0
ARG GO2RTC_SHA256_AMD64=4446615151954aa0dd107f69f93cbc643058d891c685c02ac93c385c67c5b922
ARG GO2RTC_SHA256_ARM64=60cf1bd3fa7fe6fbcbcba94fc61fc628a7576b14e4b485609b68160c86900b58
COPY requirements_cameras.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    if [ "$INSTALL_CAMERAS" = "true" ]; then \
      apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/* && \
      pip install -r requirements_cameras.txt && \
      arch="$(dpkg --print-architecture)" && \
      case "$arch" in \
        amd64) sum="$GO2RTC_SHA256_AMD64" ;; \
        arm64) sum="$GO2RTC_SHA256_ARM64" ;; \
        *) echo "no go2rtc build for $arch"; exit 1 ;; \
      esac && \
      python -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], '/usr/local/bin/go2rtc')" \
        "https://github.com/AlexxIT/go2rtc/releases/download/v$GO2RTC_VERSION/go2rtc_linux_$arch" && \
      echo "$sum  /usr/local/bin/go2rtc" | sha256sum -c - && \
      chmod 755 /usr/local/bin/go2rtc; \
    fi

ARG INSTALL_SANDBOX=false
ENV USE_SANDBOX=$INSTALL_SANDBOX
COPY requirements_sandbox.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    if [ "$INSTALL_SANDBOX" = "true" ]; then \
      pip install -r requirements_sandbox.txt; \
    fi

COPY app app
COPY data data

RUN mkdir -p /node/app/config && chown -R nodeuser:nodeuser /node/app/config

USER nodeuser

EXPOSE ${NODE_PORT}
CMD ["sh", "-c", "TLS_ARGS=''; if [ -n \"${NODE_TLS_CERT:-}\" ] && [ -n \"${NODE_TLS_KEY:-}\" ] && [ -f \"${NODE_TLS_CERT}\" ] && [ -f \"${NODE_TLS_KEY}\" ]; then TLS_ARGS=\"--ssl-certfile ${NODE_TLS_CERT} --ssl-keyfile ${NODE_TLS_KEY}\"; fi; exec python -u -m uvicorn app.main:app --host 0.0.0.0 --port ${NODE_PORT} $TLS_ARGS"]