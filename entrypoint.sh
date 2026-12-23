#!/bin/bash
# =============================================================================
#  Entrypoint for the comfyui-cloud image
#  - Settles where models and data live (comfy-storage: MODELS_DIR, WORKSPACE)
#  - Ensures the expected structure under $WORKSPACE (default /workspace)
#  - Reads $WORKSPACE/config.json (required; supply via CONFIG_URL or bake it in)
#  - Syncs custom_nodes and models
#  - Starts ComfyUI with --base-directory $WORKSPACE
# =============================================================================
set -uo pipefail

# ----- Where the models and the data live -------------------------------------
# Sets WORKSPACE (the data) and MODELS_DIR (the models; $WORKSPACE/models links to it
# when it is elsewhere, such as a Runpod global volume). Before anything is written.
# The chat image's start.sh already ran it: then it changes nothing.
# shellcheck source=storage.sh
source /usr/local/lib/comfy-storage.sh

# ----- Mirror all output to a log file inside the data folder -----------------
# Lets users follow the boot over SSH (tail -f) or read it later.
# Survives reboots in the persistent volume.
# fd 3 is the container's own output (Runpod's Logs), without the file: ComfyUI's
# link, which carries its token, is printed there only, never on the volume.
exec 3>&1
exec > >(tee -a "$WORKSPACE/comfyforge-boot.log") 2>&1
COMFYUI_HOME="${COMFYUI_HOME:-/opt/ComfyUI}"
CONFIG="${WORKSPACE}/config.json"
PORT="${COMFYUI_PORT:-8188}"
INTERNAL_PORT=8189  # ComfyUI listens here; nginx listens on $PORT and proxies

C_CYAN="\e[36m"; C_GREEN="\e[32m"; C_RED="\e[31m"; C_YELLOW="\e[33m"; C_RESET="\e[0m"
log()  { echo -e "${C_CYAN}[*]${C_RESET} $*"; }
ok()   { echo -e "${C_GREEN}[+]${C_RESET} $*"; }
warn() { echo -e "${C_YELLOW}[!]${C_RESET} $*"; }
err()  { echo -e "${C_RED}[-]${C_RESET} $*" >&2; }

# ----- Access to ComfyUI's public port ----------------------------------------
# ComfyUI runs code for whoever reaches it (custom nodes, ComfyUI-Manager), so the
# public port asks for a token by default; see /etc/nginx/comfyui.conf.template.
#   COMFYUI_AUTH_MODE=token (default): the token is COMFYUI_TOKEN (a Runpod secret, for
#     one you know ahead), else Vast.ai's OPEN_BUTTON_TOKEN (so its Open button works),
#     else one generated on the first boot and kept on the volume.
#   The sign-in page (401.html, from comfy-auth/login.html) takes that token, or in the
#   chat image, when the template sets neither COMFYUI_TOKEN nor OPEN_BUTTON_TOKEN, the
#   chat's password (COMFYUI_CHAT_TOKEN, encoded by chat/start.sh; not for templates).
#   The cookie it sets is always the token, never the password.
#   COMFYUI_AUTH_MODE=off: no token. Whoever has the address can use ComfyUI.
# Settled here, before anything is downloaded, so a bad value fails fast.
COMFY_AUTH_MODE="${COMFYUI_AUTH_MODE:-token}"
# From chat/start.sh only (the chat's password, encoded): kept in a shell variable, out
# of the environment of everything this script starts.
COMFY_CHAT_TOKEN="${COMFYUI_CHAT_TOKEN:-}"; unset COMFYUI_CHAT_TOKEN
# Also from chat/start.sh: why the chat's password is not used here, when it is not
# (unresolved, unreadable, missing, chat-off), for the sign-in page to say.
COMFY_CHAT_NOTE="${COMFYUI_CHAT_PASSWORD_NOTE:-}"; unset COMFYUI_CHAT_PASSWORD_NOTE
COMFY_TOKEN_FILE="${WORKSPACE}/.comfyui-token"
case "$COMFY_AUTH_MODE" in
    token)
        COMFY_TOKEN=""; COMFY_TOKEN_FROM=""
        valid_token() { [[ "$1" =~ ^[A-Za-z0-9_-]{20,}$ ]]; }
        if [[ -n "${COMFYUI_TOKEN:-}" ]]; then
            # It is written into nginx's config: only URL-safe characters, and long enough.
            if [[ "$COMFYUI_TOKEN" == *"{{"* ]]; then
                err "COMFYUI_TOKEN is '${COMFYUI_TOKEN}': Runpod did not find that secret."
                err "Create the secret under Runpod > Secrets with that name, or fix the name."
                exit 1
            elif ! valid_token "$COMFYUI_TOKEN"; then
                err "COMFYUI_TOKEN must be at least 20 characters of A-Z a-z 0-9 _ - only,"
                err "e.g. python3 -c 'import secrets; print(secrets.token_urlsafe(32))'."
                exit 1
            fi
            COMFY_TOKEN="$COMFYUI_TOKEN"; COMFY_TOKEN_FROM="COMFYUI_TOKEN"
        elif [[ -n "${OPEN_BUTTON_TOKEN:-}" ]]; then
            if valid_token "$OPEN_BUTTON_TOKEN"; then
                COMFY_TOKEN="$OPEN_BUTTON_TOKEN"; COMFY_TOKEN_FROM="OPEN_BUTTON_TOKEN"
            else
                warn "OPEN_BUTTON_TOKEN is too short or has other characters than"
                warn "A-Z a-z 0-9 _ - (20 or more): not used for ComfyUI, which gets"
                warn "a token of its own. Vast's Open button will show the sign-in page."
            fi
        fi
        if [[ -z "$COMFY_TOKEN" ]]; then
            if [[ ! -s "$COMFY_TOKEN_FILE" ]]; then
                ( umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(32))" \
                    > "$COMFY_TOKEN_FILE" ) || { err "Could not write $COMFY_TOKEN_FILE"; exit 1; }
            fi
            COMFY_TOKEN=$(tr -d '[:space:]' < "$COMFY_TOKEN_FILE")
            COMFY_TOKEN_FROM="$COMFY_TOKEN_FILE"
            if ! valid_token "$COMFY_TOKEN"; then
                err "$COMFY_TOKEN_FILE does not hold a valid token. Delete it to get a new one."
                exit 1
            fi
        fi
        # What the sign-in page takes. chat/start.sh passes the chat's password as
        # base64url, of any length; anything else is not used (it goes into nginx's config).
        COMFY_PASSWORD="$COMFY_TOKEN"; COMFY_PASSWORD_FROM="$COMFY_TOKEN_FROM"
        if [[ "$COMFY_TOKEN_FROM" == "$COMFY_TOKEN_FILE" \
                && "$COMFY_CHAT_TOKEN" =~ ^[A-Za-z0-9_-]+$ ]]; then
            COMFY_PASSWORD="$COMFY_CHAT_TOKEN"; COMFY_PASSWORD_FROM="WEBUI_ADMIN_PASSWORD"
        fi
        unset -f valid_token
        COMFY_AUTH_DEFAULT=deny
        ok "ComfyUI's port asks for a token (from ${COMFY_TOKEN_FROM})"
        ;;
    off)
        # Nothing matches this one: it is never shown or kept.
        COMFY_TOKEN_FROM=""; COMFY_PASSWORD_FROM=""
        COMFY_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
        COMFY_PASSWORD=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
        COMFY_AUTH_DEFAULT=allow
        warn "========================================================="
        warn " COMFYUI_AUTH_MODE=off: ComfyUI has NO token. Whoever has"
        warn " this pod's address can use it and run code on the pod."
        warn "========================================================="
        ;;
    *)
        err "COMFYUI_AUTH_MODE must be 'token' (default) or 'off', not '${COMFY_AUTH_MODE}'"
        exit 1
        ;;
