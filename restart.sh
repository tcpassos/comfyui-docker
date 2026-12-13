#!/bin/bash
# ============================================================================
#  comfy-restart: start ComfyUI again without restarting the container.
#  For after a custom node was installed while ComfyUI runs: it loads only at
#  start. comfy-entrypoint sees the flag and starts ComfyUI with the same
#  arguments. Whatever ComfyUI is running is lost: the caller checks first.
# ============================================================================
set -uo pipefail
PIDFILE=/run/comfyui.pid
FLAG=/run/comfyui.restart

pid=$(cat "$PIDFILE" 2>/dev/null || true)
if [[ -z "$pid" ]] || ! kill -0 "$pid" 2>/dev/null; then
    echo "comfy-restart: ComfyUI is not running under comfy-entrypoint" >&2
    exit 1
fi
touch "$FLAG"
kill -TERM "$pid"
