#!/bin/bash
# =============================================================================
#  comfy-provision — populate a target directory from a config.json
#  - Used at runtime by entrypoint.sh (TARGET=/workspace, default)
#  - Used at build time by ComfyForge-generated Dockerfile.bake (TARGET=/opt/preinstalled)
#  Idempotent: skips clones that already have .git and downloads whose file
#  already exists and is non-empty.
#  A model the person deleted for another one stays deleted: models/.replaced.json,
#  {"<folder>/<file>": "<folder>/<other file>"}, names files that are not downloaded
#  while the other file is there.
#
#  Env:
#    CONFIG               Path to config.json (required)
#    PROVISION_TARGET     Destination root (default /workspace)
#    HF_TOKEN             HuggingFace token (optional)
#    CIVITAI_TOKEN        Civitai token (optional)
#    UPDATE_NODES         If "true", git-pull existing nodes (default false)
#    MODELS_DIR, COMFY_MODELS_OBJECT_STORE, COMFY_SCRATCH_DIR
#                         From comfy-storage: models on an object store are
#                         downloaded on the scratch disk and copied over whole
# =============================================================================
set -uo pipefail

CONFIG="${CONFIG:?CONFIG env var is required (path to config.json)}"
TARGET="${PROVISION_TARGET:-/workspace}"
HF_TOKEN="${HF_TOKEN:-}"
CIVITAI_TOKEN="${CIVITAI_TOKEN:-}"
UPDATE_NODES="${UPDATE_NODES:-false}"
# Set by comfy-storage when MODELS_DIR is an object store (a Runpod global volume):
# model files are then downloaded on SCRATCH and copied over whole.
SCRATCH="${COMFY_SCRATCH_DIR:-/var/tmp/comfy-scratch}"

C_CYAN="\e[36m"; C_GREEN="\e[32m"; C_RED="\e[31m"; C_YELLOW="\e[33m"; C_RESET="\e[0m"
log()  { echo -e "${C_CYAN}[*]${C_RESET} $*"; }
ok()   { echo -e "${C_GREEN}[+]${C_RESET} $*"; }
warn() { echo -e "${C_YELLOW}[!]${C_RESET} $*"; }
err()  { echo -e "${C_RED}[-]${C_RESET} $*" >&2; }

# Runpod leaves the reference as it is when the secret does not exist. It is no token, and
# in a Civitai link it makes every download fail.
for name in HF_TOKEN CIVITAI_TOKEN; do
    if [[ "${!name}" == *"{{"* ]]; then
        warn "$name is '${!name}': Runpod did not find that secret. Going on without it. If a download needs it, create the secret under Runpod > Secrets with that name."
        printf -v "$name" ''
    fi
done

if [[ ! -f "$CONFIG" ]]; then
    err "Missing config.json at $CONFIG"
    exit 1
fi
if ! jq empty "$CONFIG" 2>/dev/null; then
    err "config.json at $CONFIG is invalid JSON. Fix it and retry."
    jq . "$CONFIG" || true
    exit 1
fi

# schemaVersion check — absent = legacy v1 (silent), unknown future = warn but proceed.
CFG_SCHEMA=$(jq -r '.schemaVersion // 1' "$CONFIG" 2>/dev/null || echo 1)
if [[ "$CFG_SCHEMA" != "1" ]]; then
    warn "config schemaVersion=$CFG_SCHEMA is newer than this provision script (supported: 1). Trying anyway."
fi

mkdir -p "${TARGET}/custom_nodes" "${TARGET}/models" "${TARGET}/user/default/workflows"

# Prefer uv (Astral) for pip operations — ~10-30x faster than pip and
# resolves all requirements in a single pass. Falls back to pip if uv isn't
# installed.
if command -v uv >/dev/null 2>&1; then
    PIP_INSTALL=(uv pip install --system)
else
    PIP_INSTALL=(pip install --upgrade-strategy only-if-needed)
fi

