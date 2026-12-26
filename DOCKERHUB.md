# tcpassos/comfyui-cloud

Pre-baked **ComfyUI** image for **RunPod** and **Vast.ai** with fast cold start.
Custom nodes and models are declared in a `config.json` and downloaded on first boot — the workflow lives in the volume, not the image.

## Available tags

| Tag       | Base image                                            | torch          | CUDA  | Min NVIDIA driver | When to pick                                                                                  |
|-----------|-------------------------------------------------------|----------------|-------|-------------------|-----------------------------------------------------------------------------------------------|
| `latest`  | `pytorch/pytorch:2.12.0-cuda13.0-cudnn9-runtime`      | 2.12.0+cu130   | 13.0  | R580+             | Default. Blackwell (RTX 5090, B200) and any pod whose host advertises CUDA ≥ 13.              |
| `cu130`   | *(alias for `latest`, same image ID)*                 | 2.12.0+cu130   | 13.0  | R580+             | Explicit pin when you want CUDA 13 but don't want to follow a moving `latest`.                |
| `cu128`   | `pytorch/pytorch:2.11.0-cuda12.8-cudnn9-runtime`      | 2.11.0+cu128   | 12.8  | 525.60.13+        | **Retired, frozen since May 2026** (old ComfyUI, not rebuilt). Kept only for existing pins. On an older-driver host, deploy another pod filtered by CUDA ≥ 13.0. |

