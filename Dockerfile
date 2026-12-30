# =============================================================================
#  Docker image pre-configured for ComfyUI on RunPod / Vast.ai
#  - PyTorch 2.12 + CUDA 13.0 (Blackwell / NVFP4 compatible)
#  - ComfyUI cloned into /opt/ComfyUI (volume only stores models/nodes/user)
#  - Sage Attention provided via prebuilt wheels at boot (see entrypoint.sh)
# =============================================================================

# Official PyTorch image — runtime variant (no nvcc, ~3 GB) instead of -devel
# (~7.6 GB). Saves ~4.5 GB. Sage 2.x is no longer compiled in the pod by
# default; the entrypoint pulls a prebuilt wheel from $SAGE_PREBUILT_REPO. If
# you really need to build Sage from source at boot, switch this back to the
# -devel tag and the entrypoint will detect nvcc and rebuild.
# Tags at https://hub.docker.com/r/pytorch/pytorch/tags
ARG BASE_IMAGE=pytorch/pytorch:2.12.0-cuda13.0-cudnn9-runtime
FROM ${BASE_IMAGE}

# ----- Build args (editable at build time without rewriting Dockerfile) ------
# renovate: datasource=github-tags depName=Comfy-Org/ComfyUI
ARG COMFYUI_VERSION=v0.50.0
ARG INSTALL_SAGE=true
ENV COMFYUI_VERSION=${COMFYUI_VERSION} \
    COMFYUI_HOME=/opt/ComfyUI \
    WORKSPACE=/workspace \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_BREAK_SYSTEM_PACKAGES=1 \
    UV_SYSTEM_PYTHON=1 \
    UV_BREAK_SYSTEM_PACKAGES=1 \
    DEBIAN_FRONTEND=noninteractive

