# shellcheck shell=bash
# =============================================================================
#  comfy-storage — where the models and the data live. Sourced, not run: by
#  entrypoint.sh, or before it by an image built on this one, ahead of any write.
#
#  Models are a cache: everything in the models folder comes back from config.json
#  at the next boot. The data (chats, gallery, outputs, workflows, tokens, nodes,
#  apps) needs a real POSIX disk. So the models may live somewhere else:
#
#    MODELS_DIR         Where the models are (default: $WORKSPACE/models). When it is
#                       another folder, $WORKSPACE/models becomes a link to it, so
#                       ComfyUI, provisioning and the rest keep using that path.
#    STORAGE_MODE       auto (default) or manual. auto, on a Runpod pod and only there,
#                       finds a global volume and puts the models on it:
#                         - a global volume beside /workspace (with a network volume
#                           or the volume disk at /workspace): models on the global
#                           volume, data on /workspace;
#                         - a global volume at /workspace, alone: models on it, data
#                           on the container's disk, which is lost when the pod stops
#                           (a warning says so; COMFY_STORAGE_NOTE=ephemeral-data,
#                           also set on a Runpod pod with no volume at /workspace).
#                       manual uses MODELS_DIR and WORKSPACE as given.
#    COMFY_SCRATCH_DIR  The container's disk, for downloads that go to an object store,
#                       and for files an image built on this one keeps out of it
#                       (default /var/tmp/comfy-scratch).
#
#  A global volume is object storage behind a mount: no hard links, file locks,
#  permission bits or atomic rename. It is told apart from a network volume or the
#  volume disk (POSIX) by a hard link that fails there.
#
#  Exports WORKSPACE, MODELS_DIR, COMFY_MODELS_OBJECT_STORE (1 or empty),
#  COMFY_SCRATCH_DIR, COMFY_STORAGE_NOTE and COMFY_STORAGE_SETTLED.
# =============================================================================

# Always defined, also when an earlier run settled them (scripts here run with set -u).
: "${WORKSPACE:=/workspace}" "${COMFY_MODELS_OBJECT_STORE:=}" "${COMFY_STORAGE_NOTE:=}"
: "${COMFY_SCRATCH_DIR:=/var/tmp/comfy-scratch}" "${MODELS_DIR:=$WORKSPACE/models}"

if [[ -z "${COMFY_STORAGE_SETTLED:-}" ]]; then

_storage_say() { echo -e "\e[36m[storage]\e[0m $*"; }

# The mount points and their types, from /proc/mounts (COMFY_STORAGE_MOUNTS for tests).
_storage_mount_type() {  # _storage_mount_type <dir>: its type if it is a mount point
    awk -v d="$1" '$2 == d { t = $3 } END { if (t != "") print t }' \
        "${COMFY_STORAGE_MOUNTS:-/proc/mounts}" 2>/dev/null
}

# True when <dir> is a mount point that keeps neither hard links nor permission bits:
# both are what Runpod's documentation says a global volume lacks. The mount's type is
# not trusted: Runpod's network volumes are FUSE mounts too.
_storage_is_object_store() {
    local dir="$1" probe linked=1 mode
    [[ -n "$(_storage_mount_type "$dir")" ]] || return 1
    probe="$dir/.comfy-storage-probe.$$"
    : > "$probe" 2>/dev/null || return 1
    ln "$probe" "$probe.link" 2>/dev/null && linked=0
    chmod 600 "$probe" 2>/dev/null
    mode=$(stat -c %a "$probe" 2>/dev/null)
    rm -f "$probe" "$probe.link"
    (( linked != 0 )) && [[ "$mode" != 600 ]]
}

# True when <dir> takes a hard link (a POSIX disk), for a MODELS_DIR given by hand.
_storage_takes_links() {
    local probe="$1/.comfy-storage-probe.$$" rc=1
    : > "$probe" 2>/dev/null || return 0   # cannot tell: treat as POSIX
    ln "$probe" "$probe.link" 2>/dev/null && rc=0
    rm -f "$probe" "$probe.link"
    return $rc
}

