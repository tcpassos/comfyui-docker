#!/bin/bash
# =============================================================================
#  comfyui-cloud-chat entrypoint. Starts, in the background:
#    1. the LLM download (parallel ranges, sha256) and then llama-server
#    2. arthouse over HTTP (MCP for Open WebUI, signed image URLs)
#    3. Open WebUI, then its one-time setup, and once the LLM answers, the chat on the
#       public port; until then that port shows a page that says what is loading
#  and hands the foreground to the comfyui-cloud entrypoint (ComfyUI + nginx).
#  Each background service restarts if it dies. Logs: /workspace/logs/.
# =============================================================================
set -uo pipefail

# Where the models and the data live, before anything is written: sets WORKSPACE (the
# data) and MODELS_DIR ($WORKSPACE/models links to it when it is elsewhere, such as a
# Runpod global volume). The base entrypoint sources it again, which changes nothing.
# shellcheck source=../storage.sh
source /usr/local/lib/comfy-storage.sh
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
# Open WebUI's embedding cache: with the data, never on an object store (the image sets
# it to /workspace, which a global volume alone at /workspace is).
[[ "${FASTEMBED_CACHE_PATH:-}" == /workspace/fastembed-cache ]] \
    && export FASTEMBED_CACHE_PATH="$WORKSPACE/fastembed-cache"
# arthouse downloads models in pieces too: on an object store, through the scratch disk.
if [[ -n "$COMFY_MODELS_OBJECT_STORE" ]]; then
    export ARTHOUSE_SCRATCH_DIR="$COMFY_SCRATCH_DIR/arthouse"
    mkdir -p "$ARTHOUSE_SCRATCH_DIR"
fi

say() { echo -e "\e[35m[stack]\e[0m $*"; }

# ComfyUI's token is for the comfyui-cloud entrypoint (its nginx) only: kept aside here
# and handed back to it at the end, so the chat's services never get it. arthouse
# reaches ComfyUI inside the pod, on 127.0.0.1:8189, without it.
COMFY_TOKEN_ENV=()
for var in COMFYUI_TOKEN OPEN_BUTTON_TOKEN; do
    [[ -n "${!var:-}" ]] && COMFY_TOKEN_ENV+=("$var=${!var}")
    unset "$var"
done
unset COMFYUI_CHAT_TOKEN COMFYUI_CHAT_PASSWORD_NOTE   # only ever set below, from the chat's password
# One password for the pod: the chat's admin can already run code on the pod (Open
# WebUI's Functions and Tools), so ComfyUI's port takes the same password when the
# template sets no token of its own (COMFYUI_TOKEN and OPEN_BUTTON_TOKEN come first, in
# the entrypoint). It goes to nginx as base64url of its UTF-8 (trimmed, NFC, without
# "="), so any character and any length work there; ComfyUI's sign-in page encodes what
# is typed the same way. Only the sign-in page takes it, slowed down for every try (the
# cookie and the header use the pod's own token). Never an unresolved Runpod secret,
# which anyone could guess. When the password is not used, the sign-in page says why
# (COMFYUI_CHAT_PASSWORD_NOTE), so nobody is left looking for a token.
chat_password="${WEBUI_ADMIN_PASSWORD:-}"
if [[ "$chat_password" == *"{{"* ]]; then
    say "WEBUI_ADMIN_PASSWORD names a Runpod secret that was not found: ComfyUI's port"
    say "will not take it. Create the secret under Runpod > Secrets, or fix the name."
    COMFY_TOKEN_ENV+=("COMFYUI_CHAT_PASSWORD_NOTE=unresolved")