clone_node() {
    local url="$1" ref="${2:-}" subdir="${3:-}" path dir
    dir="${url##*/}"; dir="${dir%.git}"
    path="${TARGET}/custom_nodes/${dir}"
    if [[ -n "$subdir" ]]; then
        clone_node_subdir "$url" "$ref" "$subdir" "$dir" "$path"
        return
    fi
    if [[ -d "$path/.git" ]]; then
        if [[ "$UPDATE_NODES" == "true" && -z "$ref" ]]; then
            log "Updating node: $dir"
            git -C "$path" pull --ff-only 2>/dev/null || warn "git pull failed for $dir"
        else
            ok "Node already present: $dir (skip)"
        fi
    else
        log "Cloning node: $dir${ref:+ @ $ref}"
        git clone --recursive "$url" "$path" || { warn "Clone failed: $url"; return; }
        if [[ -n "$ref" ]]; then
            git -C "$path" checkout "$ref" 2>/dev/null \
                || warn "checkout '$ref' failed for $dir (kept HEAD)"
        fi
    fi
}

# A node that lives in a folder of a larger repository (a model repository on
# Hugging Face that ships its ComfyUI node beside the weights, say). Only that
# folder is fetched, without the repository's large files, and it becomes
# custom_nodes/<repo>. A marker file records what was installed: the folder is
# fetched again only when the ref or the folder asked for changes.
clone_node_subdir() {
    local url="$1" ref="$2" subdir="$3" dir="$4" path="$5" tmp want
    subdir="${subdir#/}"; subdir="${subdir%/}"
    if [[ -z "$subdir" || "$subdir" == *..* ]]; then
        warn "Node $dir: invalid subdir '$3' (skip)"; return
    fi
    want="${url} ${ref:-HEAD} ${subdir}"
    if [[ -f "$path/.provision-source" && "$(cat "$path/.provision-source")" == "$want" \
          && ( -n "$ref" || "$UPDATE_NODES" != "true" ) ]]; then
        ok "Node already present: $dir (skip)"; return
    fi
    log "Fetching node: $dir (${subdir}/${ref:+ @ $ref})"
    tmp=$(mktemp -d)
    if ! GIT_LFS_SKIP_SMUDGE=1 git clone --quiet --filter=blob:none --no-checkout "$url" "$tmp/repo"; then
        warn "Clone failed: $url"; rm -rf "$tmp"; return
    fi
    git -C "$tmp/repo" sparse-checkout set --no-cone "/${subdir}/" 2>/dev/null
    if ! GIT_LFS_SKIP_SMUDGE=1 git -C "$tmp/repo" checkout --quiet "${ref:-HEAD}" 2>/dev/null \
          || [[ ! -d "$tmp/repo/$subdir" ]]; then
        warn "Node $dir: '$subdir'${ref:+ at $ref} not found in $url (skip)"; rm -rf "$tmp"; return
    fi
    rm -rf "$path"
    mv "$tmp/repo/$subdir" "$path"
    printf '%s' "$want" > "$path/.provision-source"
    rm -rf "$tmp"
}

# Every downloader writes to a hidden ".<name>.part" beside the file (ComfyUI does
# not list it: not a model extension) and renames it when it is whole, so a name
# ComfyUI lists is always a complete file. A part left by a failed download is
# resumed at the next start.
_download_curl() {
    local url="$1" dest_dir="$2" fname="$3" auth_header="$4"
    local part="$dest_dir/.$fname.part"
    local args=(--fail --location --progress-bar --retry 3 --retry-delay 5 --continue-at -)
    [[ -n "$auth_header" ]] && args+=(-H "$auth_header")
    curl "${args[@]}" -o "$part" "$url"
    local rc=$?
    if (( rc != 0 )); then
        warn "Failed: $url (curl exit ${rc})"
        [[ -f "$part" && ! -s "$part" ]] && rm -f "$part"
        if [[ $rc -eq 23 ]]; then
            err "curl 23 = write failure. Disk full?"
            df -h "$dest_dir" || true
        fi
        return $rc
    fi
    mv -f "$part" "$dest_dir/$fname"
}

_drop_parts() {  # what an earlier aria2 or curl run left, once the file is whole
    rm -f "$1/.$2.part" "$1/.$2.part.aria2"
}

