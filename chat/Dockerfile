# =============================================================================
#  comfyui-cloud-chat: comfyui-cloud plus a chat that draws.
#    Open WebUI (chat) -> llama-server (vision LLM) -> arthouse (MCP) -> ComfyUI
#  Built on comfyui-cloud, which already brings ComfyUI, nginx and provisioning.
#
#  Build:
#    docker build -f chat/Dockerfile -t tcpassos/comfyui-cloud-chat:<version> chat
#
#  arthouse and mcp-danbooru are not in the image: the pod installs them from GitHub
#  on boot, at ARTHOUSE_REF and DANBOORU_REF, into the volume (install-apps.sh). A
#  change to either needs a push and a pod restart, not a new image.
#
#  Public ports: 8080 (Open WebUI, with its own login, and /images/ from arthouse; a
#  page that says what is loading until the LLM answers) and
#  8188 (ComfyUI, as in the base image). llama-server (8000), arthouse (8765),
#  mcp-danbooru (8766) and the Civitai search server (8767) stay inside; arthouse's
#  /mcp joins 8080 when the template gives ARTHOUSE_HTTP_TOKEN. LLM_URL=none and
#  CHAT=off leave parts out (see start.sh).
# =============================================================================

ARG BASE_IMAGE=tcpassos/comfyui-cloud:latest
ARG BUILD_IMAGE=pytorch/pytorch:2.12.0-cuda13.0-cudnn9-devel

# ----- llama-server, built against the same CUDA and OS as the base ----------
FROM ${BUILD_IMAGE} AS llama
# v1.2.0 is the first release that runs Qwen4-35B-A3B (the default preset).
ARG LLAMA_CPP_REF=v1.2.0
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

# ----- node, to run the Civitai search server that comes with arthouse ------------
FROM node:22-slim AS node

# ----- the stack --------------------------------------------------------------
FROM ${BASE_IMAGE}

ARG OPEN_WEBUI_VERSION=0.14.0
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

# Show the MCP servers' progress (arthouse's "Step 12 of 20") as the status line
# under the reply. Fails the build if this Open WebUI version no longer matches.
# The patched files are compiled, not imported: importing Open WebUI's modules needs
# WEBUI_SECRET_KEY and a data folder, which the build has neither of.
COPY patches/open-webui-progress.py /tmp/open-webui-progress.py
RUN /opt/open-webui/bin/python /tmp/open-webui-progress.py \
        /opt/open-webui/lib/python3.12/site-packages/open_webui \
    && /opt/open-webui/bin/python -m py_compile \
        /opt/open-webui/lib/python3.12/site-packages/open_webui/utils/middleware.py \
        /opt/open-webui/lib/python3.12/site-packages/open_webui/utils/mcp/client.py \
    && rm /tmp/open-webui-progress.py

COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN node --version