esac

# ----- Fix DNS if needed (RunPod sometimes ships with broken DNS) ------------
if ! getent hosts huggingface.co >/dev/null 2>&1; then
    warn "DNS cannot resolve huggingface.co — applying 8.8.8.8/1.1.1.1"
    echo -e "nameserver 8.8.8.8\nnameserver 1.1.1.1" > /etc/resolv.conf
fi

# ----- SSH (Vast.ai compatibility) -------------------------------------------
# RunPod injects authorized_keys via its own template wrapper. Vast.ai expects
# the image to handle SSH itself: read PUBLIC_KEY / SSH_PUBLIC_KEY env, write
# authorized_keys, start sshd. Harmless on RunPod (the var is just empty).
SSH_KEY="${SSH_PUBLIC_KEY:-${PUBLIC_KEY:-}}"
if [[ -n "$SSH_KEY" ]]; then
    mkdir -p /root/.ssh && chmod 700 /root/.ssh
    # Append only if not already present (avoid duplicates across reboots)
    grep -qxF "$SSH_KEY" /root/.ssh/authorized_keys 2>/dev/null \
        || echo "$SSH_KEY" >> /root/.ssh/authorized_keys
    chmod 600 /root/.ssh/authorized_keys
    if command -v sshd >/dev/null 2>&1; then
        # /usr/sbin/sshd needs the host keys generated on first boot
        ssh-keygen -A >/dev/null 2>&1 || true
        /usr/sbin/sshd && ok "sshd running on :22"
    fi
fi

# ----- Vast.ai portal hint ---------------------------------------------------
# Vast.ai's "Instance Portal" UI reads PORTAL_CONFIG from the container env to
# render shortcut buttons. It must be set on the *template* (Vast passes it via
# docker run -e), not here — env vars set inside the container are not visible
# to Vast's portal. Print the recommended value so the user can copy/paste.
if [[ -z "${PORTAL_CONFIG:-}" ]]; then
    log "Vast.ai users: set this env var on your template for the portal UI:"
    log '  PORTAL_CONFIG="localhost:8188:18188:/:ComfyUI"'
fi

