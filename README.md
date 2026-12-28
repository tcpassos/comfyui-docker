# ComfyUI cloud Docker image

Pre-baked Docker image to run ComfyUI on **RunPod** and **Vast.ai** with fast cold start.
Everything heavy ships in the image; what changes per workflow lives in `/workspace/config.json`.

> Need a `config.json` quickly? Use [**ComfyForge**](https://comfyforge.app) (web app + CLI: `npx comfyforge`) to drop a workflow and get a ready-to-deploy config, or bake your nodes + models into a custom image on top of this one.

## Available tags

| Tag                                 | Base image                                            | torch          | CUDA  | Min NVIDIA driver | Paired Sage release                  | When to pick                                                                                  |
|-------------------------------------|-------------------------------------------------------|----------------|-------|-------------------|--------------------------------------|-----------------------------------------------------------------------------------------------|
| `tcpassos/comfyui-cloud:latest`     | `pytorch/pytorch:2.12.0-cuda13.0-cudnn9-runtime`      | 2.12.0+cu130   | 13.0  | R580+             | `sage-2.2.0-eed55af-torch-2.12.0-cu130-py312` | Default for **deploy** (runtime provisioning via `CONFIG_URL`). Blackwell (RTX 5090, B200) and any pod whose host advertises CUDA ≥ 13. |
| `tcpassos/comfyui-cloud:bake-v1`    | *(re-tagged from `latest` at release time, can lag behind it; pinned bake contract)* | 2.12.0+cu130 | 13.0  | R580+             | `sage-2.2.0-eed55af-torch-2.12.0-cu130-py312` | Stable `FROM` base for **bake** (ComfyForge `--base`). Pin `v1` so a future `bake-v2` breaking change won't rebuild your bake'd image differently. |
| `tcpassos/comfyui-cloud:cu130`      | `pytorch/pytorch:2.12.0-cuda13.0-cudnn9-runtime`      | 2.12.0+cu130   | 13.0  | R580+             | `sage-2.2.0-eed55af-torch-2.12.0-cu130-py312` | Explicit CUDA 13 pin. Re-tagged from `:latest` at each release, but not guaranteed to track every `:latest` push. |
| `tcpassos/comfyui-cloud:cu128`      | `pytorch/pytorch:2.11.0-cuda12.8-cudnn9-runtime`      | 2.11.0+cu128   | 12.8  | 525.60.13+        | `sage-2.2.0-torch-2.11.0-cu128-py312` | **Retired, frozen since May 2026** (ComfyUI v0.21.1, not rebuilt). Kept only so existing pins keep working; Anima models produce noise on it. On an older-driver host, deploy another pod filtered by CUDA ≥ 13.0. |

Each release is also published under its version (`tcpassos/comfyui-cloud:0.28.1`), which never moves: the one to use for [an image built on top of this one](#building-an-image-on-top-of-this-one).

All maintained tags (`latest`, `cu130`, `bake-v1`) are built from the same Dockerfile on the CUDA 13 base, with the same entrypoint, nginx setup, custom-node provisioning and pre-flight GPU check; they differ only in when they were last re-tagged (`bake-v1` pins the bake contract version). The entrypoint queries [`tcpassos/sage-wheels-linux`](https://github.com/tcpassos/sage-wheels-linux) at boot and pulls the wheel whose `torch-X-cuY-pyZ` tag matches the running container and whose SM matches the detected GPU.

The Sage compatibility matrix lives at [tcpassos/sage-wheels-linux](https://github.com/tcpassos/sage-wheels-linux#supported-matrix).

A second image, `tcpassos/comfyui-cloud-chat`, is this one plus a chat that draws on the same ComfyUI (Open WebUI and a local LLM). It is built in [arthouse-chat](https://github.com/tcpassos/arthouse-chat) and does not change anything described here. A third, `tcpassos/arthouse-chat`, is only that chat, for your own computer, with ComfyUI there too or on a pod: see [its page](https://github.com/tcpassos/arthouse-chat/tree/main/lite).

## Layout

| Item | Location | Persistent? |
|---|---|---|
| ComfyUI, Python, torch, uv, aria2, ffmpeg | `/opt/ComfyUI` (in the image) | No (ships with the image) |
| Custom nodes | `/workspace/custom_nodes` | Yes (volume) |
| Models | `/workspace/models/<category>` | Yes (volume) |
| Workflows, outputs, ComfyUI configs | `/workspace/user`, `/workspace/output` | Yes (volume) |
| SageAttention wheel cache | `/workspace/cache/sage_wheels` | Yes (volume) |
| List of nodes + models to download | `/workspace/config.json` | Yes (volume) |

## Storage: models and data

Models are a cache: everything in the models folder comes back from `config.json` at the next boot, except a model deleted for another one: `.replaced.json` in that folder (`{"<folder>/<file>": "<folder>/<other file>"}`, written by arthouse when the chat deletes a model) names files that are not downloaded while the other file is there. Everything else under `/workspace` (outputs, workflows, nodes, tokens, the chat's data) needs a regular disk. So the models may live somewhere else, and `/workspace/models` becomes a link to that folder:

| Setup | Models | Data | Notes |
|---|---|---|---|
| One volume at `/workspace` (RunPod network volume or volume disk, Vast.ai disk, a local folder) | `/workspace/models` | `/workspace` | As before. Nothing to set. |
| RunPod global volume + a network volume (or the volume disk) | the global volume (`/workspace-global/models`) | `/workspace` | Found on its own. The global volume mounts in any data center and its first 100 GB are free; the small volume for the data stays in one data center. |
| RunPod global volume alone | the global volume, at `/workspace/models` | the container's disk | Found on its own, with a warning: chats, outputs and settings are **lost when the pod stops**. Add a network volume to keep them. |
| No volume (or, through RunPod's API, a global volume alone, which it mounts at `/workspace-global`) | the container's disk (or the global volume) | the container's disk | Models are downloaded at each start unless they are on a global volume. On RunPod, the same warning says the data is lost when the pod stops. |
| Docker on your own computer | any folder, with `MODELS_DIR` | the folder mounted at `/workspace` | e.g. `-v D:\models:/models -e MODELS_DIR=/models -v comfy-data:/workspace` |

| Variable | Default | |
|---|---|---|
| `MODELS_DIR` | `$WORKSPACE/models` | Where the models are. Another folder: `$WORKSPACE/models` links to it, so ComfyUI, provisioning and the chat keep using that path. If `$WORKSPACE/models` already holds files, they stay in use and the log says how to move them (`rsync -a /workspace/models/ <new folder>/`). |
| `STORAGE_MODE` | `auto` | `auto` looks for a RunPod global volume, on RunPod pods only. `manual` uses `MODELS_DIR` and `WORKSPACE` as given. |
| `COMFY_SCRATCH_DIR` | `/var/tmp/comfy-scratch` | On the container's disk. Models bound for a global volume are downloaded here whole, then copied over: an object store takes a file written once, front to back. The chat's LLM is the exception: it stays here (`llm/`) and never goes to the global volume. The container disk needs room for that LLM, the largest model file and the copy below. |
| `COMFY_MODEL_CACHE` | `auto` | `auto` (on when the models are on a global volume), `on` or `off`. Keeps a copy of the models on the container's disk, which ComfyUI reads first. See below. |
| `COMFY_MODEL_CACHE_DIR` | `/var/tmp/comfy-model-cache` | Where that copy lives, on the container's disk. |
| `COMFY_MODEL_CACHE_RESERVE_GB` | `10` | Space the copy leaves free, on top of the size of the largest model (room for a new download). |

**A copy on the container's disk.** ComfyUI reads a model's weights layer by layer, in small pieces, the first time it uses them; on a global volume each piece is a request over the network, so a model loads several times slower than from a local disk (measured on an A40: Wan 2.2 14B fp8, 14 GB, 370 s from the global volume against 18 s from the container's disk, and 87 s to copy it over). So, with the models on a global volume, `comfy-model-cache` copies them to the container's disk in the background, 16 reads of 16 MB at a time, once the pod's own downloads are done: the config's models first, then the newest files of the models folder. ComfyUI looks in that copy first (an `extra_model_paths.yaml` with `is_default`, ComfyUI's own mechanism), and a file not copied yet still loads from the global volume. A model the pod downloads is kept there after it reaches the global volume, so the first boot reads nothing twice. The `tts` folder is not copied: its models are folders that a node reads from one place. The copy only reads the global volume; a model file that ComfyUI or a node saves into the copy (it is the first folder on ComfyUI's list) is copied to the global volume, as it would have gone there before. It never fills the disk: it keeps the size of the largest model plus `COMFY_MODEL_CACHE_RESERVE_GB` free, gives back the least used copies when the disk fills, and what does not fit loads from the global volume. Give the pod a container disk of the models plus the largest model plus about 35 GB (the image, room for downloads and that reserve) to get all of them copied; comfyforge.app works the number out for a config. The copy is lost when the pod stops, and made again at the next boot (a few minutes; how fast a global volume reads varies by region). The chat's LLM has no part in this: with the models on a global volume it is downloaded to the container's disk at each new pod and read from there, because llama.cpp maps the file and reads it in small pieces, also while it answers. Add its size to the container disk.

A global volume is object storage: it has no file locks, hard links or permission bits, so it only ever holds models. It is told apart from a network volume by a hard link that cannot be made on it. Its first 100 GB per account are free, then it costs the same per GB as a network volume, plus a small charge per request; RunPod deletes global volumes 15 days after the account balance reaches $0 with a charge due. See RunPod's [Global volumes](https://docs.runpod.io/storage/globalvolume/overview).

## Build

The Dockerfile defaults to the CUDA 13 base (image tag `:latest`):

```powershell
docker build -t tcpassos/comfyui-cloud:latest C:\dev\comfyui-docker
docker tag tcpassos/comfyui-cloud:latest tcpassos/comfyui-cloud:<version>
docker tag tcpassos/comfyui-cloud:latest tcpassos/comfyui-cloud:cu130
docker tag tcpassos/comfyui-cloud:latest tcpassos/comfyui-cloud:bake-v1
docker push tcpassos/comfyui-cloud:<version>
docker push tcpassos/comfyui-cloud:latest
docker push tcpassos/comfyui-cloud:cu130
docker push tcpassos/comfyui-cloud:bake-v1
```

> Only bump `:bake-v1` → `:bake-v2` when the **bake interface changes** (e.g., directory layout, env contract, base assumptions). Routine entrypoint / nginx / Sage updates should keep `:bake-v1` moving in sync with `:latest`.

The `:cu128` tag is retired and no longer built. PyTorch 2.12 dropped CUDA 12.8 wheels, so a CUDA 12 variant, if one is ever needed again, would be a new `:cu126` built from the same Dockerfile with `--build-arg BASE_IMAGE=pytorch/pytorch:2.12.0-cuda12.6-cudnn9-runtime` and a matching Sage wheel.

> Final size: ~7.2 GB (using the `pytorch/pytorch:*-runtime` base; the previous `-devel` base produced an image of ~16 GB). Build takes ~5–10 min on a good connection.

(Optional) Change ComfyUI version at build time:
```powershell
docker build --build-arg COMFYUI_VERSION=v0.22.0 -t tcpassos/comfyui-cloud:v0.22 C:\dev\comfyui-docker
```

### Validate the image locally (smoke test)

```powershell
docker run --rm --entrypoint python3 tcpassos/comfyui-cloud:latest -c "import torch, torchvision, torchaudio; print('torch', torch.__version__, 'cuda', torch.version.cuda, 'tv', torchvision.__version__, 'ta', torchaudio.__version__)"
```

Expected output:
```
torch 2.12.0+cu130 cuda 13.0 tv 0.27.0+cu130 ta 2.11.0+cu130
```

> The `--entrypoint python3` flag is required; otherwise the image's ENTRYPOINT runs the full node/model provisioning before your command.
>
> `sageattention` is NOT in the image — it is installed at boot (prebuilt wheel from `$SAGE_PREBUILT_REPO` matching your GPU's SM). See *About SageAttention install order* below.

### Check it with arthouse's nodes and workflows

`tests/check-image.sh` starts the image on the CPU with the custom nodes of a checkout of
[arthouse](https://github.com/tcpassos/arthouse), without any model, and runs arthouse's
own check of ComfyUI on it. It needs Docker, `jq` and `uv`, and no GPU:

```bash
tests/check-image.sh tcpassos/comfyui-cloud:latest ../arthouse
```

It finds nodes that no longer load and inputs or values that were renamed. It says nothing
about the pictures: before a release with a new ComfyUI, render with each model on a GPU.

GitHub runs it on every pull request (`.github/workflows/ci.yml`), with the arthouse
version named there. [Renovate](https://github.com/apps/renovate) opens a pull request when
ComfyUI has a new release (`renovate.json`); nobody merges it but a person, and publishing
the image stays manual.

### About SageAttention install order

Sage 2.x has to match the GPU's compute capability (SM 80/86/89/90/120) and
the image's exact torch / CUDA / Python, so it can't ship in the image. The
entrypoint resolves it at boot in this order — first one that succeeds wins:

1. **Prebuilt release**: the newest GitHub release (by publish date) on
   `$SAGE_PREBUILT_REPO`
   (default [`tcpassos/sage-wheels-linux`](https://github.com/tcpassos/sage-wheels-linux))
   whose tag contains the running `torch-X-cuY-pyZ` combo and that ships a
   wheel for the GPU's SM — or exactly `$SAGE_PREBUILT_TAG` when set. The
   wheel is cached per release tag in
   `/workspace/cache/sage_wheels/<tag>/`, so later boots skip the download
   and a new release or torch bump never reuses a mismatched wheel.
2. **Volume cache**, e.g. when GitHub can't be reached: the newest cached
   prebuilt wheel for this torch/CUDA/Python combo and SM.
3. **Local source build** for the detected SM, pinned to `$SAGE_SOURCE_REF` —
   **only if the image was built FROM a `pytorch/pytorch:*-devel` base**
   (the default `-runtime` base ships no nvcc). ~5 min, ~6 GB RAM. Also cached.
4. **PyPI `sageattention`** (Sage 1.x, Triton only) as last resort — works but
   lacks the CUDA kernels some custom nodes use.

GPUs Sage 2.x has no kernels for (Turing / SM 75, SM 100) go straight to step 4.

Set `SAGE_PREBUILT=false` to skip step 1, or `INSTALL_SAGE=false` to skip
the whole Sage setup.

### Boot-time speed optimizations

The image trades the heavy `-devel` base + `pip` for a leaner stack:

- **`pytorch/pytorch:*-runtime` base** (~3 GB vs ~7.6 GB for `-devel`).
  Removes nvcc; Sage now comes from prebuilt wheels (see above).
- **[uv](https://github.com/astral-sh/uv)** replaces `pip` for the boot-time
  install of custom-node dependencies — typically 10–30× faster, with a
  single resolver pass across all `requirements.txt` files instead of one
  pass per node.
- **`aria2c`** replaces `curl` for model downloads, using up to 16 parallel
  connections per file — typically 4–16× faster for multi-GB models from
  HuggingFace / Civitai CDNs. Falls back to `curl` automatically on error.
- **`hf-xet`** is used for HuggingFace URLs of the form
  `huggingface.co/{repo}/resolve/{ref}/{path}` via `huggingface_hub`'s
  built-in high-performance backend (`HF_XET_HIGH_PERFORMANCE=1`). Bundled
  as a mandatory dep of `huggingface_hub` 1.x — no separate install needed.
  Falls back to aria2c automatically on any failure (parse, network, transfer crash).
- **Pre-flight GPU check** at boot: before any download, the entrypoint
  runs `nvidia-smi` and `torch._C._cuda_init()` (the same call ComfyUI
  makes at startup). If the host's NVIDIA driver is too old for the
  image's CUDA runtime, the pod aborts in <1s with a clear message
  instead of burning ~40 min on doomed model downloads. Pick a pod with
  a higher "CUDA Version" filter and redeploy. With `--cpu` in the container's
  arguments the check is skipped: ComfyUI then runs without a GPU, only good for tests.
- **`git clone --depth 1`** for ComfyUI — drops history, ~50 MB smaller and
  marginally faster build.

## RunPod setup

### 1. Create the template

RunPod Console → **Templates** → **+ New Template**:

| Field | Value |
|---|---|
| Template Name | `comfyui-cloud` (any name) |
| Container Image | `tcpassos/comfyui-cloud:latest` |
| Container Disk | `25 GB` |
| Volume Disk | `100 GB` (size for your models) |
| Volume Mount Path | `/workspace` |
| Expose HTTP Ports | `8188` (RunPod gives an HTTPS URL via `proxy.runpod.net`) |
| Expose TCP Ports | `22` (SSH, optional) |
| Container Start Command | *(empty — uses the image's ENTRYPOINT)* |

**Environment Variables:**

| Name | Value |
|---|---|
| `HF_TOKEN` | your HuggingFace token (read). For a gated repository, such as [LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5), its account must first accept the terms on the repository's page |
| `CIVITAI_TOKEN` | your Civitai token |
| `CONFIG_URL` | **required** unless `/workspace/config.json` already exists in the volume or the image was built with [ComfyForge](https://comfyforge.app) (which bakes `/opt/baked-config.json`). Public URL (Gist / raw GitHub) of a `config.json`. The entrypoint aborts with a clear error if no config can be found. |
| `UPDATE_NODES` | `false` (default) — does not update existing custom nodes on boot, keeping deploys reproducible. `true` runs `git pull --ff-only` on every node without a pinned `ref`. |
| `COMFYUI_PORT` | `8188` (optional, default is 8188) |
| `COMFYUI_TOKEN` | optional — the token ComfyUI's port asks for (see [Access](#access-the-comfyui-token)). Use a RunPod secret, e.g. `{{ RUNPOD_SECRET_comfyui_token }}`: at least 20 characters of `A-Z a-z 0-9 _ -`. Empty: the pod generates one. |
| `COMFYUI_LOGIN_PASSWORD` | optional — a password of your own for ComfyUI's sign-in page, with any characters (up to 3,000 bytes), instead of the generated token. Use a RunPod secret. Not used when `COMFYUI_TOKEN` is set, or `OPEN_BUTTON_TOKEN` for ComfyUI's port. |
| `COMFYUI_LOGIN_HINT` | optional — what the sign-in page tells people to type, in your own words, e.g. where they find the password. Anyone who opens the address reads it. Not used when `COMFYUI_TOKEN` is set, or `OPEN_BUTTON_TOKEN` for ComfyUI's port. |
| `COMFYUI_AUTH_MODE` | `token` (default) / `off`. `off` drops the token: whoever has the pod's address can use ComfyUI and run code on the pod. |
| `COMFY_MIN_CONTAINER_DISK_GB` | `15` (default) — the entrypoint aborts when the container's disk has less than this free. Lower it only for a config that installs little. |
| `INSTALL_SAGE` | `true` (default) — install SageAttention 2.x at boot if not already present. Set to `false` to skip entirely. |
| `COMFY_SAGE_ATTENTION` | `off` (default) — only nodes that ask for SageAttention use it. `auto` starts ComfyUI with `--use-sage-attention` when the package works on this GPU, and without it otherwise. An attention chosen in the container's arguments (`--use-…-attention`) wins. |
| `SAGE_PREBUILT` | `true` (default) — before building from source, try to download a prebuilt wheel from `$SAGE_PREBUILT_REPO` matching the running torch / CUDA / Python / GPU SM. Set to `false` to force a local build. |
| `SAGE_PREBUILT_REPO` | `tcpassos/sage-wheels-linux` (default) — GitHub `owner/name` to look up prebuilt Sage wheels from. |
| `SAGE_PREBUILT_TAG` | empty (default) — pin one release tag of `$SAGE_PREBUILT_REPO` (e.g. to roll back after a bad release). Empty = newest release matching torch/CUDA/Python (drafts and pre-releases are skipped unless pinned here). |
| `SAGE_SOURCE_REF` | pinned commit (default) — `thu-ml/SageAttention` ref used by the source-build fallback. |
| `SAGE_BUILD_JOBS` | `4` (default) — `MAX_JOBS` passed to the source build when the prebuilt path is skipped/unavailable. Lower it on small instances (1 for 4–8 GB RAM, 2 for 8–16 GB). |
| `GH_TOKEN` | optional — GitHub token used only to raise the public REST API rate limit (60 → 5000 req/h) when querying releases. Not required for public repos. |

### 2. Deploy the pod

Templates → your template → **Deploy**:

- **GPU**: the image (CUDA 13) needs NVIDIA driver **≥ 580 (R580)**. Use the **CUDA Version ≥ 13.0** filter on RunPod / Vast.ai.

  The entrypoint's pre-flight check aborts in <1s with a clear message if you land on a host with an older driver: deploy another pod.
- **Volume**: ✅ enable to persist `/workspace` across stops. To keep the models on a global volume (free up to 100 GB, any data center), attach it together with a small network volume for the data (10 GB is plenty): see [Storage](#storage-models-and-data).
- **Region**: any; prefer the same region where you already have a volume if reusing it.

Deploy → wait for "Running".

### 3. First boot

**Takes 5–15 min** because the entrypoint will:
1. Resolve `config.json`: download from `CONFIG_URL`, or use an existing `/workspace/config.json` from the volume, or use `/opt/baked-config.json` if the image was built with [ComfyForge](https://comfyforge.app). If none is available, the pod aborts.
2. Clone the custom nodes listed in `nodes[]`.
3. `pip install` the requirements of each node.
4. Download the models listed in `models[]` (HF / Civitai using the tokens from the env vars).

Follow along in **Connect → Logs**. When you see `Starting ComfyUI on port 8188`, you're ready.

> Tip: for fast cold starts, use [**ComfyForge**](https://comfyforge.app) to build a pre-baked image where the nodes and models are already inside the image layers — first boot drops from minutes to seconds. CLI: `npx comfyforge bake <config-url>`.

### 4. Connect

Open **Connect → HTTP Service Port 8188**. The first time, a sign-in page asks for the token: with your own `COMFYUI_TOKEN`, type it there. Without it, the pod prints a ready-made link in **Connect → Logs** once ComfyUI is up; open it, or type the token from it:

```
[+] ComfyUI: open https://<pod-id>-8188.proxy.runpod.net/?token=<token>
```

After that one sign-in the browser remembers the token, and **Connect → HTTP Service Port 8188** opens ComfyUI directly. See [Access](#access-the-comfyui-token).

### 5. Subsequent boots

Stop + Start of the same pod (with volume) → boot in **~30s**:
- Nodes and models are already on the volume → entrypoint skips clones and downloads.
- By default it does **not** `git pull` existing nodes (env `UPDATE_NODES=false`) — keeps boots reproducible. Set `UPDATE_NODES=true` on the template if you want unpinned nodes to be updated on Stop+Start.
- Pip reinstalls nothing (`pip install` is a no-op if already satisfied).

## Vast.ai setup

The same image runs on Vast.ai, with the public template [ComfyUI One-Click Deploy](https://cloud.vast.ai/?ref_id=548627&creator_id=548627&name=ComfyUI%20One-Click%20Deploy).

### 1. Save your tokens

Add `HF_TOKEN` and `CIVITAI_TOKEN`, if your config needs them, under **Environment Variables** in your [Vast account settings](https://cloud.vast.ai/account/). Vast gives them to every instance you create, so they never go in a template. For a gated repository, such as [LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5), the token's account must first accept the terms on the repository's page.

### 2. Fill in the template

Open the template, click the pencil on its card and set `CONFIG_URL`. To make one of your own:

| Field | Value |
|---|---|
| Image Path:Tag | `tcpassos/comfyui-cloud:latest` |
| Docker Options | `-p 8188:8188 -p 22:22 -e CONFIG_URL="" -e OPEN_BUTTON_PORT=8188 -e OPEN_BUTTON_TOKEN=1` |
| Launch Mode | **Docker ENTRYPOINT** (the "SSH" and "Jupyter" modes replace the image's entrypoint) |
| Extra Filters | CUDA version 13.0 or newer, CPU architecture amd64 |
| Disk Space | `100 GB`, or what your config needs |

| Name | Value |
|---|---|
| `CONFIG_URL` | **required**, same as RunPod (public URL of a `config.json`), unless `/workspace/config.json` already exists or the image is baked. Without a config the entrypoint aborts, and Vast keeps restarting (and billing) the container. |
| `OPEN_BUTTON_PORT` | `8188`: Vast's **Open** button points to ComfyUI |
| `OPEN_BUTTON_TOKEN` | `1`: asks Vast to generate the token its **Open** button carries. The image uses it as ComfyUI's token when `COMFYUI_TOKEN` is not set, so the button signs you in (see [Access](#access-the-comfyui-token)) |
| `UPDATE_NODES` | `false` (default) / `true` |

SSH is optional. Vast passes the public key saved in your [account](https://cloud.vast.ai/manage-keys/) as `SSH_PUBLIC_KEY`, and the entrypoint starts `sshd` with it. Add the key before you create the instance.

### 3. Rent an instance

- **Disk**: Vast has one disk per instance, for the packages of custom nodes, the models and the outputs. The image does not count in it. Size it like RunPod's container disk + volume, less the image. It cannot be changed later, and every start needs `COMFY_MIN_CONTAINER_DISK_GB` (15) free on it.
- **Driver**: the image needs CUDA 13 (R580+). The public template filters for it; with the CLI, use `cuda_vers>=13.0`.
- A Vast **volume** is optional. It is tied to one physical machine and is billed on its own; mount it at `/workspace`.

### 4. First boot and connecting

The first boot is the same as on RunPod (about 5 to 15 minutes). When the log says `ComfyUI: open`, click the blue **Open** button on the instance card. It opens `http://<public_ip>:<external_port>`: Vast maps the port straight to the machine, with no HTTPS proxy in between. For an encrypted connection, use an SSH tunnel, with a `COMFYUI_TOKEN` of your own to type there.

### Subsequent boots

**Stop** keeps the instance's disk, and you keep paying for it, so the next start skips the clones and downloads. Starting needs a free GPU on the same machine, and the address can change on a host without a static IP. **Destroy** deletes the disk.

## Access: the ComfyUI token

ComfyUI runs code for whoever reaches it (custom nodes, ComfyUI-Manager), so the public port asks for a token. nginx on `8188` checks it and does not pass it on (header, cookie or `?token=`); ComfyUI itself only listens on `127.0.0.1:8189` inside the pod. ComfyUI still runs as root on the same machine, so anything that runs inside it (a custom node) can read the token's file.

- **Where the token comes from**: `COMFYUI_TOKEN` (a RunPod secret, `{{ RUNPOD_SECRET_<name> }}`, so you know it ahead), else `OPEN_BUTTON_TOKEN` (Vast.ai, when it is 20+ characters of `A-Z a-z 0-9 _ -` and `OPEN_BUTTON_PORT` is ComfyUI's port), else one generated on the first boot and kept in `/workspace/.comfyui-token`. To get a new one, delete that file and restart the pod.
- **In a browser**: open ComfyUI's address and type the token in the sign-in page; it says what to type for this pod: the token, or `COMFYUI_LOGIN_PASSWORD` when the template sets it and no token (in the chat image, the chat's password: see the [chat README](https://github.com/tcpassos/arthouse-chat#comfyuis-token)). Only the sign-in page takes the password; the link and the header take the token. Or open `https://<pod-id>-8188.proxy.runpod.net/?token=<token>` once. When the pod generated the token, it prints this link in its log (RunPod: **Connect → Logs**) on every boot, only there and never in `/workspace/comfyforge-boot.log`; a token you set yourself, or one Vast.ai generated for its Open button, is not printed, and the log says how to sign in instead. Either way the pod sets a cookie and the token never stays in the address bar; the browser remembers it for a year.
- **From a script or arthouse**: send `Authorization: Bearer <token>`. For arthouse, set `ARTHOUSE_COMFYUI_AUTH="Bearer <token>"`.
- **Without a token**: the sign-in page (HTTP 401). `/healthz` answers without it, for health checks.
- **The sign-in page is slowed down**: about 10 tries a minute for the whole pod, right or wrong (behind RunPod's proxy every visitor has the same address), then HTTP 429 for a while; otherwise a guess past the limit would still tell right from wrong. It only holds back signing in: a browser already signed in, the link with `?token=` and the header are never held back. What it sets is a cookie with the token, never the password.
- **The cookie only counts from ComfyUI's own pages**: a request from another site (another pod's page included) that carries it is refused (HTTP 403); a link from another site opens only ComfyUI's front page.
- **Over plain HTTP** (Vast.ai's direct `http://<ip>:<port>`) the cookie travels unencrypted and the browser also sends it to other ports of that IP. For a private connection use an SSH tunnel (`ssh -p <ssh_port> root@<ip> -L 8188:localhost:8188`) and open `http://localhost:8188`, with a `COMFYUI_TOKEN` you set.
- **`COMFYUI_AUTH_MODE=off`** drops the token, e.g. for a short-lived test pod. The log warns about it on every boot.

## Edit what gets downloaded

SSH into the pod and edit `/workspace/config.json`. Schema:

```json
{
  "nodes": [
    "https://github.com/user/repo",
    { "url": "https://github.com/kijai/ComfyUI-KJNodes", "ref": "v1.0.0" }
  ],
  "models": [
    { "category": "checkpoints", "url": "...", "filename": "model.safetensors" },
    { "path": "models/loras/character", "url": "...", "filename": "char.safetensors" },
    { "path": "custom_nodes/MyNode/models", "url": "...", "filename": "weights.pt" }
  ],
  "workflows": [
    { "url": "https://gist.../wan_i2v.json", "filename": "wan_i2v.json" }
  ]
}
```

**Fields:**
- `nodes[]` — Each item is a **string** (git URL, always HEAD) or an **object** `{url, ref?, subdir?, requirements?}` where `ref` is a sha / tag / branch (version pin for reproducibility). Clone + pip install requirements. With `subdir`, the node is that folder of the repository (a model repository on Hugging Face that ships its ComfyUI node beside the weights, say): only the folder is fetched, without the repository's large files, and it becomes `custom_nodes/<repo>`. `requirements: false` leaves out the node's `requirements.txt`, for a node that runs with what ComfyUI has and whose list would change versions the others need; a `.no-requirements` file in its folder keeps it so at later starts (updating the node with ComfyUI-Manager installs the list all the same).
- `models[]` — Each item needs `url`. Destination:
  - `path` (relative to `/workspace`, or absolute) → takes precedence.
  - `category` → fallback, equivalent to `path: "models/<category>"`.
  - `filename` optional (derived from the URL if missing).
- `workflows[]` — Each item: `url` + optional `filename`. Downloaded to `/workspace/user/default/workflows/`.
- Any other key is ignored here, and free for an image built on this one: the [chat image](https://github.com/tcpassos/arthouse-chat#which-llm-runs) reads `chat` (the chat's LLM, or no chat at all).

> Invalid JSON is detected on boot (`jq empty`) and aborts with a clear message.

Valid categories (any subfolder under `models/`): `diffusion_models`, `checkpoints`, `loras`, `vae`, `text_encoders`, `clip_vision`, `controlnet`, `upscale_models`, `frame_interpolation`, `embeddings`, etc.

After editing, restart the pod (Stop + Start). The entrypoint will sync:
- Clones missing nodes / updates existing ones (`git pull`, only if `UPDATE_NODES=true`)
- Downloads missing models (skips existing ones, resumes via `--continue-at -`)

## Building an image on top of this one

An image can add its own services to this one, as the [chat image](https://github.com/tcpassos/arthouse-chat) does. Start it `FROM` a fixed version (`tcpassos/comfyui-cloud:<version>`): what follows holds from 0.25.0 on, only changes between versions, and the release notes say so.

- **Start**: an `ENTRYPOINT` of yours starts its services and ends with `exec /usr/local/bin/comfy-entrypoint "$@"`, which prepares and runs ComfyUI in the foreground. The arguments go to ComfyUI.
- **Before that**, a bash script can source these two, in this order. Each settles its part once per start; the entrypoint then finds it done.
  - `/usr/local/lib/comfy-storage.sh`, before the first write: exports `WORKSPACE` (the data), `MODELS_DIR` (also reachable as `$WORKSPACE/models`), `COMFY_MODELS_OBJECT_STORE` (`1` when the models are on a global volume), `COMFY_SCRATCH_DIR` (the container's disk) and `COMFY_STORAGE_NOTE` (`ephemeral-data` when the data is lost with the pod). See [Storage](#storage-models-and-data).
  - `/usr/local/lib/comfy-config.sh`: leaves the config of this start at `$WORKSPACE/config.json`, and returns 1 when there is none. Keys this image does not know are ignored, so yours can live there.
- **Your port's address** (from 0.26.1 on): source `/usr/local/lib/comfy-address.sh` and call `comfy_public_url <port>`. It prints the address people reach that port at (Runpod's proxy, or the IP and port Vast.ai gives), and returns 1 when only the person knows it.
- **ComfyUI** answers on `127.0.0.1:8189` inside the container, without a token, once the models are in place. `comfy-restart` starts it again (after a custom node was installed), and loses whatever it is running.
- **Public ports**: put a server block in `/etc/nginx/conf.d/`. The entrypoint starts nginx after ComfyUI answers, and stops the container when `nginx -t` fails, so check your block in the build. `8188`, `comfyui.conf` in that folder and names starting with `comfy_` in nginx's config are taken.
- **Sign-in to ComfyUI**: `COMFYUI_LOGIN_PASSWORD` lets its page take a password your image already has, and `COMFYUI_LOGIN_HINT` says which one, or why there is none. Pass them only to `comfy-entrypoint`: it keeps them, `COMFYUI_TOKEN` and `OPEN_BUTTON_TOKEN` from ComfyUI, and your own services do not need them.
- **SageAttention**: `ENV COMFY_SAGE_ATTENTION=auto` to have ComfyUI use it.
- **Already there**: Python with PyTorch and CUDA (the versions in [Available tags](#available-tags)), `uv`, `ffmpeg`, `git`, `curl`, `jq`, `aria2` and `nginx`.

Everything else in the image may change without notice.

## Multiple templates with different configs (no rebuild)

Host each config in a public Gist (or raw GitHub) and create one template per workflow (on RunPod or Vast.ai), all using the same image `tcpassos/comfyui-cloud:latest`. Differentiate via the `CONFIG_URL` env var:

| Template | CONFIG_URL |
|---|---|
| `comfyui-wan` | `https://gist.githubusercontent.com/USER/HASH/raw/wan.json` |
| `comfyui-flux` | `https://gist.githubusercontent.com/USER/HASH/raw/flux.json` |
| `comfyui-sdxl` | `https://gist.githubusercontent.com/USER/HASH/raw/sdxl.json` |

On every start the entrypoint downloads `CONFIG_URL` and replaces `/workspace/config.json` with it; when the download fails, the copy on the volume is used. Updated a config in the Gist? **Stop + Start the pod** and the entrypoint will pick up new nodes / models and sync.

## Add a new custom node without restarting the pod

```bash
cd /workspace/custom_nodes
git clone https://github.com/user/repo
[ -f repo/requirements.txt ] && pip install -r repo/requirements.txt
# restart just ComfyUI (same arguments, still behind nginx and its token):
comfy-restart
```

## Troubleshooting

- **Entrypoint logs** appear under **Connect → Logs** (container stdout).
- **Healthcheck**: the image has a `HEALTHCHECK` that GETs nginx's `127.0.0.1:8188/healthz` and ComfyUI's `127.0.0.1:8189` every 30s (with `start-period=600s` to cover the first boot). It shows up as `healthy` in `docker ps` once ComfyUI is up. RunPod does not use this to restart the pod — it's informational.
- **401 on ComfyUI's URL**: type the token in the sign-in page, which says which one this pod takes, or open the link with `?token=` from the pod's log once (see [Access](#access-the-comfyui-token)). A pod that stops at boot with "COMFYUI_TOKEN must be at least 20 characters" has a token that is too short or has other characters; "Runpod did not find that secret" means `{{ RUNPOD_SECRET_<name> }}` names a secret that does not exist.
- **Broken DNS** (rare on RunPod): the entrypoint already forces 8.8.8.8 / 1.1.1.1 if it detects resolution failure.
- **Model not skipped even though it's already downloaded**: make sure the `filename` in the JSON matches exactly the file in `/workspace/models/<category>/`.
- **Civitai returns HTML instead of a `.safetensors`**: invalid / expired token, or the model requires additional login (early access). Check `CIVITAI_TOKEN`. "Runpod did not find that secret" in the log means the variable names a secret that does not exist: the downloads then go on without a token.
- **HF 401 / 403, or "is gated" in the log**: the repository asks each account to accept its terms. Open its page (the log names it) signed in with the account of `HF_TOKEN`, accept, and restart the pod. A fine-grained token also needs read access to public gated repositories.
- **`xformers` warning in logs**: expected (see Build section above). It does not affect generation if you use sageattention in your nodes.
- **Out of memory / CUDA errors**: confirm the host driver supports CUDA 13 (R580+). The pre-flight check at boot prints the detected driver and aborts early on mismatches; if it didn't fire, the GPU itself may be saturated.
- **ComfyUI keeps models in VRAM between images**: that way the next image with the same model skips the loading. If another program on the card needs that memory, or ComfyUI is killed for using too much RAM (an older `COMFYUI_VERSION` may not read the container's RAM limit), pass `--disable-smart-memory` as a container argument: ComfyUI then unloads its models after every run, and loads them again for the next one.
- **Pod boots very fast without downloading anything**: the volume probably has an old `config.json` mounted. Edit `/workspace/config.json` via the Web Terminal and restart.

## License

MIT, for the files of this repository. See [LICENSE](LICENSE). What the images install
(ComfyUI, Open WebUI, llama.cpp, custom nodes, models) keeps its own license.