# huggingface_hub.hf_hub_download with HF_XET_HIGH_PERFORMANCE=1 uses hf-xet
# (bundled in huggingface_hub 1.x) for high-performance parallel downloads.
# The library always writes to {local_dir}/{path_in_repo} preserving subdirs,
# so we download to a temp dir and move the leaf file to {dest}/{fname} to keep
# the flat layout expected by ComfyUI's loaders. The temp dir is on the target's
# own disk, outside the models folders, so the move is a rename: a /tmp dir on
# another disk would copy, and ComfyUI would list the file while it grows.
_download_hf_xet() {
    local repo_type="$1" repo_id="$2" revision="$3" path_in_repo="$4"
    local dest_dir="$5" fname="$6"
    local tmp_dir tmp_root
    # Beside the folder (same disk, so the move is a rename), except for a download
    # that is copied to an object store afterwards: then dest_dir is on the scratch disk.
    tmp_root="$TARGET/.provision-tmp"
    if [[ "$dest_dir" == "$SCRATCH"/* ]]; then
        tmp_root="$SCRATCH/.provision-tmp"
    elif _models_elsewhere && [[ "$(realpath -m "$dest_dir")/" == "$(realpath -m "$MODELS_DIR")/"* ]]; then
        tmp_root="$(realpath -m "$MODELS_DIR")/.provision-tmp"   # MODELS_DIR on its own disk
    fi
    mkdir -p "$tmp_root"
    tmp_dir=$(mktemp -d "$tmp_root/hf.XXXXXX")
    if ! HF_XET_HIGH_PERFORMANCE=1 python3 - <<PY
import os, sys
from huggingface_hub import hf_hub_download
try:
    hf_hub_download(
        repo_id="$repo_id",
        filename="$path_in_repo",
        revision="$revision",
        repo_type="$repo_type",
        local_dir="$tmp_dir",
        token=os.environ.get("HF_TOKEN") or None,
    )
except Exception as e:
    print(f"hf_hub_download error: {e}", file=sys.stderr)
    sys.exit(1)
PY
    then
        rm -rf "$tmp_dir"
        return 1
    fi
    local downloaded="$tmp_dir/$path_in_repo"
    if [[ ! -s "$downloaded" ]]; then
        rm -rf "$tmp_dir"
        return 1
    fi
    mv "$downloaded" "$dest_dir/$fname"
    rm -rf "$tmp_dir"
    return 0
}

download_model() {
    local url="$1" dest_dir="$2" fname="$3"
    mkdir -p "$dest_dir"

    if [[ "$url" =~ ^https://([a-zA-Z0-9_-]+\.)?huggingface\.co.*/blob/ ]]; then
        url="${url/\/blob\//\/resolve\/}"
    fi

    if [[ -z "$fname" || "$fname" == "null" ]]; then
        fname="${url##*/}"; fname="${fname%%\?*}"
    fi

    # An older image let aria2 write under the final name: its control file says
    # the download did not finish. Resume it as a part.
    if [[ -f "$dest_dir/$fname.aria2" ]]; then
        warn "Unfinished download: $fname (resuming)"
        mv -f "$dest_dir/$fname" "$dest_dir/.$fname.part" 2>/dev/null || true
        mv -f "$dest_dir/$fname.aria2" "$dest_dir/.$fname.part.aria2"
    fi

    if [[ -s "$dest_dir/$fname" ]]; then
        ok "Already present: $fname (skip)"
        _cache_priority "$dest_dir/$fname"
        return 0
    fi

    local other
    if other=$(_replaced_by "$dest_dir/$fname"); then
        ok "Not downloaded: $fname was deleted, $other is used in its place"
        return 0
    fi

    local auth_header=""
    if [[ "$url" =~ ^https://([a-zA-Z0-9_-]+\.)?huggingface\.co ]]; then
        [[ -n "$HF_TOKEN" ]] && auth_header="Authorization: Bearer $HF_TOKEN"
    elif [[ "$url" =~ ^https://([a-zA-Z0-9_-]+\.)?civitai\.com ]]; then
        if [[ -n "$CIVITAI_TOKEN" ]]; then
            if [[ "$url" == *"?"* ]]; then url="${url}&token=$CIVITAI_TOKEN"
            else                            url="${url}?token=$CIVITAI_TOKEN"; fi
        fi
    fi

    # A gated repository (terms to accept per account) refuses every tool the same
    # way: say why once, instead of three tools failing with the cause in their logs.
    if [[ "$url" =~ ^https://huggingface\.co/(datasets/)?([^/]+/[^/]+)/resolve/ ]]; then
        local gate_repo="${BASH_REMATCH[1]}${BASH_REMATCH[2]}" gate
        local probe=(curl -sS -o /dev/null -D - -r 0-0 --connect-timeout 10 --max-time 15)
        [[ -n "$auth_header" ]] && probe+=(-H "$auth_header")
        gate=$("${probe[@]}" "$url" 2>/dev/null | tr -d '\r' \
               | awk -F': *' 'tolower($1)=="x-error-code" {print $2; exit}')
        if [[ "$gate" == "GatedRepo" ]]; then
            err "$fname not downloaded: https://huggingface.co/$gate_repo is gated."
            GATED_REPOS["$gate_repo"]=1
            return 1
        fi
    fi

    # Models on an object store (a Runpod global volume, see comfy-storage) take a
    # file written once, front to back; the downloaders below write theirs in pieces,
    # anywhere in the file. So the file is downloaded on the container's disk first,
    # then copied over.
    if _on_object_store "$dest_dir"; then
        # One folder per destination: the same file name in two kinds never shares a part.
        local work_dir
        work_dir="$SCRATCH/downloads/$(realpath -m "$dest_dir" | md5sum | cut -c1-12)"
        mkdir -p "$work_dir"
        _fetch_file "$url" "$work_dir" "$fname" "$auth_header" || return $?
        _publish "$work_dir" "$dest_dir" "$fname" || return $?
        _cache_priority "$dest_dir/$fname"
        return 0
    fi
    _fetch_file "$url" "$dest_dir" "$fname" "$auth_header"
}

# The file that took the place of a model the person deleted, when it is still there
# (paths inside the models folder, see the header). Without it, the model is downloaded
# again: a start never ends with neither of them.
_replaced_by() {  # _replaced_by <file>
    local models file other
    models=$(realpath -m "${MODELS_DIR:-$TARGET/models}")
    [[ -s "$models/.replaced.json" ]] || return 1
    file=$(realpath -m "$1")
    [[ "$file" == "$models/"* ]] || return 1
    other=$(jq -er --arg f "${file#"$models/"}" '.[$f] | strings' \
        "$models/.replaced.json" 2>/dev/null) || return 1
    [[ -n "$other" && "/$other/" != */../* && -s "$models/$other" ]] || return 1
    printf '%s\n' "$other"
}

_models_elsewhere() {  # MODELS_DIR is a folder outside TARGET (maybe another disk)
    [[ -n "${MODELS_DIR:-}" ]] || return 1
    [[ "$(realpath -m "$MODELS_DIR")/" != "$(realpath -m "$TARGET")/"* ]]
}

_on_object_store() {  # _on_object_store <dir>: inside MODELS_DIR, and that is an object store
    [[ -n "${COMFY_MODELS_OBJECT_STORE:-}" && -n "${MODELS_DIR:-}" ]] || return 1
    local dir models
    dir=$(realpath -m "$1"); models=$(realpath -m "$MODELS_DIR")
    [[ "$dir/" == "$models/"* ]]
}

# The path of <file> inside MODELS_DIR, or nothing when it is not in there.
_models_rel() {
    local f models
    f=$(realpath -m "$1"); models=$(realpath -m "${MODELS_DIR:-/nonexistent}")
    [[ "$f" == "$models/"* ]] && printf '%s\n' "${f#"$models/"}"
}

# With comfy-model-cache on (see the entrypoint), list a model of the config so that
# it is copied to the container's disk first.
_cache_priority() {  # _cache_priority <file in MODELS_DIR>
    [[ -n "${COMFY_MODEL_CACHE_DIR:-}" ]] || return 0
    local rel; rel=$(_models_rel "$1") || return 0
    [[ -n "$rel" ]] && printf '%s\n' "$rel" >> "$COMFY_MODEL_CACHE_DIR/.priority"
    return 0
}

# A download just copied to the object store: with comfy-model-cache on, it becomes
# the local copy (a rename on the same disk) instead of being deleted.
_keep_copy() {  # _keep_copy <downloaded file> <its place in MODELS_DIR>
    local rel
    if [[ -n "${COMFY_MODEL_CACHE_DIR:-}" ]] && rel=$(_models_rel "$2") && [[ -n "$rel" ]] \
        && command -v comfy-model-cache >/dev/null; then
        comfy-model-cache adopt "$1" "$rel" || rm -f "$1"
    else
        rm -f "$1"
    fi
}

# Copy a whole file from the container's disk into its folder on the object store:
# under a hidden name first, which ComfyUI does not list, then renamed.
_publish() {  # _publish <from dir> <to dir> <name>
    local from="$1" to="$2" fname="$3"
    log "Copying $fname to $to"
    if cp "$from/$fname" "$to/.$fname.part" && mv -f "$to/.$fname.part" "$to/$fname"; then
        _keep_copy "$from/$fname" "$to/$fname"
        return 0
    fi
    warn "Could not copy $fname to $to"
    rm -f "$to/.$fname.part" "$from/$fname"
    return 1
}

# Download `url` to `dest_dir/fname` with the fastest tool that works.
_fetch_file() {  # _fetch_file <url> <dest dir> <name> <auth header>
    local url="$1" dest_dir="$2" fname="$3" auth_header="$4"
    # HuggingFace URLs: try huggingface_hub + hf-xet first.
    # Falls through to aria2c/curl on any failure.
    if [[ "$url" =~ ^https://huggingface\.co/(datasets/)?([^/]+/[^/]+)/resolve/([^/?#]+)/([^?#]+) ]]; then
        local hf_repo_prefix="${BASH_REMATCH[1]}"
        local hf_repo_id="${BASH_REMATCH[2]}"
        local hf_revision="${BASH_REMATCH[3]}"
        local hf_path_in_repo="${BASH_REMATCH[4]}"
        local hf_repo_type="model"
        [[ -n "$hf_repo_prefix" ]] && hf_repo_type="dataset"
        log "Downloading $fname (hf_xet)"
        if _download_hf_xet "$hf_repo_type" "$hf_repo_id" "$hf_revision" \
                            "$hf_path_in_repo" "$dest_dir" "$fname"; then
            _drop_parts "$dest_dir" "$fname"
            return 0
        fi
        warn "hf_xet failed — retrying with aria2c"
    else
        log "Downloading $fname"
    fi

    # aria2c uses up to 16 parallel connections to a single file — typically
    # 4-16x faster than curl on multi-GB models from HF / Civitai CDNs.
    if command -v aria2c >/dev/null 2>&1; then
        local args=(
            --console-log-level=warn --summary-interval=10
            --max-tries=3 --retry-wait=5
            --max-connection-per-server=16 --split=16 --min-split-size=1M
            --file-allocation=none
            --auto-file-renaming=false --allow-overwrite=true
            --continue=true
            --dir="$dest_dir" --out=".$fname.part"
        )
        [[ -n "$auth_header" ]] && args+=(--header="$auth_header")
        if aria2c "${args[@]}" "$url" \
                && mv -f "$dest_dir/.$fname.part" "$dest_dir/$fname"; then
            return 0
        fi
        warn "aria2 failed — retrying with curl"
        # aria2 writes its pieces anywhere in the file: curl cannot resume that.
        rm -f "$dest_dir/.$fname.part" "$dest_dir/.$fname.part.aria2"
    fi
    _download_curl "$url" "$dest_dir" "$fname" "$auth_header"
}

# ----- Process config.json ---------------------------------------------------
declare -A GATED_REPOS=()
log "Provisioning from $CONFIG → $TARGET"
# Left by a download cut off with the pod.
rm -rf "$TARGET/.provision-tmp" "$SCRATCH/.provision-tmp" "$SCRATCH/downloads"
_models_elsewhere && rm -rf "$(realpath -m "$MODELS_DIR")/.provision-tmp"

# Custom nodes — accepts a string "url" OR an object {url, ref, subdir, requirements}.
# `requirements: false` is for a node that runs with what ComfyUI has, whose own list would
# change versions the others need. The marker file keeps it out of the install below, at
# this start and the next ones; arthouse leaves the same file when the chat installs such a
# node.
NO_REQUIREMENTS=".no-requirements"
mark_requirements() {  # mark_requirements <url> <true to leave them out>
    local dir="${1##*/}"; dir="${TARGET}/custom_nodes/${dir%.git}"
    [[ -d "$dir" ]] || return 0
    if [[ "$2" == "true" ]]; then : > "$dir/$NO_REQUIREMENTS"; else rm -f "$dir/$NO_REQUIREMENTS"; fi
}
NUM_NODES=$(jq -r '.nodes | length // 0' "$CONFIG")
log "Configuring ${NUM_NODES} custom node(s)..."
for ((i=0; i<NUM_NODES; i++)); do
    type=$(jq -r ".nodes[$i] | type" "$CONFIG")
    if [[ "$type" == "string" ]]; then
        url=$(jq -r ".nodes[$i]" "$CONFIG")
        clone_node "$url"
        mark_requirements "$url" false
    else
        url=$(jq -r ".nodes[$i].url"       "$CONFIG")
        ref=$(jq -r ".nodes[$i].ref // empty" "$CONFIG")
        subdir=$(jq -r ".nodes[$i].subdir // empty" "$CONFIG")
        clone_node "$url" "$ref" "$subdir"
        mark_requirements "$url" "$(jq -r ".nodes[$i].requirements == false" "$CONFIG")"
    fi
done

# Consolidated dependency install — passing all requirements.txt files to a
# single resolver invocation is dramatically faster than installing per-node.
REQ_ARGS=()
REQ_COUNT=0
for req in "${TARGET}/custom_nodes/"*/requirements.txt; do
    [[ -f "$req" ]] || continue
    if [[ -e "${req%/*}/$NO_REQUIREMENTS" ]]; then
        ok "Requirements left out: $(basename "${req%/*}")"; continue
    fi
    REQ_ARGS+=(-r "$req")
    REQ_COUNT=$((REQ_COUNT + 1))
done
if (( REQ_COUNT > 0 )); then
    log "Installing custom-node dependencies (${REQ_COUNT} requirements files, single pass via ${PIP_INSTALL[0]})"
    "${PIP_INSTALL[@]}" "${REQ_ARGS[@]}" \
        || warn "Some custom-node dependencies failed to install (see log above)"
fi

# Models (array of objects {category|path, url, filename?})
NUM_MODELS=$(jq -r '.models | length // 0' "$CONFIG")
log "Configuring ${NUM_MODELS} model(s)..."
for ((i=0; i<NUM_MODELS; i++)); do
    cat=$(jq -r ".models[$i].category // empty" "$CONFIG")
    p=$(jq  -r ".models[$i].path     // empty" "$CONFIG")
    url=$(jq -r ".models[$i].url"               "$CONFIG")
    fn=$(jq  -r ".models[$i].filename // empty" "$CONFIG")

    if [[ -n "$p" ]]; then
        if [[ "$p" == /* ]]; then dest="$p"; else dest="${TARGET}/${p}"; fi
    elif [[ -n "$cat" ]]; then
        dest="${TARGET}/models/${cat}"
    else
        warn "models[$i] has neither 'path' nor 'category' — skipping"; continue
    fi
    download_model "$url" "$dest" "$fn"
done

# Workflows (array of objects {url, filename?}) → $TARGET/user/default/workflows/
NUM_WF=$(jq -r '.workflows | length // 0' "$CONFIG")
if (( NUM_WF > 0 )); then
    log "Configuring ${NUM_WF} workflow(s)..."
    WF_DIR="${TARGET}/user/default/workflows"
    mkdir -p "$WF_DIR"
    for ((i=0; i<NUM_WF; i++)); do
        url=$(jq -r ".workflows[$i].url"               "$CONFIG")
        fn=$(jq  -r ".workflows[$i].filename // empty" "$CONFIG")
        download_model "$url" "$WF_DIR" "$fn"
    done
fi

if (( ${#GATED_REPOS[@]} > 0 )); then
    for repo in "${!GATED_REPOS[@]}"; do
        err "Files from https://huggingface.co/$repo were not downloaded: open that page signed in with the Hugging Face account of HF_TOKEN and accept its terms (set HF_TOKEN if it is empty; a fine-grained token also needs read access to public gated repositories), then restart the pod (or build the image again)."
    done
    warn "Provisioning finished without the files above."
else
    ok "Provisioning complete."
fi