Both maintained tags (`latest`, `cu130`) ship the same entrypoint, nginx setup, custom-node provisioning and pre-flight GPU check. SageAttention 2.2.0 wheels are pulled at boot from [`tcpassos/sage-wheels-linux`](https://github.com/tcpassos/sage-wheels-linux).

- **Image size**: ~7.2 GB
- **ComfyUI**: the release named by `COMFYUI_VERSION` in the [Dockerfile](https://github.com/tcpassos/comfyui-docker/blob/master/Dockerfile) (overridable via `--build-arg COMFYUI_VERSION=`)
- **Boot stack**: [`uv`](https://github.com/astral-sh/uv) for pip, `hf-xet` (HuggingFace) + `aria2c` for parallel downloads, shallow clones
- **Pre-flight GPU check**: aborts in <1s if the host's NVIDIA driver is too old for the image's CUDA runtime (no more 40-min boots ending in `torch.cuda` errors)
- **SageAttention 2.x**: resolved at boot — prebuilt wheel matching your GPU's SM is pulled from [`tcpassos/sage-wheels-linux`](https://github.com/tcpassos/sage-wheels-linux), cached on the volume

---

## Quick start

Generate a `config.json` at **[comfyforge.app](https://comfyforge.app)** (import a workflow → publish → copy the URL), then point the container at it via `CONFIG_URL`. Without `CONFIG_URL` the container stops at boot, unless `/workspace/config.json` already exists or the image was baked with a config.

### RunPod

| Field | Value |
|---|---|
| Container Image | `tcpassos/comfyui-cloud:latest` |
| Container Disk | **20–25 GB** (image + pip caches) |
| Volume Disk | **40–100 GB** (models live here) |
| Volume Mount Path | `/workspace` |
| Expose HTTP Ports | `8188` |

### Vast.ai

| Field | Value |
|---|---|
| Image Path:Tag | `tcpassos/comfyui-cloud:latest` |
| Launch Mode | Docker ENTRYPOINT |
| Docker Options | `-p 8188:8188 -p 22:22 -e CONFIG_URL="" -e OPEN_BUTTON_PORT=8188 -e OPEN_BUTTON_TOKEN=1` |
| Disk Space | **100 GB**, or what your setup needs: one disk holds the nodes' packages, the models and the outputs, and it cannot be changed later |

Or use the ready-made template: [ComfyUI One-Click Deploy](https://cloud.vast.ai/?ref_id=548627&creator_id=548627&name=ComfyUI%20One-Click%20Deploy). Keep `HF_TOKEN` and `CIVITAI_TOKEN` in your [Vast account settings](https://cloud.vast.ai/account/), not in a template.

> The image (CUDA 13) needs NVIDIA driver **≥ R580**. On RunPod / Vast.ai, filter offers by **CUDA Version ≥ 13.0**. The image's pre-flight aborts in <1s with `error 804: forward compatibility was attempted on non supported HW` if the driver is too old: deploy another pod.

---

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `CONFIG_URL` | *(unset)* | Public URL of a `config.json`. Required unless `/workspace/config.json` already exists or the image was baked with a config. |
| `HF_TOKEN` | — | Hugging Face token. Required for gated models (FLUX.1, LTX-2.5, etc.), whose terms its account must accept on the model's page first. |
| `CIVITAI_TOKEN` | — | Civitai API token. Required for Civitai models. |
| `COMFY_MIN_CONTAINER_DISK_GB` | `15` | The boot stops when the container's disk has less than this free. |
| `INSTALL_SAGE` | `true` | Install SageAttention 2.x at boot. |
| `COMFY_SAGE_ATTENTION` | `off` | `auto` starts ComfyUI with `--use-sage-attention` when SageAttention works on this GPU. |
| `SAGE_PREBUILT` | `true` | Try a prebuilt wheel matching your GPU's SM before any source build. |
| `SAGE_PREBUILT_REPO` | `tcpassos/sage-wheels-linux` | GitHub repo for prebuilt Sage wheels. |
| `SAGE_PREBUILT_TAG` | _(empty)_ | Pin one release tag (rollback). Empty = newest release matching torch/CUDA/Python. |
| `SAGE_BUILD_JOBS` | `4` | `MAX_JOBS` for the fallback source build (lower it on small instances). |
| `UPDATE_NODES` | `false` | `git pull` unpinned custom nodes on every boot. |
| `COMFYUI_PORT` | `8188` | ComfyUI / nginx port. |
| `COMFYUI_TOKEN` | generated | The token ComfyUI's port asks for (at least 20 characters of `A-Z a-z 0-9 _ -`; use a secret). Empty: generated on first boot and kept in `/workspace/.comfyui-token`. |
| `COMFYUI_LOGIN_PASSWORD` | — | A password of your own for ComfyUI's sign-in page, any characters, when no token is set. Use a secret. |
| `COMFYUI_LOGIN_HINT` | — | What the sign-in page tells people to type, in your own words. Anyone with the address reads it. |
| `COMFYUI_AUTH_MODE` | `token` | `off` drops the token: whoever has the address can use ComfyUI and run code on the pod. |
| `OPEN_BUTTON_PORT` | — | *(Vast.ai)* Sets the blue **Open** button target. |
| `OPEN_BUTTON_TOKEN` | — | *(Vast.ai)* Set it to `1` in the template: Vast generates the token its Open button carries, and the image uses it as ComfyUI's token when `COMFYUI_TOKEN` is not set. |
| `GH_TOKEN` | — | Optional — raises GitHub API rate limit when querying Sage releases. |

### Access

ComfyUI's port asks for a token: ComfyUI runs code for whoever reaches it. Open the link the pod prints in its log (`ComfyUI: open https://…/?token=…`) once and the browser remembers it (on Vast.ai, the **Open** button signs you in); scripts send `Authorization: Bearer <token>`. `/healthz` answers without it.

---

## Layout

| Item | Location | Persistent? |
|---|---|---|
| ComfyUI, Python, torch, uv, aria2 | `/opt/ComfyUI` (image) | No |
| Custom nodes | `/workspace/custom_nodes` | Yes (volume) |
| Models | `/workspace/models/<category>` (a link to `MODELS_DIR` when set, or to a RunPod global volume found on its own) | Yes |
| Outputs, ComfyUI user configs | `/workspace/output`, `/workspace/user` | Yes |
| SageAttention wheel cache | `/workspace/cache/sage_wheels` | Yes |
| `config.json` (nodes + models) | `/workspace/config.json` | Yes |

---

## First boot (5–15 min)

1. Resolve `config.json` (from `CONFIG_URL`, the volume or the image).
2. Clone custom nodes declared in `nodes[]`.
3. `uv pip install -r` all node requirements in a single resolver pass.
4. Download models in `models[]` with `aria2c` (up to 16 connections/file, falls back to `curl`).
5. Install SageAttention (prebuilt → cache → source → PyPI fallback).
6. Start ComfyUI behind nginx on port `8188`, and print ComfyUI's link with its token in the container log.

Subsequent boots are ~30 s: nodes and models are already on the volume.

---

## Smoke test

```bash
docker run --rm --entrypoint python3 tcpassos/comfyui-cloud:latest \
  -c "import torch, torchvision, torchaudio; print(torch.__version__, torch.version.cuda)"
# 2.12.0+cu130 13.0
```

---

## Links

- **Config generator**: [comfyforge.app](https://comfyforge.app)
- **Prebuilt Sage wheels**: [github.com/tcpassos/sage-wheels-linux](https://github.com/tcpassos/sage-wheels-linux)
- **Source / full docs**: [github.com/tcpassos/comfyui-docker](https://github.com/tcpassos/comfyui-docker)