# ----- Pre-flight: check disk space ------------------------------------------
# Container disk: where pip installs custom-node deps (/usr/local/lib/...).
# Volume: where models and nodes live.
# Running out of space here = confusing failures later (sqlite, manager config,
# downloads).
check_disk() {
    local path="$1" label="$2" min_gb="$3"
    local avail_kb avail_gb
    avail_kb=$(df -P "$path" 2>/dev/null | awk 'NR==2 {print $4}')
    if [[ -z "$avail_kb" ]]; then
        warn "Could not check disk usage at $path"
        return
    fi
    avail_gb=$(( avail_kb / 1024 / 1024 ))
    if (( avail_gb < min_gb )); then
        err "========================================================="
        err " INSUFFICIENT DISK: ${label}"
        err " Available: ${avail_gb} GB  |  Minimum recommended: ${min_gb} GB"
        err " Path: $path"
        err ""
        if [[ "$label" == "Container Disk" ]]; then
            err " On RunPod, edit the template and increase 'Container Disk Size'."
            err " Custom nodes (Manager, FishSpeech, etc.) install lots of"
            err " Python dependencies into the container — 30 GB+ recommended."
        else
            err " On RunPod, attach a larger Network Volume (>= ${min_gb} GB)"
            err " at /workspace before starting the pod."
        fi
        err "========================================================="
        exit 1
    fi
    ok "${label}: ${avail_gb} GB free at $path"
}
check_disk "/"           "Container Disk" 15
check_disk "$WORKSPACE"  "Volume"         5
if [[ -n "$COMFY_MODELS_OBJECT_STORE" ]]; then
    # An object store grows as needed: nothing to check there. Each model file is
    # downloaded whole on the container's disk first, so that disk needs room for the
    # largest one.
    ok "Models: $MODELS_DIR (object store; downloads go through $COMFY_SCRATCH_DIR)"
    scratch_kb=$(df -P "$COMFY_SCRATCH_DIR" 2>/dev/null | awk 'NR==2 {print $4}')
    if [[ -n "$scratch_kb" ]] && (( scratch_kb / 1024 / 1024 < 30 )); then
        warn "Only $(( scratch_kb / 1024 / 1024 )) GB free on the container's disk: a model"
        warn "file larger than that cannot be downloaded, and few are copied here. See"
        warn "\"Storage\" in the README for the size to give it."
    fi
elif [[ "$MODELS_DIR" != "$WORKSPACE/models" ]]; then
    check_disk "$MODELS_DIR" "Models" 5
fi
if [[ "$COMFY_STORAGE_NOTE" == ephemeral-data ]]; then
    warn "Chats, outputs and settings are on the container's disk and are lost when the"
    warn "pod stops: this pod has no volume for its data. Add a network volume at"
    warn "/workspace to keep them (a global volume then moves to /workspace-global)."
fi

# ----- Pre-flight: GPU / driver compatibility --------------------------------
# Catches the most expensive failure mode: pod with NVIDIA driver too old for
# the image's CUDA runtime. Without this, the user discovers the mismatch only
# after ~40 min of model downloads, when ComfyUI fails to import torch.cuda.
# torch._C._cuda_init() is the exact call ComfyUI makes at startup, so if it
# succeeds here, it will succeed there too.
preflight_gpu() {
    if ! command -v nvidia-smi >/dev/null 2>&1; then
        err "========================================================="
        err " nvidia-smi not found"
        err " This pod has no NVIDIA runtime. Pick a GPU pod and retry."
        err "========================================================="
        return 1
    fi
    local driver gpu
    driver=$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1)
    gpu=$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1)
    ok "GPU: ${gpu:-unknown} | driver: ${driver:-unknown}"

    if ! python3 -c "import torch; torch._C._cuda_init()" >/tmp/cuda-preflight.log 2>&1; then
        err "========================================================="
        err " CUDA INITIALIZATION FAILED"
        err " Image requires NVIDIA driver compatible with the CUDA"
        err " runtime baked into this PyTorch build."
        err " Detected driver: ${driver:-unknown}"
        err " Fix: on RunPod / Vast.ai, filter pods by a higher"
        err " 'CUDA Version' (e.g. >=13.0) and redeploy."
        err " ----- torch error -----"
        sed 's/^/   /' /tmp/cuda-preflight.log >&2
        err "========================================================="
        return 1
    fi
    ok "CUDA init OK"
}
if ! preflight_gpu; then
    err "Aborting before downloading models — refusing to burn pod time on a broken host."
    exit 1
fi

# ----- Volume structure ------------------------------------------------------
mkdir -p \
    "${WORKSPACE}/models" \
    "${WORKSPACE}/custom_nodes" \
    "${WORKSPACE}/user" \
    "${WORKSPACE}/user/default" \
    "${WORKSPACE}/input" \
    "${WORKSPACE}/output" \
    "${WORKSPACE}/temp"

# ----- Merge baked content (if present) --------------------------------------
# Images built via ComfyForge / Dockerfile.bake ship pre-populated content at
# /opt/preinstalled (custom_nodes, models, workflows). Copy what's missing into
# /workspace before provisioning. User content always wins (no-clobber).
# No-op for un-baked images (the script just exits 0 if /opt/preinstalled is absent).
if [[ -x /usr/local/bin/comfy-merge-preinstalled ]]; then
    /usr/local/bin/comfy-merge-preinstalled || warn "Preinstalled merge reported issues — continuing"
fi

# Provision config.json if it does not exist on the volume yet.
# This image requires a config — supply one in exactly one of these ways:
#   1. CONFIG_URL (env)              — explicit user override, always wins
#                                      (re-downloaded on every boot; volume
#                                       copy is overwritten only when contents
#                                       differ, so pure-local edits to
#                                       /workspace/config.json are lost if
#                                       CONFIG_URL stays set — unset it to pin)
#   2. /opt/baked-config.json        — bundled by Dockerfile.bake (baked image)
#   3. /workspace/config.json        — already present in the mounted volume
# No silent fallback: if none of the above are available, the pod aborts so
# the user gets an immediate, actionable error instead of a half-working UI.
if [[ -n "${CONFIG_URL:-}" ]]; then
    TMP_CONFIG="$(mktemp)"
    log "Fetching config from \$CONFIG_URL"
    if ! curl --fail --location --retry 3 --retry-delay 5 -o "$TMP_CONFIG" "$CONFIG_URL"; then
        err "Failed to download CONFIG_URL: $CONFIG_URL"
        rm -f "$TMP_CONFIG"
        if [[ ! -f "$CONFIG" ]]; then
            exit 1
        fi
        warn "Keeping existing $CONFIG from previous boot"
    else
        if [[ -f "$CONFIG" ]] && cmp -s "$TMP_CONFIG" "$CONFIG"; then
            log "Config unchanged since last boot"
            rm -f "$TMP_CONFIG"
        else
            mv "$TMP_CONFIG" "$CONFIG"
            log "Wrote $CONFIG from \$CONFIG_URL"
        fi
    fi
