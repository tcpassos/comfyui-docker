# shellcheck shell=bash
# =============================================================================
#  comfy-config — which config.json this start uses, left at $WORKSPACE/config.json.
#  Sourced, not run: by entrypoint.sh, or before it by an image built on this one that
#  reads settings of its own there. The first of them settles it for this start. Source comfy-storage
#  before it (WORKSPACE). Returns 1 when there is no config.
#
#  In this order:
#    1. CONFIG_URL (env)          downloaded on every start; it replaces the volume's copy
#                                 when they differ, so edits made by hand to that copy are
#                                 lost while CONFIG_URL is set. When the download fails
#                                 (an expired link), the volume's copy stays in use.
#    2. $WORKSPACE/config.json    already on the volume
#    3. /opt/baked-config.json    built into the image (Dockerfile.bake)
#  There is no silent fallback: without any of them the caller stops the start, so the
#  user gets an error to act on instead of a half-working UI.
# =============================================================================

_config_say() { echo -e "\e[36m[config]\e[0m $*"; }

_config_settle() {
    local config="$WORKSPACE/config.json" baked="${COMFY_BAKED_CONFIG:-/opt/baked-config.json}" tmp

    # Runpod sometimes ships with broken DNS.
    if ! getent hosts huggingface.co >/dev/null 2>&1; then
        _config_say "DNS cannot resolve huggingface.co: applying 8.8.8.8/1.1.1.1"
        echo -e "nameserver 8.8.8.8\nnameserver 1.1.1.1" > /etc/resolv.conf
    fi

    if [[ -n "${CONFIG_URL:-}" ]]; then
        tmp="$(mktemp)"
        _config_say "fetching the config from \$CONFIG_URL"
        if ! curl --fail --silent --show-error --location --retry 3 --retry-delay 5 -o "$tmp" "$CONFIG_URL"; then
            rm -f "$tmp"
            _config_say "could not download CONFIG_URL: $CONFIG_URL"
            [[ -f "$config" ]] || return 1
            _config_say "keeping $config from an earlier start"
        elif [[ -f "$config" ]] && cmp -s "$tmp" "$config"; then
            _config_say "the config has not changed since the last start"
            rm -f "$tmp"
        else
            mv "$tmp" "$config"
            _config_say "wrote $config from \$CONFIG_URL"
        fi
    elif [[ ! -f "$config" ]]; then
        if [[ ! -f "$baked" ]]; then
            _config_say "no config.json available. Set CONFIG_URL, mount a config.json into"
            _config_say "$config, or use an image built with ComfyForge / Dockerfile.bake."
            return 1
        fi
        _config_say "using the config built into the image ($baked)"
        cp "$baked" "$config"
    fi
}

if [[ -z "${COMFY_CONFIG_SETTLED:-}" ]]; then
    _config_settle || return 1
    export COMFY_CONFIG_SETTLED=1
fi
