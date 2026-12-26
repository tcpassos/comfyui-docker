# shellcheck shell=bash
# =============================================================================
#  comfy-address — the address people reach this container's ports at. Sourced, not
#  run: by entrypoint.sh, and by an image built on this one that has a port of its own.
#
#  comfy_public_url <port>   prints it, without a slash at the end, or nothing and
#                            returns 1 when only the person knows it:
#    1. Runpod   the pod's HTTPS proxy.
#    2. Vast.ai  http://<public ip>:<external port>. Vast maps the port straight to the
#                machine, and says both in the environment when it creates the instance.
#                The IP lasts as long as the instance where the host has a static one.
# =============================================================================

comfy_public_url() {
    local external="VAST_TCP_PORT_$1"
    if [[ -n "${RUNPOD_POD_ID:-}" ]]; then
        printf 'https://%s-%s.proxy.runpod.net\n' "$RUNPOD_POD_ID" "$1"
    elif [[ -n "${PUBLIC_IPADDR:-}" && -n "${!external:-}" ]]; then
        printf 'http://%s:%s\n' "$PUBLIC_IPADDR" "${!external}"
    else
        return 1
    fi
}