elif [[ ! -f "$CONFIG" ]]; then
    if [[ -f /opt/baked-config.json ]]; then
        log "Seeding $CONFIG from baked config at /opt/baked-config.json"
        cp /opt/baked-config.json "$CONFIG"
    else
        err "No config.json available. Set CONFIG_URL, mount a config.json into"
        err "${CONFIG}, or use an image built with ComfyForge / Dockerfile.bake."
        exit 1
    fi
fi

# ----- A copy of the models on the container's disk --------------------------
# Models on an object store (a Runpod global volume) load several times slower than
# from a local disk: ComfyUI reads each layer in small pieces when it is first used,
# and every piece goes over the network. comfy-model-cache keeps a copy on the
# container's disk, read in large pieces, and ComfyUI looks there first (its own
# extra_model_paths mechanism); a file not copied yet still loads from the store.
# COMFY_MODEL_CACHE: auto (default: on with an object store), on, off.
COMFY_MODEL_CACHE="${COMFY_MODEL_CACHE:-auto}"
if [[ "$COMFY_MODEL_CACHE" == on || ( "$COMFY_MODEL_CACHE" == auto && -n "$COMFY_MODELS_OBJECT_STORE" ) ]]; then
    export COMFY_MODEL_CACHE_DIR="${COMFY_MODEL_CACHE_DIR:-/var/tmp/comfy-model-cache}"
    mkdir -p "$COMFY_MODEL_CACHE_DIR"
    : > "$COMFY_MODEL_CACHE_DIR/.priority"    # provisioning lists the pod's models in it
    ok "Models: a copy goes to $COMFY_MODEL_CACHE_DIR, ComfyUI reads it first (COMFY_MODEL_CACHE=off to stop)"
else
    unset COMFY_MODEL_CACHE_DIR
fi

# ----- Provision custom_nodes, models, workflows from config.json -----------
# All provisioning logic lives in /usr/local/bin/comfy-provision (a reusable
# script also invoked at build time by ComfyForge-generated Dockerfile.bake to
# pre-populate /opt/preinstalled). Idempotent — skips items already on disk
# (including those just merged from /opt/preinstalled).
CONFIG="$CONFIG" PROVISION_TARGET="$WORKSPACE" \
HF_TOKEN="${HF_TOKEN:-}" CIVITAI_TOKEN="${CIVITAI_TOKEN:-}" \
UPDATE_NODES="${UPDATE_NODES:-false}" \
    /usr/local/bin/comfy-provision \
    || { err "Provisioning failed — aborting"; exit 1; }

# The copy starts now, in the background, with the pod's own models first; it never
# holds up the boot.
COMFY_CACHE_ARGS=()
if [[ -n "${COMFY_MODEL_CACHE_DIR:-}" ]]; then
    COMFY_CACHE_YAML=/run/comfy-model-cache.yaml
    if MODELS_DIR="$MODELS_DIR" /usr/local/bin/comfy-model-cache yaml "$COMFY_CACHE_YAML"; then
        COMFY_CACHE_ARGS=(--extra-model-paths-config "$COMFY_CACHE_YAML")
        MODELS_DIR="$MODELS_DIR" nice -n 10 /usr/local/bin/comfy-model-cache run &
    else
        warn "Could not set up the copy of the models: ComfyUI reads them from $MODELS_DIR"
    fi
fi

