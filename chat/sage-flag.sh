# Sourced by the base entrypoint right before it starts ComfyUI (see the Dockerfile).
# Adds --use-sage-attention when the import ComfyUI makes for it works; without the
# package the flag would stop ComfyUI at start.
if python3 -c "from sageattention import sageattn" 2>/dev/null; then
    set -- "$@" --use-sage-attention
    echo "[arthouse-stack] SageAttention is installed: ComfyUI starts with it"
else
    echo "[arthouse-stack] SageAttention is not installed: ComfyUI starts without it"
fi
