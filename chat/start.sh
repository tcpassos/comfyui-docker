#!/bin/bash
# =============================================================================
#  comfyui-cloud-chat entrypoint. Starts, in the background:
#    1. the LLM download (parallel ranges, sha256) and then llama-server
#    2. arthouse over HTTP (MCP for Open WebUI, signed image URLs)
#    3. Open WebUI, then its one-time setup, and only then the public port
#  and hands the foreground to the comfyui-cloud entrypoint (ComfyUI + nginx).
#  Each background service restarts if it dies. Logs: /workspace/logs/.
# =============================================================================
set -uo pipefail

WORKSPACE="${WORKSPACE:-/workspace}"
LOGS="$WORKSPACE/logs"
MODELS="$WORKSPACE/models"
ARTHOUSE_DATA="$WORKSPACE/arthouse"
OWUI_DATA="$WORKSPACE/open-webui"
STACK_PORT="${STACK_PORT:-8080}"
LLM_ALIAS="${LLM_ALIAS:-arthouse-llm}"
# The project was called easel until 0.7.0: a volume from before keeps its gallery and
# its tokens under the new name.
if [[ -d "$WORKSPACE/easel" && ! -e "$ARTHOUSE_DATA" ]]; then
    mv "$WORKSPACE/easel" "$ARTHOUSE_DATA"
fi
mkdir -p "$LOGS" "$MODELS" "$ARTHOUSE_DATA" "$OWUI_DATA"

say() { echo -e "\e[35m[stack]\e[0m $*"; }

# ----- The LLM is chosen by the template, not by the image ----------------------
if [[ -z "${LLM_URL:-}" ]]; then
    say "LLM_URL is not set. Set it to the direct link of a .gguf file and start the"
    say "pod again. A tested model is in chat/presets/ of the comfyui-docker repo."
    exit 1
fi

# "none" clears a variable. A template cannot be overridden with an empty value
# (Runpod drops it), so a pod that swaps the LLM needs a way to drop the template's
# hash and vision projector, which belong to the template's own model.
for var in LLM_SHA256 MMPROJ_URL MMPROJ_SHA256 LLM_EXTRA_ARGS; do
    [[ "${!var:-}" == "none" ]] && export "$var="
done

# ----- Secrets that must survive a restart: generated once, kept on the volume --
secret() {  # secret <file> -> prints the value, creating it on first use
    local f="$1"
    [[ -s "$f" ]] || { python3 -c "import secrets; print(secrets.token_urlsafe(32))" > "$f"; chmod 600 "$f"; }
    cat "$f"
}
export ARTHOUSE_HTTP_TOKEN="${ARTHOUSE_HTTP_TOKEN:-$(secret "$ARTHOUSE_DATA/http-token")}"
export DANBOORU_HTTP_TOKEN="${DANBOORU_HTTP_TOKEN:-$(secret "$ARTHOUSE_DATA/danbooru-token")}"
export WEBUI_SECRET_KEY="${WEBUI_SECRET_KEY:-$(secret "$OWUI_DATA/secret-key")}"

if [[ -n "${RUNPOD_POD_ID:-}" ]]; then
    PUBLIC_URL="https://${RUNPOD_POD_ID}-${STACK_PORT}.proxy.runpod.net"
else
    PUBLIC_URL="${STACK_PUBLIC_URL:-http://localhost:${STACK_PORT}}"
fi
say "public address: $PUBLIC_URL"

keep_running() {  # keep_running <name> <command...>: restart on exit, log to file
    local name="$1"; shift
    (
        while true; do
            "$@" >> "$LOGS/$name.log" 2>&1
            echo "[stack] $name exited with $?, restarting in 5 s" >> "$LOGS/$name.log"
            sleep 5
        done
    ) &
}

wait_http() {  # wait_http <url> <seconds>
    for _ in $(seq 1 "$2"); do curl -fsS -o /dev/null "$1" 2>/dev/null && return 0; sleep 1; done
    return 1
}

# ----- 1. LLM -----------------------------------------------------------------
LLM_FILE="$MODELS/$(basename "${LLM_URL%%\?*}")"
MMPROJ_FILE=""
[[ -n "${MMPROJ_URL:-}" ]] && MMPROJ_FILE="$MODELS/$(basename "${MMPROJ_URL%%\?*}")"

run_llm() {
    local args=(-m "$LLM_FILE" --alias "$LLM_ALIAS" --jinja -ngl 99 -fa on
                -c "${LLM_CTX:-32768}" -np 1 --host 127.0.0.1 --port 8000 --metrics)
    [[ -n "$MMPROJ_FILE" ]] && args+=(--mmproj "$MMPROJ_FILE")
    # shellcheck disable=SC2206
    [[ -n "${LLM_EXTRA_ARGS:-}" ]] && args+=(${LLM_EXTRA_ARGS})
    exec llama-server "${args[@]}"
}
export -f run_llm
export LLM_FILE MMPROJ_FILE LLM_ALIAS

(
    say "fetching the LLM into $MODELS"
    if [[ -n "$MMPROJ_FILE" ]]; then
        arthouse-fetch-model "$MMPROJ_URL" "$MMPROJ_FILE" "${MMPROJ_SHA256:-}" >> "$LOGS/fetch.log" 2>&1 \
            || { say "mmproj download failed, see $LOGS/fetch.log"; exit 1; }
    fi
    arthouse-fetch-model "$LLM_URL" "$LLM_FILE" "${LLM_SHA256:-}" >> "$LOGS/fetch.log" 2>&1 \
        || { say "LLM download failed, see $LOGS/fetch.log"; exit 1; }
    say "starting llama-server"
    keep_running llama bash -c run_llm
    wait
) &