elif [[ -n "${chat_password//[[:space:]]/}" ]]; then
    chat_token=$(python3 -c 'import base64, os, unicodedata
p = unicodedata.normalize("NFC", os.environ["WEBUI_ADMIN_PASSWORD"].strip())
print(base64.urlsafe_b64encode(p.encode()).decode().rstrip("="))')
    if [[ -n "$chat_token" ]]; then
        COMFY_TOKEN_ENV+=("COMFYUI_CHAT_TOKEN=$chat_token")
        # 12 UTF-8 bytes are 16 characters of base64url.
        if (( ${#chat_token} < 16 )); then
            say "WEBUI_ADMIN_PASSWORD is short (under 12 bytes): it opens the chat and"
            say "ComfyUI, whose sign-in page allows 10 tries a minute. A longer one is safer."
        fi
    else
        COMFY_TOKEN_ENV+=("COMFYUI_CHAT_PASSWORD_NOTE=unreadable")
    fi
    unset chat_token
else
    COMFY_TOKEN_ENV+=("COMFYUI_CHAT_PASSWORD_NOTE=missing")
fi
unset chat_password

# ----- The waiting page ---------------------------------------------------------
# Until the chat is ready the public port shows waiting.html, which reads what is
# loading from small JSON files here: llm.json and chat.json (written only by this
# script: llm by the LLM part, chat by the Open WebUI part) and fetch.json (download
# progress, from arthouse-fetch-model). Only fixed words go in them, never a URL.
STATUS="/run/arthouse-stack"
rm -rf "$STATUS" && mkdir -p "$STATUS" && chmod 755 "$STATUS"
status() {  # status <llm|chat> <phase> [reason]
    jq -n --arg p "$2" --arg r "${3:-}" '{phase: $p, reason: $r}' > "$STATUS/$1.json.tmp" \
        && chmod 644 "$STATUS/$1.json.tmp" && mv -f "$STATUS/$1.json.tmp" "$STATUS/$1.json"
}
install_site() {  # install_site <conf>: the public port's server block, swapped in whole
    local dest=/etc/nginx/conf.d/arthouse-stack.conf
    sed "s/listen 8080;/listen ${STACK_PORT};/" "$1" > "$dest.tmp" && mv -f "$dest.tmp" "$dest"
}
status llm starting
status chat starting
# The page says it when the chats will not survive the pod (comfy-storage).
if [[ "$COMFY_STORAGE_NOTE" == ephemeral-data ]]; then
    jq -n '{note: "ephemeral-data"}' > "$STATUS/storage.json" && chmod 644 "$STATUS/storage.json"
fi
# A container that ran before has the full chat in conf.d: put the page back first.
install_site /opt/arthouse-stack/nginx-waiting.conf

# ----- The LLM is chosen by the template, not by the image ----------------------
if [[ -z "${LLM_URL:-}" ]]; then
    say "LLM_URL is not set. Set it to the direct link of a .gguf file and start the"
    say "pod again. A tested model is in chat/presets/ of the comfyui-docker repo."
    exit 1
fi

# "none" clears a variable. A template cannot be overridden with an empty value
# (Runpod drops it), so a pod that swaps the LLM needs a way to drop the template's
# hash and vision projector, which belong to the template's own model.
for var in LLM_SHA256 MMPROJ_URL MMPROJ_SHA256 LLM_EXTRA_ARGS LLM_PARALLEL; do
    [[ "${!var:-}" == "none" ]] && export "$var="
done

# A model split in parts (name-00001-of-00002.gguf ...) is listed part by part in
# LLM_URL, separated by spaces, and LLM_SHA256 then holds one hash per part in the same
# order. The parts land side by side; llama-server is given the first and finds the rest.
read -ra LLM_URLS <<< "$LLM_URL"
read -ra LLM_SHAS <<< "${LLM_SHA256:-}"
if (( ${#LLM_URLS[@]} == 0 )); then
    say "LLM_URL holds no link. Set it to the direct link of a .gguf file."
    exit 1
fi
if (( ${#LLM_SHAS[@]} && ${#LLM_SHAS[@]} != ${#LLM_URLS[@]} )); then
    say "LLM_SHA256 holds ${#LLM_SHAS[@]} hashes for ${#LLM_URLS[@]} files in LLM_URL: give one"
    say "per file, in the same order, or set it to none."
    exit 1
fi
# LLM_CTX is the context of each conversation, LLM_PARALLEL how many the LLM answers at
# the same time.
LLM_CTX="${LLM_CTX:-}" LLM_PARALLEL="${LLM_PARALLEL:-}"
LLM_CTX="${LLM_CTX//[[:space:]]/}" LLM_PARALLEL="${LLM_PARALLEL//[[:space:]]/}"
LLM_CTX="${LLM_CTX:-32768}" LLM_PARALLEL="${LLM_PARALLEL:-1}"
for var in LLM_CTX LLM_PARALLEL; do
    if ! [[ "${!var}" =~ ^[1-9][0-9]{0,8}$ ]]; then
        say "$var must be a whole number of 1 or more, not '${!var}'."
        exit 1
    fi
done
export LLM_CTX LLM_PARALLEL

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
LLM_FILES=()
for url in "${LLM_URLS[@]}"; do LLM_FILES+=("$MODELS/$(basename "${url%%\?*}")"); done
# llama-server opens a split model by its first part, wherever it is in the list.
LLM_FILE="${LLM_FILES[0]}"
for f in "${LLM_FILES[@]}"; do
    [[ "$f" =~ -00001-of-[0-9]{5}\.gguf$ ]] && { LLM_FILE="$f"; break; }
done
MMPROJ_FILE=""
[[ -n "${MMPROJ_URL:-}" ]] && MMPROJ_FILE="$MODELS/$(basename "${MMPROJ_URL%%\?*}")"
# A volume keeps the LLMs of earlier boots: the log names them, for when it runs short.
for f in "$MODELS"/*.gguf; do
    [[ -f "$f" && " ${LLM_FILES[*]} $MMPROJ_FILE " != *" $f "* ]] || continue
    say "not used by this LLM, $(du -h "$f" | cut -f1): $f (delete it if the volume runs short)"
done

run_llm() {
    # -c is the context of all the conversations together: llama-server splits it evenly.
    local args=(-m "$LLM_FILE" --alias "$LLM_ALIAS" --jinja -ngl 99 -fa on
                -c $(( LLM_CTX * LLM_PARALLEL )) -np "$LLM_PARALLEL"
                --host 127.0.0.1 --port 8000 --metrics)
    # A cache of its own per conversation: a shared one gains nothing here, and in
    # llama.cpp v1.2.0 it breaks multi-token prediction with more than one (#30368).
    (( LLM_PARALLEL > 1 )) && args+=(--no-kv-unified)
    [[ -n "$MMPROJ_FILE" ]] && args+=(--mmproj "$MMPROJ_FILE")
    # shellcheck disable=SC2206
    [[ -n "${LLM_EXTRA_ARGS:-}" ]] && args+=(${LLM_EXTRA_ARGS})
    exec llama-server "${args[@]}"
}
export -f run_llm
export LLM_FILE MMPROJ_FILE LLM_ALIAS LLM_PARALLEL

(
    say "fetching the LLM into $MODELS"
    status llm download
    export FETCH_STATUS="$STATUS/fetch.json"
    [[ -n "$COMFY_MODELS_OBJECT_STORE" ]] && export FETCH_SCRATCH_DIR="$COMFY_SCRATCH_DIR/llm"
    if [[ -n "$MMPROJ_FILE" ]]; then
        arthouse-fetch-model "$MMPROJ_URL" "$MMPROJ_FILE" "${MMPROJ_SHA256:-}" >> "$LOGS/fetch.log" 2>&1 \
            || { say "mmproj download failed, see $LOGS/fetch.log"; status llm failed download; exit 1; }
    fi
    for i in "${!LLM_URLS[@]}"; do
        arthouse-fetch-model "${LLM_URLS[$i]}" "${LLM_FILES[$i]}" "${LLM_SHAS[$i]:-}" >> "$LOGS/fetch.log" 2>&1 \
            || { say "LLM download failed, see $LOGS/fetch.log"; status llm failed download; exit 1; }
    done
    say "starting llama-server"
    status llm loading
    # Exits of llama-server from this boot on: three in a row tell the page it fails.
    touch "$LOGS/llama.log"
    exits() { grep -c "^\[stack\] llama exited" "$LOGS/llama.log"; }
    exits_before=$(exits)
    keep_running llama bash -c run_llm
    # llama-server answers /health with 503 while it loads the model, 200 once it can
    # chat. It is watched for good: after a crash keep_running starts it again.
    state=loading
    while true; do
        if curl -fsS --max-time 5 -o /dev/null http://127.0.0.1:8000/health 2>/dev/null; then
            [[ "$state" == ready ]] || { say "llama-server ready"; status llm ready; state=ready; }
            exits_before=$(exits)
        elif (( $(exits) - exits_before >= 3 )); then
            [[ "$state" == failed ]] || { say "llama-server keeps exiting, see $LOGS/llama.log"
                                          status llm failed llm-crash; state=failed; }
        elif [[ "$state" != loading ]]; then
            status llm loading; state=loading
        fi
        sleep 3
    done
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
# An arthouse that reads pictures attached in the chat (arthouse.attachments) takes the
# user's Open WebUI session on its connection and its own token beside it; an older one
# only knows its token as the bearer, so the connection stays as it was for it.
if [[ -f "$ARTHOUSE_HOME/src/arthouse/attachments.py" ]]; then
    export ARTHOUSE_SHARES_ATTACHMENTS=1
else
    export ARTHOUSE_SHARES_ATTACHMENTS=
fi

# Nothing here names the image model: arthouse uses the one whose files ComfyUI has,
# and those come from the config the base entrypoint resolves. A file that config marks
# with `role: arthouse:<package>.<param>` (a person's own model in place of a package's)
# is the one arthouse uses for that package once it is downloaded.
say "starting arthouse"
keep_running arthouse env \
    ARTHOUSE_TRANSPORT=http ARTHOUSE_HTTP_HOST=127.0.0.1 ARTHOUSE_HTTP_PORT=8765 \
    ARTHOUSE_PUBLIC_URL="$PUBLIC_URL" ARTHOUSE_COMFYUI_URL=http://127.0.0.1:8189 \
    ARTHOUSE_DATA_DIR="$ARTHOUSE_DATA" ARTHOUSE_RENDER_WAIT="${ARTHOUSE_RENDER_WAIT:-170}" \
    ARTHOUSE_COMFYUI_MODELS_DIR="$MODELS" ARTHOUSE_COMFYUI_OUTPUT_DIR="$WORKSPACE/output" \
    ARTHOUSE_COMFYUI_RESTART=comfy-restart \
    ARTHOUSE_COMFYUI_CONFIG="$WORKSPACE/config.json" \
    ARTHOUSE_OPENWEBUI_URL=http://127.0.0.1:3000 \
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
    OPEN_WEBUI_TRUSTED_APP_MESSAGES="${OPEN_WEBUI_TRUSTED_APP_MESSAGES-arthouse}" \
    OPENAI_API_BASE_URL=http://127.0.0.1:8000/v1 OPENAI_API_KEY=none \
    ENABLE_TITLE_GENERATION=False ENABLE_TAGS_GENERATION=False \
    ENABLE_FOLLOW_UP_GENERATION=False ENABLE_AUTOCOMPLETE_GENERATION=False \
    /opt/open-webui/bin/open-webui serve --host 127.0.0.1 --port 3000

(
    if ! wait_http http://127.0.0.1:3000/health 900; then
        say "Open WebUI did not come up, see $LOGS/open-webui.log"; status chat failed webui; exit 1
    fi
    : > "$LOGS/provision.log"
    for _ in 1 2 3 4 5; do
        OWUI_DATA="$OWUI_DATA" LLM_ALIAS="$LLM_ALIAS" \
            python3 /usr/local/bin/arthouse-provision-webui >> "$LOGS/provision.log" 2>&1 && break
        sleep 10
    done
    if ! grep -q "\[webui\] ready" "$LOGS/provision.log"; then
        say "Open WebUI setup failed, the chat stays closed; see $LOGS/provision.log"
        status chat failed setup; exit 1
    fi
    status chat ready
    # Open WebUI reads the model list when its page loads: opened before the LLM
    # answers, it shows no model and stays that way. So the chat opens only then.
    until [[ "$(jq -r .phase "$STATUS/llm.json" 2>/dev/null)" == ready ]]; do sleep 3; done
    install_site /opt/arthouse-stack/nginx-stack.conf
    # nginx is started by the comfyui-cloud entrypoint once ComfyUI is up, and reads
    # the new server block then. If it already runs, reload it while the port still
    # gives the waiting page's 503 (a reload sent while it is still starting can be
    # missed); any other answer means the chat's block is in.
    while true; do
        code=$(curl -s --max-time 5 -o /dev/null -w "%{http_code}" \
                   "http://127.0.0.1:${STACK_PORT}/api/version" 2>/dev/null)
        [[ "$code" == 503 ]] || [[ "$code" == 000 ]] || break
        [[ "$code" == 503 ]] && pgrep -x nginx >/dev/null && nginx -s reload 2>/dev/null
        sleep 5
    done
    say "chat open at $PUBLIC_URL"
) &

# ----- 4. ComfyUI + nginx in the foreground ------------------------------------
# The services above already have the chat's secrets. ComfyUI and its custom nodes
# do not need them, so they are not passed on.
exec env -u WEBUI_ADMIN_EMAIL -u WEBUI_ADMIN_PASSWORD -u WEBUI_SECRET_KEY \
    -u ARTHOUSE_HTTP_TOKEN -u DANBOORU_HTTP_TOKEN \
    "${COMFY_TOKEN_ENV[@]}" \
    /usr/local/bin/comfy-entrypoint "$@"