# MCP App pages (the mask painter, the timeline) call their own page-only tools
# (`visibility: ["app"]`) on every click; Open WebUI asks "Tool call" for each one.
# Skip that dialog for those tools only: tools the model can call still ask, and
# downloads still ask. A message a page sends to the chat skips its own dialog only
# for arthouse's pages (OPEN_WEBUI_TRUSTED_APP_MESSAGES); other servers' pages ask. Fails the build if this Open WebUI
# version no longer matches. The checks after it confirm both edits are in and that
# the patched frontend chunk still parses (as a module: plain --check skips ESM).
COPY patches/open-webui-app-tools.py /tmp/open-webui-app-tools.py
RUN /opt/open-webui/bin/python /tmp/open-webui-app-tools.py \
        /opt/open-webui/lib/python3.12/site-packages/open_webui \
    && /opt/open-webui/bin/python -m py_compile \
        /opt/open-webui/lib/python3.12/site-packages/open_webui/routers/tools.py \
    && grep -q "'app_tools': sorted(" \
        /opt/open-webui/lib/python3.12/site-packages/open_webui/routers/tools.py \
    && grep -q "'trusted_messages': server_id in" \
        /opt/open-webui/lib/python3.12/site-packages/open_webui/routers/tools.py \
    && chunk=$(grep -l '.app_tools||\[\]).includes(' \
        /opt/open-webui/lib/python3.12/site-packages/open_webui/frontend/_app/immutable/chunks/*.js) \
    && [ -n "$chunk" ] \
    && grep -q '.trusted_messages&&!await' "$chunk" \
    && node --check --input-type=module < "$chunk" \
    && rm /tmp/open-webui-app-tools.py

COPY fetch-model.py /usr/local/bin/arthouse-fetch-model
COPY provision-webui.py /usr/local/bin/arthouse-provision-webui
COPY start.sh /usr/local/bin/arthouse-stack-start
COPY install-apps.sh /usr/local/bin/arthouse-install-apps
COPY nginx-stack.conf nginx-waiting.conf nginx-arthouse.conf arthouse-routes.conf arthouse-mcp.conf /opt/arthouse-stack/
COPY waiting.html /opt/arthouse-stack/waiting/index.html
# The public port's server blocks (start.sh puts one in place on every boot), each with
# arthouse's routes as they are with and without /mcp: checked here so a broken file
# fails the build, not the pod's nginx.
RUN for routes in plain mcp; do \
        cp /opt/arthouse-stack/arthouse-routes.conf /etc/nginx/arthouse-routes.conf; \
        [ "$routes" = mcp ] && cat /opt/arthouse-stack/arthouse-mcp.conf >> /etc/nginx/arthouse-routes.conf; \
        for site in stack waiting arthouse; do \
            cp "/opt/arthouse-stack/nginx-$site.conf" /etc/nginx/conf.d/arthouse-stack.conf \
            && nginx -t || exit 1; \
        done; \
    done \
    && cp /opt/arthouse-stack/arthouse-routes.conf /etc/nginx/arthouse-routes.conf
RUN chmod +x /usr/local/bin/arthouse-fetch-model /usr/local/bin/arthouse-provision-webui \
              /usr/local/bin/arthouse-stack-start /usr/local/bin/arthouse-install-apps

# SageAttention speeds up the video models. The base entrypoint installs it on boot
# (INSTALL_SAGE) and then starts ComfyUI. ComfyUI exits at start when told to use it
# and the package is not there, so the flag is added at that point, only when the
# import ComfyUI itself makes works. The build fails if the base entrypoint no longer
# has the line this goes in front of.
COPY sage-flag.sh /opt/arthouse-stack/sage-flag.sh
RUN grep -Eq '^ *(env .* )?python3 main\.py \\$' /usr/local/bin/comfy-entrypoint \
    && sed -Ei '/^ *(env .* )?python3 main\.py \\$/i source /opt/arthouse-stack/sage-flag.sh' \
        /usr/local/bin/comfy-entrypoint \
    && bash -n /usr/local/bin/comfy-entrypoint

# The image names no LLM and no image model. LLM_URL (and MMPROJ_URL, LLM_SHA256,
# LLM_CTX, LLM_PARALLEL, LLM_EXTRA_ARGS) come from the template or from a file in presets/; what
# ComfyUI installs comes from the config, as in the base image.
ENV STACK_PORT=8080 \
    INSTALL_SAGE=true \
    ARTHOUSE_REPO=https://github.com/tcpassos/arthouse \
    ARTHOUSE_REF=v0.18.1 \
    DANBOORU_REPO=https://github.com/tcpassos/mcp-danbooru-characters \
    DANBOORU_REF=master \
    FASTEMBED_CACHE_PATH=/workspace/fastembed-cache

EXPOSE 8080 8188

HEALTHCHECK --interval=30s --timeout=5s --start-period=1200s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8080/health >/dev/null || exit 1

ENTRYPOINT ["/usr/local/bin/arthouse-stack-start"]
