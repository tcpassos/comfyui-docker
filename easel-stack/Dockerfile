# =============================================================================
#  easel-stack: one pod with a chat that draws.
#    Open WebUI (chat) -> llama-server (vision LLM) -> easel (MCP) -> ComfyUI
#  Built on comfyui-cloud, which already brings ComfyUI, nginx and provisioning.
#
#  Build (the easel repo is private, so it comes in as a named build context):
#    docker build -f easel-stack/Dockerfile \
#        --build-context easel=../easel \
#        -t tcpassos/easel-stack:<version> easel-stack
#
#  Public port: 8080 (Open WebUI, with its own login, and /images/ from easel).
#  ComfyUI (8188), llama-server (8000) and easel's /mcp (8765) stay inside.
# =============================================================================

ARG BASE_IMAGE=tcpassos/comfyui-cloud:latest
ARG BUILD_IMAGE=pytorch/pytorch:2.12.0-cuda13.0-cudnn9-devel

# ----- llama-server, built against the same CUDA and OS as the base ----------
FROM ${BUILD_IMAGE} AS llama
ARG LLAMA_CPP_REF=v1.1.0
# 80 A100, 86 A40/A6000/30xx, 89 L40S/6000 Ada/40xx, 90 H100, 120 Blackwell
ARG CUDA_ARCHS="80;86;89;90;120"
# nvcc needs a few GB per job; raise on a build machine with more memory.
ARG BUILD_JOBS=4
RUN apt-get update && apt-get install -y --no-install-recommends \
        git cmake build-essential ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch "${LLAMA_CPP_REF}" https://github.com/ggml-org/llama.cpp /src
WORKDIR /src
RUN cmake -B build \
        -DGGML_CUDA=ON \
        -DGGML_NATIVE=OFF \
        -DBUILD_SHARED_LIBS=OFF \
        -DLLAMA_CURL=OFF \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_CUDA_ARCHITECTURES="${CUDA_ARCHS}" \
    && cmake --build build --target llama-server -j"${BUILD_JOBS}" \
    && install -D build/bin/llama-server /out/llama-server

# ----- the stack --------------------------------------------------------------
FROM ${BASE_IMAGE}

ARG OPEN_WEBUI_VERSION=0.13.5
ENV OPEN_WEBUI_VERSION=${OPEN_WEBUI_VERSION}

COPY --from=llama /out/llama-server /usr/local/bin/llama-server
# The runtime base has no system CUDA libraries: they come with PyTorch's pip
# packages. Register that folder so llama-server finds libcudart/libcublas 13.
RUN echo /usr/local/lib/python3.12/dist-packages/nvidia/cu13/lib > /etc/ld.so.conf.d/cuda-pip.conf \
    && ldconfig \
    && ldd /usr/local/bin/llama-server | grep -q "libcudart.so.13 => /" \
    && ldd /usr/local/bin/llama-server | grep -q "libcublas.so.13 => /"

# Open WebUI in its own venv, with CPU-only torch: the GPU belongs to ComfyUI and
# the LLM, and Open WebUI only uses torch for its local embedding model.
# The base sets UV_SYSTEM_PYTHON=1, so name the venv's python explicitly: without
# it uv installs into the system python, over ComfyUI's CUDA torch.
RUN uv venv /opt/open-webui --python 3.12 \
    && uv pip install --python /opt/open-webui/bin/python --no-cache \
        --index-url https://download.pytorch.org/whl/cpu torch \
    && uv pip install --python /opt/open-webui/bin/python --no-cache \
        "open-webui==${OPEN_WEBUI_VERSION}" \
    && /opt/open-webui/bin/python -c "import open_webui" \
    && python3 -c "import torch; assert torch.version.cuda, 'system torch lost CUDA'"

# easel, from the build context named "easel" (a checkout of the easel repo).
COPY --from=easel pyproject.toml uv.lock README.md /opt/easel/
COPY --from=easel src /opt/easel/src
COPY --from=easel models /opt/easel/models
COPY --from=easel skills /opt/easel/skills
RUN cd /opt/easel \
    && UV_PROJECT_ENVIRONMENT=/opt/easel/.venv uv sync --frozen --no-dev --python 3.12

# mcp-danbooru: the Danbooru tag tools and character lookups, in its own venv (it
# runs on mcp 1.x, easel on 2.x). Pinned to a commit; its data ships in the wheel.
# The embedding model for suggest_tags is downloaded now, not on every boot.
ARG MCP_DANBOORU_REF=b94f0f976c0beea7bdbecf0862894073904d0b16
ENV FASTEMBED_CACHE_PATH=/opt/fastembed-cache
RUN uv venv /opt/mcp-danbooru --python 3.12 \
    && uv pip install --python /opt/mcp-danbooru/bin/python --no-cache \
        "mcp-danbooru-characters @ git+https://github.com/tcpassos/mcp-danbooru-characters@${MCP_DANBOORU_REF}" \
    && /opt/mcp-danbooru/bin/python -c "from mcp_danbooru.tag_search import warm; warm()" \
    && /opt/mcp-danbooru/bin/python -c "import json; from mcp_danbooru import server; \
assert json.loads(server.check_tags(['long hair']))['summary'] == {'ok': 1}; \
assert len(server._BY_ID) > 20000"

# The default image model's file list: the base entrypoint installs it on the
# first boot when no CONFIG_URL is given (it reads /opt/baked-config.json).
RUN cp /opt/easel/models/anima/comfyforge.json /opt/baked-config.json

COPY fetch-model.py /usr/local/bin/easel-fetch-model
COPY provision-webui.py /usr/local/bin/easel-provision-webui
COPY start.sh /usr/local/bin/easel-stack-start
COPY nginx-stack.conf /opt/easel-stack/nginx-stack.conf
RUN chmod +x /usr/local/bin/easel-fetch-model /usr/local/bin/easel-provision-webui \
              /usr/local/bin/easel-stack-start

# Defaults: the model validated on 2026-12-01 (see README.md in this folder).
ENV LLM_URL=https://huggingface.co/huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF/resolve/main/Huihui-Qwen3.8-27B-abliterated-UD-Q4_K_XL.gguf \
    LLM_SHA256=ebbc66b45cf36bf47dc052d560337ff047a8b4eef851c8919d83d623703b6aa4 \
    MMPROJ_URL=https://huggingface.co/huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF/resolve/main/mmproj-model-bf16.gguf \
    LLM_CTX=32768 \
    STACK_PORT=8080 \
    INSTALL_SAGE=false

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=1200s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/health >/dev/null || exit 1

ENTRYPOINT ["/usr/local/bin/easel-stack-start"]
