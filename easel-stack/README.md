# easel-stack

One pod with a chat that draws: **Open WebUI** talks to a vision LLM served by
**llama-server**, which calls **easel** over MCP, which renders on **ComfyUI**. Built
on `tcpassos/comfyui-cloud`.

```
browser ── :8080 nginx ─┬─ /         Open WebUI (login)  ──> llama-server 127.0.0.1:8000
                        └─ /images/  easel (signed URLs)
Open WebUI ──MCP──> easel 127.0.0.1:8765/mcp ──> ComfyUI 127.0.0.1:8188
           └─MCP──> mcp-danbooru 127.0.0.1:8766/mcp  (tags, characters)
```

Only port 8080 is meant to be exposed. ComfyUI, the LLM, easel's `/mcp` and
mcp-danbooru stay inside. mcp-danbooru
([tcpassos/mcp-danbooru-characters](https://github.com/tcpassos/mcp-danbooru-characters))
serves the Danbooru tag tools and character lookups, filtered to appearance and
ordinary clothing.

## easel and mcp-danbooru are installed on boot

The image holds the heavy runtime only (ComfyUI, llama-server, Open WebUI). On every
boot, `easel-install-apps` resolves `EASEL_REF` and `DANBOORU_REF` (a branch, a tag
or a commit) to a commit and installs each app from GitHub into
`/workspace/apps/`, unless that commit is already installed. The second boot at the
same commits takes about a second; without network, the installed version is used.

To ship a change to easel or mcp-danbooru: push it, then restart the pod (or create
a new one). Rebuild the image only when the runtime changes. Pin the refs to a tag or
a commit in the template to know exactly what every pod runs; leave them on `main` /
`master` to follow the latest push.

## Build

```bash
docker build -t tcpassos/comfyui-cloud:latest .            # base, from the repo root
docker build -f easel-stack/Dockerfile -t tcpassos/easel-stack:0.2.0 easel-stack
```

Build args: `LLAMA_CPP_REF` (default `v1.1.0`), `CUDA_ARCHS` (default
`80;86;89;90;120`), `BUILD_JOBS` (default 4), `OPEN_WEBUI_VERSION` (default `0.13.5`),
`BASE_IMAGE`.

## Run on Runpod

| Setting | Value |
|---|---|
| GPU | 48 GB (A40, RTX A6000, L40S, RTX 6000 Ada), CUDA ≥ 13.0 |
| Ports | `8080/http` only |
| Container disk | 40 GB |
| Volume | 60 GB at `/workspace` |

Open `https://<pod id>-8080.proxy.runpod.net`, sign in, pick the model **easel**.

First boot downloads the LLM (~18 GB, ~2 min with parallel ranges) and the image
model (~5 GB), then loads both. The public port opens only after Open WebUI has its
admin account and the easel model, so nobody else can claim the first sign-up.

## Environment

| Variable | Default | Meaning |
|---|---|---|
| `WEBUI_ADMIN_EMAIL`, `WEBUI_ADMIN_PASSWORD` | generated | Admin login. Without them a password is generated and saved in `/workspace/open-webui/admin-credentials.txt`. Use a Runpod secret for the password |
| `LLM_URL`, `LLM_SHA256` | Huihui-Qwen3.8-27B-abliterated UD-Q4_K_XL | The GGUF to serve and its hash |
| `MMPROJ_URL`, `MMPROJ_SHA256` | the same repo's `mmproj-model-bf16.gguf` | Vision projector. Empty = no vision (the LLM cannot look at the previews) |
| `LLM_CTX` | `32768` | Context size |
| `LLM_EXTRA_ARGS` | — | More `llama-server` flags, e.g. `--reasoning-budget 512` |
| `CONFIG_URL` | — | A comfyforge config for ComfyUI. Without it the image installs easel's default model (Anima) |
| `HF_TOKEN` | — | For gated Hugging Face files |
| `EASEL_RENDER_WAIT` | `90` | Seconds `render` waits before returning "running" |
| `STACK_PORT` | `8080` | Public port |
| `EASEL_REF`, `EASEL_REPO` | `main`, `https://github.com/tcpassos/easel` | easel version installed on boot: branch, tag or commit |
| `DANBOORU_REF`, `DANBOORU_REPO` | `master`, `https://github.com/tcpassos/mcp-danbooru-characters` | mcp-danbooru version installed on boot |

Generated once and kept on the volume: easel's and mcp-danbooru's HTTP tokens
(`/workspace/easel/http-token`, `/workspace/easel/danbooru-token`) and Open WebUI's
secret key.

## Files on the volume

```
/workspace/models/       the LLM and its projector
/workspace/apps/         easel and mcp-danbooru, installed from GitHub
/workspace/easel/        generations and images
/workspace/open-webui/   chats, users, settings
/workspace/logs/         fetch, llama, easel, danbooru, open-webui, provision
/workspace/comfyforge-boot.log   ComfyUI provisioning (from the base image)
```

## Measured with the default LLM (A40, 2026-12-01)

~29 tokens/s, prompt ~1,300 tokens/s, 19.4 GB VRAM at 32k context; Anima peaks at
4.6 GB. A request takes 1–3 minutes, mostly the model's reasoning. The model follows
easel's workflow well but did not refuse a request involving a minor; the
generate-image skill now tells it to refuse, and nothing outside the model enforces it.