# ----- 2. arthouse, installed from GitHub at ARTHOUSE_REF -----------------------------
# The stack is nothing without it, so a failed install stops the boot instead of
# leaving a service that restarts forever.
APPS="$WORKSPACE/apps"
say "installing arthouse ($ARTHOUSE_REF)"
if ! arthouse-install-apps arthouse >> "$LOGS/install.log" 2>&1; then
    say "arthouse install failed, see $LOGS/install.log"
    tail -5 "$LOGS/install.log"
    exit 1
fi
ARTHOUSE_HOME="$APPS/arthouse"
export ARTHOUSE_SKILL="$ARTHOUSE_HOME/skills/generate-image/SKILL.md"

# Nothing here names the image model: arthouse uses the one whose files ComfyUI has,
# and those come from the config the base entrypoint resolves.
say "starting arthouse"
keep_running arthouse env \
    ARTHOUSE_TRANSPORT=http ARTHOUSE_HTTP_HOST=127.0.0.1 ARTHOUSE_HTTP_PORT=8765 \
    ARTHOUSE_PUBLIC_URL="$PUBLIC_URL" ARTHOUSE_COMFYUI_URL=http://127.0.0.1:8188 \
    ARTHOUSE_DATA_DIR="$ARTHOUSE_DATA" ARTHOUSE_RENDER_WAIT="${ARTHOUSE_RENDER_WAIT:-170}" \
    ARTHOUSE_COMFYUI_MODELS_DIR="$MODELS" ARTHOUSE_COMFYUI_OUTPUT_DIR="$WORKSPACE/output" \
    ARTHOUSE_COMFYUI_RESTART=comfy-restart \
    "$ARTHOUSE_HOME/.venv/bin/python" -m arthouse.server

# The Civitai search server comes with arthouse (vendor/): the official one, limited to
# the tools that read. An arthouse from before it uses the hosted server instead. With
# CIVITAI_ACCOUNT_LEVEL=true, searches follow the browsing level of the CIVITAI_TOKEN
# account; otherwise they return what anyone sees.
CIVITAI_MCP="$ARTHOUSE_HOME/vendor/civitai-mcp-server.mjs"
if [[ -f "$CIVITAI_MCP" ]]; then
    say "starting the Civitai search server"
    keep_running civitai env         MCP_TRANSPORT=http PORT=8767 CIVITAI_API_KEY= CIVITAI_WEB_URL=https://civitai.com         CIVITAI_BROWSE_ONLY=true LOCAL_USER_BROWSING_LEVEL="${CIVITAI_ACCOUNT_LEVEL:-false}"         node "$CIVITAI_MCP"
fi

# ----- 2b. mcp-danbooru, installed from GitHub at DANBOORU_REF ------------------
(
    say "installing mcp-danbooru ($DANBOORU_REF)"
    arthouse-install-apps danbooru >> "$LOGS/install.log" 2>&1 \
        || { say "mcp-danbooru install failed, see $LOGS/install.log"; exit 1; }
    say "starting mcp-danbooru"
    keep_running danbooru env \
        DANBOORU_TRANSPORT=http DANBOORU_HTTP_HOST=127.0.0.1 DANBOORU_HTTP_PORT=8766 \
        "$APPS/mcp-danbooru/bin/mcp-danbooru"
    wait
) &

# ----- 3. Open WebUI, its setup, then the public port --------------------------
say "starting Open WebUI"
keep_running open-webui env \
    DATA_DIR="$OWUI_DATA" HF_HOME="$WORKSPACE/hf" \
    WEBUI_URL="$PUBLIC_URL" WEBUI_AUTH=True \
    ENABLE_OLLAMA_API=False \
    OPENAI_API_BASE_URL=http://127.0.0.1:8000/v1 OPENAI_API_KEY=none \
    ENABLE_TITLE_GENERATION=False ENABLE_TAGS_GENERATION=False \
    ENABLE_FOLLOW_UP_GENERATION=False ENABLE_AUTOCOMPLETE_GENERATION=False \
    /opt/open-webui/bin/open-webui serve --host 127.0.0.1 --port 3000

(
    if ! wait_http http://127.0.0.1:3000/health 900; then
        say "Open WebUI did not come up, see $LOGS/open-webui.log"; exit 1
    fi
    : > "$LOGS/provision.log"
    for _ in 1 2 3 4 5; do
        OWUI_DATA="$OWUI_DATA" LLM_ALIAS="$LLM_ALIAS" \
            python3 /usr/local/bin/arthouse-provision-webui >> "$LOGS/provision.log" 2>&1 && break
        sleep 10
    done
    if ! grep -q "\[webui\] ready" "$LOGS/provision.log"; then
        say "Open WebUI setup failed, public port stays closed; see $LOGS/provision.log"; exit 1
    fi
    sed "s/listen 8080;/listen ${STACK_PORT};/" /opt/arthouse-stack/nginx-stack.conf \
        > /etc/nginx/conf.d/arthouse-stack.conf
    # nginx is started by the comfyui-cloud entrypoint once ComfyUI is up; if it is
    # already running, load the new server block now.
    pgrep -x nginx >/dev/null && nginx -s reload
    say "chat open at $PUBLIC_URL"
) &

# ----- 4. ComfyUI + nginx in the foreground ------------------------------------
# The services above already have the chat's secrets. ComfyUI and its custom nodes
# do not need them, so they are not passed on.
exec env -u WEBUI_ADMIN_EMAIL -u WEBUI_ADMIN_PASSWORD -u WEBUI_SECRET_KEY \
    -u ARTHOUSE_HTTP_TOKEN -u DANBOORU_HTTP_TOKEN \
    /usr/local/bin/comfy-entrypoint "$@"