_storage_mode="${STORAGE_MODE:-auto}"
# MODELS_DIR as the environment gave it (the default above is not a choice).
_storage_models=""
[[ "$MODELS_DIR" != "$WORKSPACE/models" ]] && _storage_models="$MODELS_DIR"
COMFY_MODELS_OBJECT_STORE=""
COMFY_STORAGE_NOTE=""

case "$_storage_mode" in
    auto|manual) ;;
    *) _storage_say "STORAGE_MODE='$_storage_mode' is not auto or manual: using auto."
       _storage_mode=auto ;;
esac

if [[ "$_storage_mode" == auto && -z "$_storage_models" && -n "${RUNPOD_POD_ID:-}" ]]; then
    if _storage_is_object_store "$WORKSPACE"; then
        _storage_models="$WORKSPACE/models"
        COMFY_MODELS_OBJECT_STORE=1
        COMFY_STORAGE_NOTE=ephemeral-data
        mkdir -p /var/lib/comfy-data
        # A config.json someone put on the volume by hand still counts.
        [[ -f "$WORKSPACE/config.json" && ! -e /var/lib/comfy-data/config.json ]] \
            && cp "$WORKSPACE/config.json" /var/lib/comfy-data/config.json
        WORKSPACE=/var/lib/comfy-data
    else
        # Not by name: Runpod moves the paths when one of them is edited.
        while read -r _storage_mp; do
            [[ "$_storage_mp" == "$WORKSPACE" ]] && continue
            if _storage_is_object_store "$_storage_mp"; then
                _storage_models="$_storage_mp/models"
                COMFY_MODELS_OBJECT_STORE=1
                break
            fi
        done < <(awk '$2 ~ /^\/workspace-/ || $3 ~ /^fuse/ { print $2 }' \
                     "${COMFY_STORAGE_MOUNTS:-/proc/mounts}" 2>/dev/null | sort -u)
    fi
    # No volume at /workspace (no volume at all, or a global volume the API mounted
    # at /workspace-global): the data is on the container's disk, lost at stop.
    # The deepest mount holding WORKSPACE, other than / (a subfolder of a volume, a
    # trailing slash or a link still count as on that volume).
    _storage_holder=$(awk -v d="$(realpath -m "$WORKSPACE")" \
        '$2 != "/" && (d == $2 || index(d "/", $2 "/") == 1) && length($2) > length(m) { m = $2 }
         END { print m }' "${COMFY_STORAGE_MOUNTS:-/proc/mounts}" 2>/dev/null)
    if [[ -z "$COMFY_STORAGE_NOTE" && -z "$_storage_holder" ]]; then
        COMFY_STORAGE_NOTE=ephemeral-data
    fi
    # A global volume whose path was edited at deploy moves the network volume to
    # /workspace-2, and /workspace is then the container's disk.
    if [[ -z "$(_storage_mount_type "$WORKSPACE")" && -n "$(_storage_mount_type /workspace-2)" \
          && "$WORKSPACE" == /workspace ]]; then
        _storage_say "/workspace is not a volume, /workspace-2 is: data written to /workspace is"
        _storage_say "lost when the pod stops. Deploy again with the default mount paths, or set"
        _storage_say "WORKSPACE=/workspace-2."
    fi
fi

mkdir -p "$WORKSPACE" 2>/dev/null || true
_storage_link="$WORKSPACE/models"
# Compared as paths, not as text (a trailing slash, a "..").
if [[ -n "$_storage_models" ]]; then
    _storage_models=$(realpath -m "$_storage_models")
    _storage_real_link=$(realpath -m "$WORKSPACE")/models
    if [[ "$_storage_models" == "$_storage_real_link" ]]; then
        _storage_models=""
    elif [[ "$_storage_models/" == "$_storage_real_link/"* ]]; then
        _storage_say "MODELS_DIR=$_storage_models is inside $_storage_link: not used."
        _storage_models=""
    fi
fi

if [[ -n "$_storage_models" && "$_storage_models" != "$_storage_link" ]]; then
    if ! mkdir -p "$_storage_models" 2>/dev/null; then
        _storage_say "Cannot create MODELS_DIR=$_storage_models: models stay in $_storage_link."
        _storage_models=""; COMFY_MODELS_OBJECT_STORE=""
    elif [[ -z "$COMFY_MODELS_OBJECT_STORE" ]] && ! _storage_takes_links "$_storage_models"; then
        COMFY_MODELS_OBJECT_STORE=1
    fi
fi

if [[ -n "$_storage_models" && "$_storage_models" != "$_storage_link" ]]; then
    if [[ -L "$_storage_link" ]]; then
        [[ "$(readlink "$_storage_link")" == "$_storage_models" ]] \
            || ln -sfn "$_storage_models" "$_storage_link"
    elif [[ -d "$_storage_link" ]]; then
        # Folders without a single file (a fresh volume's empty kinds) go; files never.
        find "$_storage_link" -depth -type d -empty -delete 2>/dev/null
        if [[ -e "$_storage_link" ]]; then
            _storage_say "$_storage_link already holds models: they stay in use there, and"
            _storage_say "$_storage_models is not used. To move them, run once:"
            _storage_say "  rsync -a $_storage_link/ $_storage_models/ && rm -rf $_storage_link"
            _storage_say "and start the pod again."
            _storage_models=""; COMFY_MODELS_OBJECT_STORE=""
        else
            ln -s "$_storage_models" "$_storage_link"
        fi
    elif [[ -e "$_storage_link" ]]; then
        _storage_say "$_storage_link is a file, not a folder: models stay where they were."
        _storage_models=""; COMFY_MODELS_OBJECT_STORE=""
    else
        ln -s "$_storage_models" "$_storage_link"
    fi
fi

# No other place for the models this time (the global volume is not attached, or
# MODELS_DIR was dropped): a link left by an earlier pod gives way to a real folder,
# and the models are downloaded into it.
if [[ -z "$_storage_models" && -L "$_storage_link" ]]; then
    _storage_say "$_storage_link linked to $(readlink "$_storage_link"), which this pod does not"
    _storage_say "use: models go to a folder on this volume again."
    rm -f "$_storage_link"
    mkdir -p "$_storage_link"
fi

MODELS_DIR="${_storage_models:-$_storage_link}"
[[ -n "$COMFY_MODELS_OBJECT_STORE" ]] && mkdir -p "$COMFY_SCRATCH_DIR"

if [[ "$MODELS_DIR" != "$_storage_link" ]]; then
    _storage_say "models: $MODELS_DIR${COMFY_MODELS_OBJECT_STORE:+ (object store: downloads go through $COMFY_SCRATCH_DIR)}"
fi
_storage_say "data: $WORKSPACE"
if [[ "$COMFY_STORAGE_NOTE" == ephemeral-data ]]; then
    _storage_say "============================================================"
    _storage_say " This pod has no volume for its data: chats, gallery, outputs"
    _storage_say " and settings are on the container's disk and are LOST when the"
    _storage_say " pod stops. To keep them, add a network volume at /workspace"
    _storage_say " when deploying (a global volume then moves to /workspace-global"
    _storage_say " and keeps the models)."
    _storage_say "============================================================"
fi

export WORKSPACE MODELS_DIR COMFY_MODELS_OBJECT_STORE COMFY_SCRATCH_DIR COMFY_STORAGE_NOTE
export COMFY_STORAGE_SETTLED=1
unset _storage_mode _storage_models _storage_link _storage_real_link _storage_mp _storage_holder
unset -f _storage_say _storage_mount_type _storage_is_object_store _storage_takes_links

fi