# ----- Sage Attention install (runtime, GPU-arch specific) -------------------
# Sage 2.x must match the target GPU's compute capability
# (Blackwell sm_120, Hopper sm_90, Ada sm_89, Ampere sm_86/80) AND the exact
# torch / CUDA / Python of this image. The base image is the `-runtime`
# PyTorch tag (no nvcc), so building from source isn't available by default.
#
# Install order (first that works wins):
#   1. Prebuilt wheel from $SAGE_PREBUILT_REPO (default
#      tcpassos/sage-wheels-linux): the newest release (by publish date) whose
#      tag contains torch-<ver>-cu<ver>-py<ver> and ships a wheel for this SM,
#      or exactly $SAGE_PREBUILT_TAG when set. Cached per release tag under
#      $WORKSPACE/cache/sage_wheels/<tag>/, so a new release or a torch bump
#      never reuses a wheel built for something else.
#   2. The newest cached prebuilt wheel for this torch/cuda/py combo and SM
#      (or for $SAGE_PREBUILT_TAG), e.g. when GitHub can't be reached.
#   3. Compile from source — ONLY if nvcc is present (image rebuilt from a
#      -devel base). Pinned to $SAGE_SOURCE_REF; cached per commit and combo.
#   4. Fall back to PyPI sageattention (Sage 1.x, Triton only).
# GPUs Sage 2.x has no kernels for (Turing sm_75, sm_100, ...) go straight to 4.
# The wheel in use is recorded in $SAGE_MARKER, so a restart of the same
# container skips the reinstall unless the chosen wheel changed.
SAGE_SOURCE_REF="${SAGE_SOURCE_REF:-eed55afe8c3213a2e32a7d6aec150fd79d6e49f5}"
SAGE_MARKER="/usr/local/share/sage-wheel-installed"
if [[ "${INSTALL_SAGE:-true}" == "true" ]]; then
    ARCH=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -1 | tr -d ' ')
    TORCH_VER=$(python3 -c 'import torch; print(torch.__version__.split("+")[0])' 2>/dev/null || true)
    CUDA_RAW=$(python3 -c 'import torch; print((torch.version.cuda or "").replace(".",""))' 2>/dev/null || true)
    PY_DIGITS=$(python3 -c 'import sys; print(f"{sys.version_info.major}{sys.version_info.minor}")' 2>/dev/null || true)
    SM="${ARCH//./}"
    if [[ -z "$ARCH" ]]; then
        warn "nvidia-smi did not return a compute capability — skipping Sage install"
    elif [[ -z "$TORCH_VER" || -z "$CUDA_RAW" || -z "$PY_DIGITS" ]]; then
        warn "Could not detect torch/cuda/py — skipping Sage install"
    elif [[ ! "$SM" =~ ^(80|86|89|90|120|121)$ ]]; then
        warn "SageAttention 2.x has no kernels for sm_${SM} — installing PyPI sageattention (Sage 1.x, Triton only)"
        if python3 -c "import sageattention" 2>/dev/null; then
            ok "sageattention already installed"
        else
            pip install sageattention || warn "PyPI sageattention install failed"
        fi
    else
        TAG_SUFFIX="torch-${TORCH_VER}-cu${CUDA_RAW}-py${PY_DIGITS}"
        CACHE_ROOT="${WORKSPACE}/cache/sage_wheels"
        WHEEL_GLOB="sageattention-*-${SM}-cp${PY_DIGITS}-cp${PY_DIGITS}-*.whl"
        SAGE_PREBUILT_REPO="${SAGE_PREBUILT_REPO:-tcpassos/sage-wheels-linux}"
        SAGE_PREBUILT_TAG="${SAGE_PREBUILT_TAG:-}"
        mkdir -p "$CACHE_ROOT"
        INSTALLED=false

        # Installs the Sage wheel $1 (origin $2), unless this container
        # already has exactly that wheel installed and importable.
        sage_install() {
            if [[ "$(cat "$SAGE_MARKER" 2>/dev/null)" == "$1" ]] \
                && python3 -c "import sageattention._fused; from sageattention.core import per_warp_int8_cuda" 2>/dev/null; then
                ok "Sage 2.x already installed: $(basename "$1")"
                INSTALLED=true
                return 0
            fi
            if pip install --no-deps --force-reinstall "$1"; then
                ok "Sage installed from $2: $(basename "$1")"
                echo "$1" > "$SAGE_MARKER" 2>/dev/null || true
                INSTALLED=true
                return 0
            fi
            warn "Sage wheel install failed: $(basename "$1")"
            return 1
        }

        # ---------- 1. Prebuilt release -------------------------------------
        if [[ "${SAGE_PREBUILT:-true}" == "true" ]]; then
            if [[ -n "$SAGE_PREBUILT_TAG" ]]; then
                log "Looking for prebuilt Sage wheel: ${SAGE_PREBUILT_REPO}@${SAGE_PREBUILT_TAG}, sm_${SM}"
                [[ "$SAGE_PREBUILT_TAG" == *"$TAG_SUFFIX"* ]] || \
                    warn "SAGE_PREBUILT_TAG does not mention ${TAG_SUFFIX} — the wheel may not match this torch/CUDA"
            else
                log "Looking for prebuilt Sage wheel: ${SAGE_PREBUILT_REPO} matching ${TAG_SUFFIX}, sm_${SM}"
            fi
            # Plain GitHub REST works unauthenticated for public repos.
            # GH_TOKEN raises the rate limit (60 → 5000/h) when set.
            api_headers=(-H "Accept: application/vnd.github+json")
            [[ -n "${GH_TOKEN:-}" ]] && api_headers+=(-H "Authorization: Bearer $GH_TOKEN")
            releases_json=$(curl -fsSL --connect-timeout 10 --max-time 30 "${api_headers[@]}" \
                "https://api.github.com/repos/${SAGE_PREBUILT_REPO}/releases?per_page=100" 2>/dev/null || true)
            if echo "$releases_json" | jq -e 'type == "array"' >/dev/null 2>&1; then
                # One line "<tag>\t<asset name>\t<url>": newest published
                # release first; drafts and pre-releases are skipped unless
                # pinned by tag.
                match=$(echo "$releases_json" | jq -r \
                    --arg suf "$TAG_SUFFIX" --arg pin "$SAGE_PREBUILT_TAG" \
                    --arg sm "$SM" --arg py "$PY_DIGITS" '
                    map(select(if $pin != "" then .tag_name == $pin
                               else ((.tag_name | contains($suf)) and (.draft | not) and (.prerelease | not)) end))
                    | sort_by(.published_at // "") | reverse
                    | [ .[] | .tag_name as $t | .assets[]?
                        | select(.name | test("^sageattention-[^-]+-\($sm)-cp\($py)-cp\($py)-.*\\.whl$"))
                        | [$t, .name, .browser_download_url] | @tsv ]
                    | first // empty' 2>/dev/null || true)
                if [[ -n "$match" ]]; then
                    IFS=$'\t' read -r rel_tag asset_name asset_url <<< "$match"
                    if [[ "$rel_tag" == */* || "$rel_tag" == *..* || "$asset_name" == */* ]]; then
                        warn "Refusing odd release/asset name: ${rel_tag}/${asset_name}"
                    else
                        DL_DIR="${CACHE_ROOT}/${rel_tag}"
                        DL_PATH="${DL_DIR}/${asset_name}"
                        mkdir -p "$DL_DIR"
                        if [[ -f "$DL_PATH" ]]; then
                            log "Using cached ${rel_tag}/${asset_name}"
                            sage_install "$DL_PATH" "cache (${rel_tag})" || rm -f "$DL_PATH"
                        else
                            log "Found prebuilt ${rel_tag}/${asset_name} → downloading"
                            if curl -fsSL --retry 3 --retry-delay 5 --connect-timeout 10 --max-time 600 \
                                    -o "${DL_PATH}.part" "$asset_url"; then
                                mv "${DL_PATH}.part" "$DL_PATH"
                                sage_install "$DL_PATH" "release ${rel_tag}" || rm -f "$DL_PATH"
                            else
                                rm -f "${DL_PATH}.part"
                                warn "Prebuilt wheel download failed"
                            fi
                        fi
                    fi
                else
                    log "No prebuilt wheel for ${SAGE_PREBUILT_TAG:-$TAG_SUFFIX} / sm_${SM}"
                fi
            else
                warn "Could not query ${SAGE_PREBUILT_REPO} releases"
            fi

            # ---------- 2. Cached prebuilt wheel ----------------------------
            if [[ "$INSTALLED" != "true" ]]; then
                shopt -s nullglob
                if [[ -n "$SAGE_PREBUILT_TAG" ]]; then
                    CANDIDATES=("${CACHE_ROOT}/${SAGE_PREBUILT_TAG}"/$WHEEL_GLOB)
                else
                    CANDIDATES=("${CACHE_ROOT}"/sage-*"${TAG_SUFFIX}"*/$WHEEL_GLOB)
                fi
                shopt -u nullglob
                CACHED=""
                (( ${#CANDIDATES[@]} )) && CACHED=$(ls -t "${CANDIDATES[@]}" 2>/dev/null | head -1 || true)
                if [[ -n "$CACHED" ]]; then
                    log "Using cached Sage wheel: ${CACHED#"$CACHE_ROOT"/}"
                    sage_install "$CACHED" "cache" || true
                fi
            fi
        fi

        # ---------- 3. Build from source (needs nvcc) -----------------------
        if [[ "$INSTALLED" != "true" ]]; then
            if ! command -v nvcc >/dev/null 2>&1; then
                warn "nvcc not found in this image (runtime base) — cannot build Sage from source"
                warn "No usable prebuilt wheel for ${TAG_SUFFIX} sm_${SM}."
                warn "Options: (a) add a release at ${SAGE_PREBUILT_REPO} that ships this combo,"
                warn "         (b) rebuild this image FROM a -devel base (pytorch/pytorch:*-devel)."
                warn "Falling back to PyPI sageattention (Sage 1.x, Triton only)"
                pip install sageattention || warn "PyPI fallback also failed"
            else
                LOCAL_DIR="${CACHE_ROOT}/local-${SAGE_SOURCE_REF:0:12}-${TAG_SUFFIX}"
                CACHED=$(ls -t "$LOCAL_DIR"/$WHEEL_GLOB 2>/dev/null | head -1 || true)
                if [[ -n "$CACHED" ]] && sage_install "$CACHED" "local build cache"; then
                    :
                else
                    log "Building Sage 2.x @ ${SAGE_SOURCE_REF:0:12} for sm_${SM} (compute cap $ARCH) — ~5 min, ~6 GB RAM"
                    pip uninstall -y sageattention 2>/dev/null || true
                    rm -f "$SAGE_MARKER"
                    BUILD_TMP=$(mktemp -d)
                    BUILT=""
                    if git clone -q https://github.com/thu-ml/SageAttention.git "$BUILD_TMP/src" \
                        && git -C "$BUILD_TMP/src" -c advice.detachedHead=false checkout -q "$SAGE_SOURCE_REF"; then
                        # PyTorch 2.13+ headers need C++20; Sage 2.x hardcodes c++17.
                        if python3 -c "import sys, torch; v = tuple(int(x) for x in torch.__version__.split('+')[0].split('.')[:2]); sys.exit(0 if v >= (2, 13) else 1)"; then
                            sed -i 's/-std=c++17/-std=c++20/g' "$BUILD_TMP/src/setup.py"
                        fi
                        if TORCH_CUDA_ARCH_LIST="$ARCH" \
                           MAX_JOBS="${SAGE_BUILD_JOBS:-4}" \
                           pip wheel --no-build-isolation --no-deps \
                               -w "$BUILD_TMP/wheel" "$BUILD_TMP/src"; then
                            BUILT=$(ls "$BUILD_TMP"/wheel/sageattention-*.whl 2>/dev/null | head -1 || true)
                        fi
                    fi
                    if [[ -n "$BUILT" ]]; then
                        # Inject the SM as PEP 427 build tag, like the
                        # prebuilt release assets
                        # (sageattention-<ver>-<SM>-cp<py>-cp<py>-<plat>.whl).
                        BASE=$(basename "$BUILT")
                        mkdir -p "$LOCAL_DIR"
                        cp "$BUILT" "${LOCAL_DIR}/${BASE/-cp/-${SM}-cp}"
                        sage_install "${LOCAL_DIR}/${BASE/-cp/-${SM}-cp}" "local build" || true
                    else
                        warn "Sage 2.x build failed — falling back to PyPI sageattention"
                        pip install sageattention || warn "PyPI fallback also failed"
                    fi
                    rm -rf "$BUILD_TMP"
                fi
            fi
        fi
        unset -f sage_install
    fi
fi

# ----- Start ComfyUI first (in background) -----------------------------------
# We start ComfyUI before nginx to avoid a 502 Bad Gateway window during
# custom-node loading (which can take 15-30s).
ok "Starting ComfyUI on 127.0.0.1:${INTERNAL_PORT}"
cd "$COMFYUI_HOME"
# Vast.ai/RunPod containers default to RLIMIT_MEMLOCK=8MB and don't grant
# IPC_LOCK, so we can't raise it from inside. ComfyUI's "smart memory" mode
# tries to pin near-all-host-RAM (it reads /proc/meminfo, not the cgroup),
# then mlock() fails mid-generation (typically at RIFE/IFNet frame
# interpolation) and the kernel kills the process. --disable-smart-memory
# falls back to load/unload of models per step and avoids the pinned path.
# Try to raise memlock first (works on hosts with IPC_LOCK granted, no-op
# otherwise — never fatal).
ulimit -l unlimited 2>/dev/null || true
# A function, so `comfy-restart` can have ComfyUI started again with the same
# arguments (a custom node installed while it runs loads only at start).
COMFY_PIDFILE=/run/comfyui.pid
COMFY_RESTART_FLAG=/run/comfyui.restart
rm -f "$COMFY_RESTART_FLAG"
start_comfyui() {
    # ComfyUI and its custom nodes never get the token.
    env -u COMFYUI_TOKEN -u OPEN_BUTTON_TOKEN python3 main.py \
        --listen 127.0.0.1 \
        --port "$INTERNAL_PORT" \
        --base-directory "$WORKSPACE" \
        --enable-cors-header \
        --disable-smart-memory \
        "${COMFY_CACHE_ARGS[@]}" \
        "$@" &
    COMFY_PID=$!
    echo "$COMFY_PID" > "$COMFY_PIDFILE"
}
start_comfyui "$@"

# Bring nginx down with us if ComfyUI dies
trap 'kill -TERM $COMFY_PID 2>/dev/null; nginx -s quit 2>/dev/null; exit' INT TERM

# Wait for ComfyUI to bind the internal port (5 min timeout)
log "Waiting for ComfyUI to bind 127.0.0.1:${INTERNAL_PORT}..."
for i in $(seq 1 150); do
    if ! kill -0 $COMFY_PID 2>/dev/null; then
        err "ComfyUI died during boot. See the log above."
        exit 1
    fi
    if curl -fsS "http://127.0.0.1:${INTERNAL_PORT}/" -o /dev/null 2>/dev/null; then
        ok "ComfyUI responding on 127.0.0.1:${INTERNAL_PORT}"
        break
    fi
    sleep 2
    if (( i == 150 )); then
        warn "ComfyUI did not respond in 5 min — starting nginx anyway"
    fi
done

# ----- Start nginx (proxy with WebSocket support) ----------------------------
# Written from the template on every boot: port, token and the auth mode.
( umask 077; sed -e "s/listen 8188;/listen ${PORT};/" \
    -e "s/__TOKEN__/${COMFY_TOKEN}/g" \
    -e "s/__PASSWORD__/${COMFY_PASSWORD}/g" \
    -e "s/__DEFAULT__/${COMFY_AUTH_DEFAULT}/" \
    /etc/nginx/comfyui.conf.template > /etc/nginx/conf.d/comfyui.conf.tmp ) \
    && mv -f /etc/nginx/conf.d/comfyui.conf.tmp /etc/nginx/conf.d/comfyui.conf \
    || { err "Could not write nginx's config"; exit 1; }
# The sign-in page says what to type, for where this pod's token came from. Fixed text
# only, never the token.
case "$COMFY_PASSWORD_FROM" in
    WEBUI_ADMIN_PASSWORD) COMFY_LOGIN_HINT="Type the chat's password (WEBUI_ADMIN_PASSWORD in the pod's settings)"
                          COMFY_LOGIN_ENCODE=chat ;;
    COMFYUI_TOKEN)        COMFY_LOGIN_HINT="Type the pod's COMFYUI_TOKEN (Runpod: Edit Pod, Environment Variables; or the secret it names)"
                          COMFY_LOGIN_ENCODE=plain ;;
    OPEN_BUTTON_TOKEN)    COMFY_LOGIN_HINT="Use Vast.ai's Open button, or type the instance's OPEN_BUTTON_TOKEN"
                          COMFY_LOGIN_ENCODE=plain ;;
    *)                    COMFY_LOGIN_HINT="Type the token from the pod's log (the line 'ComfyUI: open …?token=…'), or open that link"
                          COMFY_LOGIN_ENCODE=plain
        # In the chat image, say why the chat's password does not open it.
        case "$COMFY_CHAT_NOTE" in
            unresolved) COMFY_LOGIN_HINT="The chat's password does not open ComfyUI on this pod: WEBUI_ADMIN_PASSWORD names a Runpod secret that was not found. Fix the secret or its name and restart the pod, or open the link in the pod's Logs (the line 'ComfyUI: open …?token=…')" ;;
            unreadable) COMFY_LOGIN_HINT="The chat's password does not open ComfyUI on this pod: the pod could not read WEBUI_ADMIN_PASSWORD. Open the link in the pod's Logs (the line 'ComfyUI: open …?token=…'), or type the token from it" ;;
            chat-off)   COMFY_LOGIN_HINT="This pod runs without the chat (CHAT=off), so the chat's password does not open ComfyUI: open the link in the pod's Logs (the line 'ComfyUI: open …?token=…'), type the token from it, or set COMFYUI_TOKEN" ;;
            missing)    COMFY_LOGIN_HINT="The template sets no WEBUI_ADMIN_PASSWORD, so ComfyUI has a token of its own: open the link in the pod's Logs (the line 'ComfyUI: open …?token=…'), or type the token from it. Set WEBUI_ADMIN_PASSWORD to use the chat's password here" ;;
        esac ;;
