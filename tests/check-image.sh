#!/bin/bash
# Starts an image on the CPU with arthouse's custom nodes and no model, and checks that
# arthouse's workflows still fit its ComfyUI.
#   tests/check-image.sh <image> <arthouse checkout>
# Needs docker, jq and uv. No GPU.
set -euo pipefail

IMAGE="${1:?usage: check-image.sh <image> <arthouse checkout>}"
ARTHOUSE="$(cd "${2:?usage: check-image.sh <image> <arthouse checkout>}" && pwd)"
NAME="comfyui-check-$$"
WORK="$(mktemp -d)"
LOG="$WORK/boot.log"

finish() {
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}
trap finish EXIT
fail() {
    echo "FAIL $*" >&2
    docker logs "$NAME" >"$LOG" 2>&1 || true
    tail -n 80 "$LOG" >&2
    exit 1
}

# A start that stops early says why in the container's log.
said=0
for _ in 1 2 3 4 5; do
    docker run --name "$NAME" -e COMFYUI_AUTH_MODE=x ${DOCKER_ARGS:-} "$IMAGE" --cpu >"$LOG" 2>&1 \
        && fail "it started with COMFYUI_AUTH_MODE=x"
    # Read whole first: with pipefail, grep -q would end docker logs early.
    said_now="$(docker logs "$NAME" 2>&1)" \
        || { cat "$LOG" >&2; echo "FAIL docker could not create the container" >&2; exit 1; }
    [[ "$said_now" == *"COMFYUI_AUTH_MODE must be"* ]] && said=$((said + 1))
    docker rm "$NAME" >/dev/null
done
(( said == 5 )) || { echo "FAIL the reason of a failed start was in the log $said times in 5" >&2; exit 1; }
echo "A failed start says why"

# The nodes of every package, none of their models.
jq -s '{schemaVersion: 1, nodes: (map(.nodes // []) | add | unique),
        models: [], workflows: []}' "$ARTHOUSE"/models/*/comfyforge.json > "$WORK/config.json"
jq -e '.nodes | length == (unique_by([.url, .subdir]) | length)' "$WORK/config.json" >/dev/null \
    || { echo "FAIL two packages pin different versions of one custom node" >&2; exit 1; }
echo "Custom nodes: $(jq '.nodes | length' "$WORK/config.json")"

# DOCKER_ARGS: more arguments for docker, such as the ones a proxy needs.
docker create --name "$NAME" -p 127.0.0.1::8188 \
    -e COMFYUI_AUTH_MODE=off -e COMFY_MIN_CONTAINER_DISK_GB=5 \
    ${DOCKER_ARGS:-} "$IMAGE" --cpu >/dev/null
docker cp "$WORK/config.json" "$NAME:/workspace/config.json"
docker start "$NAME" >/dev/null
URL="http://$(docker port "$NAME" 8188/tcp | head -1)"

echo "Waiting for ComfyUI (it installs the nodes first)"
for _ in $(seq 1 300); do
    [[ "$(docker inspect -f '{{.State.Running}}' "$NAME")" == true ]] || fail "the container stopped"
    curl -fsS -o /dev/null "$URL/system_stats" 2>/dev/null && break
    sleep 3
done
curl -fsS -o /dev/null "$URL/system_stats" || fail "ComfyUI did not answer in 15 minutes"

# The boot goes on without a node that could not be fetched, installed or loaded.
docker logs "$NAME" >"$LOG" 2>&1
if grep -E "Clone failed|checkout '.*' failed|invalid subdir|not found in .* \(skip\)|dependencies failed to install|IMPORT FAILED" "$LOG"; then
    fail "a custom node is missing from this ComfyUI (see above)"
fi

uv run --project "$ARTHOUSE" --frozen python "$ARTHOUSE/scripts/check_comfyui.py" "$URL" \
    || fail "arthouse does not fit this ComfyUI (see above the boot log)"

# When ComfyUI ends, the container ends soon after: nothing left behind holds its log.
docker exec "$NAME" sh -c 'kill -KILL "$(cat /run/comfyui.pid)"' || true   # it may end first
for _ in $(seq 1 6); do
    [[ "$(docker inspect -f '{{.State.Running}}' "$NAME")" == true ]] || break
    sleep 0.5
done
[[ "$(docker inspect -f '{{.State.Running}}' "$NAME")" == false ]] \
    || fail "the container was still running 3 seconds after ComfyUI ended: something holds its log (log.sh)"
echo "The container ends with ComfyUI"