# ----- System ----------------------------------------------------------------
# openssh-server is included for Vast.ai compatibility (RunPod injects SSH via
# its own template wrapper; Vast.ai expects the image itself to run sshd).
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg git curl ca-certificates jq nginx aria2 openssh-server \
    && mkdir -p /var/run/sshd \
    && rm -rf /var/lib/apt/lists/*

# ----- uv (Astral) — drop-in pip replacement, ~10-30x faster -----------------
# Used at boot to install custom-node requirements (single consolidated pass)
# and to install Sage wheels.
RUN curl -LsSf https://astral.sh/uv/install.sh | sh \
    && mv /root/.local/bin/uv  /usr/local/bin/uv \
    && (mv /root/.local/bin/uvx /usr/local/bin/uvx 2>/dev/null || true)

# ----- ComfyUI in /opt -------------------------------------------------------
# Shallow clone — drops history (~50 MB smaller, faster build).
RUN git clone --depth 1 --branch "${COMFYUI_VERSION}" \
        https://github.com/comfyanonymous/ComfyUI.git "${COMFYUI_HOME}"

# Verify the base image actually provides the expected torch/CUDA stack.
# Accepts CUDA 12.x or 13.x so a CUDA 12 variant can still be built from
# this Dockerfile via --build-arg BASE_IMAGE (the old `:cu128` tag is retired).
ENV INSTALL_SAGE=${INSTALL_SAGE}
RUN python3 -c "import torch, torchvision, torchaudio; print('torch', torch.__version__, 'cuda', torch.version.cuda); assert torch.version.cuda.split('.')[0] in ('12','13'), torch.version.cuda"

# ----- ComfyUI requirements + entrypoint helpers -----------------------------
# huggingface_hub 1.x bundles hf-xet as its high-performance transfer backend
# (replaces the old hf_transfer package). The entrypoint uses
# HF_XET_HIGH_PERFORMANCE=1 — no extra install needed beyond huggingface_hub.
RUN uv pip install --system -r "${COMFYUI_HOME}/requirements.txt" \
    && uv pip install --system gitpython toml huggingface_hub \
    # kornia 0.8+ removed `pad` from geometry.transform.pyramid, which breaks
    # ComfyUI-LTXVideo's pyramid_blending module. Pin to a working version.
    && uv pip install --system "kornia==0.7.3"

# ----- Entrypoint + provisioning scripts + nginx -----------------------------
# provision.sh and merge-preinstalled.sh are reusable helpers:
#   - entrypoint calls them at runtime
#   - ComfyForge-generated Dockerfile.bake calls comfy-provision at build time
#     with PROVISION_TARGET=/opt/preinstalled to pre-populate the image.
COPY entrypoint.sh /usr/local/bin/comfy-entrypoint
COPY provision.sh /usr/local/bin/comfy-provision
COPY log.sh /usr/local/lib/comfy-log.sh
COPY storage.sh /usr/local/lib/comfy-storage.sh
COPY config.sh /usr/local/lib/comfy-config.sh
COPY auth.sh /usr/local/lib/comfy-auth.sh
COPY address.sh /usr/local/lib/comfy-address.sh
COPY merge-preinstalled.sh /usr/local/bin/comfy-merge-preinstalled
COPY restart.sh /usr/local/bin/comfy-restart
COPY model-cache.py /usr/local/bin/comfy-model-cache
# nginx.conf is a template: comfy-entrypoint writes conf.d/comfyui.conf from it on
# every boot, with the port, the token and the auth mode (see COMFYUI_AUTH_MODE).
COPY nginx.conf /etc/nginx/comfyui.conf.template
COPY comfy-auth/ /etc/nginx/comfy-auth/
# Strip CR first: a build from a CRLF checkout (Windows, core.autocrlf=true)
# would otherwise ship "#!/bin/bash\r" and the container dies at start with
# "exec /usr/local/bin/comfy-entrypoint failed: No such file or directory".
RUN sed -i 's/\r$//' /usr/local/bin/comfy-entrypoint \
                     /usr/local/bin/comfy-provision \
                     /usr/local/bin/comfy-merge-preinstalled \
                     /usr/local/bin/comfy-restart \
                     /usr/local/bin/comfy-model-cache \
                     /usr/local/lib/comfy-log.sh \
                     /usr/local/lib/comfy-storage.sh \
                     /usr/local/lib/comfy-config.sh \
                     /usr/local/lib/comfy-auth.sh \
                     /usr/local/lib/comfy-address.sh \
                     /etc/nginx/comfyui.conf.template \
    && chmod +x /usr/local/bin/comfy-entrypoint \
              /usr/local/bin/comfy-provision \
              /usr/local/bin/comfy-merge-preinstalled \
              /usr/local/bin/comfy-restart \
              /usr/local/bin/comfy-model-cache \
    && rm -f /etc/nginx/sites-enabled/default \
    && rm -f /etc/nginx/conf.d/default.conf \
    # RunPod base image's nginx.conf does NOT include conf.d/*.conf — inject it
    && if ! grep -q "include /etc/nginx/conf.d/\*\.conf" /etc/nginx/nginx.conf; then \
         sed -i '/^http\s*{/a\    include /etc/nginx/conf.d/*.conf;' /etc/nginx/nginx.conf; \
       fi \
    # Check the template as the entrypoint fills it, in both modes (a throwaway token),
    # then drop the result: the real file is written at boot.
    && for mode in deny allow; do \
         sed -e "s/__TOKEN__/build-check-token-0123456789/g" -e "s/__PASSWORD__/build-check-password-0123456789/g" -e "s/__DEFAULT__/$mode/" \
             /etc/nginx/comfyui.conf.template > /etc/nginx/conf.d/comfyui.conf \
         && nginx -t || exit 1; \
       done \
    && rm -f /etc/nginx/conf.d/comfyui.conf

EXPOSE 8188

# nginx's /healthz (no token needed) and ComfyUI itself, behind it.
HEALTHCHECK --interval=30s --timeout=5s --start-period=600s --retries=3 \
    CMD curl -fsS http://127.0.0.1:${COMFYUI_PORT:-8188}/healthz >/dev/null \
        && curl -fsS http://127.0.0.1:8189/ >/dev/null || exit 1

WORKDIR ${COMFYUI_HOME}
ENTRYPOINT ["/usr/local/bin/comfy-entrypoint"]