esac
COMFY_LOGIN_PAGE=$(< /etc/nginx/comfy-auth/login.html) && [[ -n "$COMFY_LOGIN_PAGE" ]] \
    || { err "ComfyUI's sign-in page template is missing"; exit 1; }
COMFY_LOGIN_PAGE=${COMFY_LOGIN_PAGE//__HINT__/"$COMFY_LOGIN_HINT"}
COMFY_LOGIN_PAGE=${COMFY_LOGIN_PAGE//__ENCODE__/"$COMFY_LOGIN_ENCODE"}
printf '%s\n' "$COMFY_LOGIN_PAGE" > /etc/nginx/comfy-auth/401.html.tmp \
    && chmod 644 /etc/nginx/comfy-auth/401.html.tmp \
    && mv -f /etc/nginx/comfy-auth/401.html.tmp /etc/nginx/comfy-auth/401.html \
    || { err "Could not write ComfyUI's sign-in page"; exit 1; }
nginx -t || { err "nginx config test failed"; exit 1; }
nginx
# Verify nginx actually bound the public port (the base image ships its own
# nginx.conf — if conf.d include is missing our server block is silently dropped)
for i in {1..10}; do
    if curl -fsS -o /dev/null "http://127.0.0.1:${PORT}/healthz" 2>/dev/null; then
        ok "nginx running on port ${PORT} → proxy to 127.0.0.1:${INTERNAL_PORT}"
        break
    fi
    if (( i == 10 )); then
        warn "nginx is NOT responding on port ${PORT} after 10s"
        warn "Active nginx listeners:"
        nginx -T 2>/dev/null | grep -E "^\s*listen" || true
        err "nginx failed to bind ${PORT} — check /etc/nginx/nginx.conf includes conf.d/*.conf"
        exit 1
    fi
    sleep 1
done

# ----- How to open ComfyUI ---------------------------------------------------
# Always said, so the log never leaves anyone guessing. Only a token the pod generated
# goes in it (as a ready-made link): one set in COMFYUI_TOKEN / OPEN_BUTTON_TOKEN / the
# chat's password is already known to whoever set it, and stays out of the log (which
# an agent that manages the pod may read). The link goes only to the container's own
# output (Runpod: the pod's Logs), never to comfyforge-boot.log on the volume.
VAST_PORT_VAR="VAST_TCP_PORT_${PORT}"
if [[ -n "${RUNPOD_POD_ID:-}" ]]; then
    COMFY_ADDR="https://${RUNPOD_POD_ID}-${PORT}.proxy.runpod.net/"
elif [[ -n "${PUBLIC_IPADDR:-}" && -n "${!VAST_PORT_VAR:-}" ]]; then
    COMFY_ADDR="http://${PUBLIC_IPADDR}:${!VAST_PORT_VAR}/"
else
    COMFY_ADDR="http://<this host>:${PORT}/"
fi
if [[ "$COMFY_AUTH_MODE" != token ]]; then
    ok "ComfyUI: open ${COMFY_ADDR} (no token: COMFYUI_AUTH_MODE=${COMFY_AUTH_MODE})"
else
    if [[ "$COMFY_PASSWORD_FROM" == WEBUI_ADMIN_PASSWORD ]]; then
        ok "ComfyUI: open ${COMFY_ADDR} and type the chat's password (the template's WEBUI_ADMIN_PASSWORD)"
    elif [[ "$COMFY_TOKEN_FROM" != "$COMFY_TOKEN_FILE" ]]; then
        ok "ComfyUI: open ${COMFY_ADDR} and type the value of ${COMFY_TOKEN_FROM}"
        ok "         (scripts: the header 'Authorization: Bearer <token>')"
    fi
    if [[ "$COMFY_TOKEN_FROM" == "$COMFY_TOKEN_FILE" ]]; then
        echo -e "${C_GREEN}[+]${C_RESET} ComfyUI: open ${COMFY_ADDR}?token=${COMFY_TOKEN}" >&3
        ok "ComfyUI's link (with its token) is in the container's log, not in this file"
    fi
fi
exec 3>&-

# Keep the container alive while ComfyUI runs. When it ends because `comfy-restart`
# asked, start it again; any other end stops the container, as before.
while true; do
    wait $COMFY_PID
    [[ -f "$COMFY_RESTART_FLAG" ]] || break
    rm -f "$COMFY_RESTART_FLAG"
    ok "Restarting ComfyUI (asked by comfy-restart)"
    start_comfyui "$@"
done
