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
`master` to follow the latest push. When `EASEL_REF` is pinned, point `CONFIG_URL` at
the model package's `comfyforge.json` of the same ref.

## The image names no model

The image is the runtime only. Two things are chosen outside it:

- **The LLM** comes from the environment: `LLM_URL`, `MMPROJ_URL`, `LLM_SHA256`,
  `LLM_CTX`, `LLM_EXTRA_ARGS`. Without `LLM_URL` the pod stops at boot with a message.
  The model the stack was validated with is in
  [`presets/huihui-qwen3.8-27b-abliterated.env`](presets/huihui-qwen3.8-27b-abliterated.env);
  the Runpod template carries the same values.
  `presets/index.json` lists the tested models for tools (comfyforge's "Chat model"
  picker reads it): label, disk and VRAM of each `.env` file, and which one the
  template carries. The values themselves live only in the `.env` files.
- **What ComfyUI installs** comes from the config, by the base image's rule:
  `CONFIG_URL`, then `/workspace/config.json`, then a config baked into the image.
  Without any of them the pod stops. The stack installs nothing on its own.

easel draws with one model package, `EASEL_MODEL` (default `anima`). The config must
install that package's files: each package ships them as
`models/<name>/comfyforge.json` in the easel repository. The Runpod template sets
`CONFIG_URL` to that file at the same ref as `EASEL_REF`, so a pod created straight
from the template comes up with Anima. To add your own LoRAs and nodes, build a config
with comfyforge starting from that file (`comfyforge init --from`) and use its URL
instead.

## Build

```bash
docker build -t tcpassos/comfyui-cloud:latest .            # base, from the repo root
docker build -f easel-stack/Dockerfile -t tcpassos/easel-stack:0.3.1 easel-stack
```

Run it outside Runpod with the preset and a config:

```bash
docker run --gpus all -p 8080:8080 -v easel:/workspace \
    --env-file easel-stack/presets/huihui-qwen3.8-27b-abliterated.env \
    -e CONFIG_URL=https://raw.githubusercontent.com/tcpassos/easel/main/models/anima/comfyforge.json \
    -e WEBUI_ADMIN_PASSWORD=<your password> \
    tcpassos/easel-stack:0.3.1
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

First boot downloads the LLM (~18 GB with the preset, ~2 min with parallel ranges) and
what the config lists (~5 GB for Anima), then loads both. The public port opens only
after Open WebUI has its admin account and the easel model, so nobody else can claim
the first sign-up.

Do not expose 8188: ComfyUI has no login. The chat's password and tokens are not
passed to ComfyUI's process, but they are on the same volume.

## Environment

| Variable | Default | Meaning |
|---|---|---|
| `WEBUI_ADMIN_PASSWORD` | generated | The chat's password. Set it to know the login before the pod is up; use a Runpod secret. Without it a password is generated and saved in `/workspace/open-webui/admin-credentials.txt`. Only read on the first boot of a volume |
| `WEBUI_ADMIN_EMAIL` | `admin@easel.local` | The chat's login name |
| `LLM_URL` | none, **required** | Direct link to the GGUF to serve. See `presets/` |
| `LLM_SHA256` | — | Hash of that file. Empty = not checked |
| `MMPROJ_URL`, `MMPROJ_SHA256` | — | Vision projector. Empty = no vision (the LLM cannot look at the previews) |
| `LLM_CTX` | `32768` | Context size (the preset uses `65536`) |
| `LLM_EXTRA_ARGS` | — | More `llama-server` flags, e.g. `--reasoning-budget 512` |
| `CONFIG_URL` | none, **required on a new volume** | The comfyforge config for ComfyUI. It must include the files of the `EASEL_MODEL` package |
| `EASEL_MODEL` | `anima` | The easel model package the chat draws with. An unknown name stops the boot and lists the ones available |
| `HF_TOKEN` | — | For gated Hugging Face files |
| `CHAT_MCP_SERVERS` | — | More MCP servers for the chat, as a JSON list (see below) |
| `EASEL_RENDER_WAIT` | `90` | Seconds `render` waits before returning "running" |
| `STACK_PORT` | `8080` | Public port |
| `EASEL_REF`, `EASEL_REPO` | `main`, `https://github.com/tcpassos/easel` | easel version installed on boot: branch, tag or commit |
| `DANBOORU_REF`, `DANBOORU_REPO` | `master`, `https://github.com/tcpassos/mcp-danbooru-characters` | mcp-danbooru version installed on boot |

`LLM_SHA256`, `MMPROJ_URL`, `MMPROJ_SHA256` and `LLM_EXTRA_ARGS` accept `none`, which
means empty. Runpod drops an override with an empty value, so `none` is how a pod drops
the template's hash and projector when it sets another `LLM_URL`.

### More tools for the chat: `CHAT_MCP_SERVERS`

The chat always has easel and mcp-danbooru. `CHAT_MCP_SERVERS` adds remote MCP servers
(streamable HTTP), for example so the LLM can search Civitai and Hugging Face for a
LoRA and then install it with easel's `install_file`, after the user picks one:

```json
[
  {"id": "civitai", "url": "https://mcp.civitai.com/mcp",
   "tools": ["search_models", "get_model", "get_model_version"]},
  {"id": "hf", "url": "https://huggingface.co/mcp",
   "tools": ["hub_repo_details", "hf_fs"]}
]
```

| Field | Meaning |
|---|---|
| `id` | Short name (lowercase letters, digits, `-`, `_`). `easel` and `danbooru` are taken |
| `url` | The server's MCP endpoint |
| `tools` | The only tools the chat may call. Leave it out to allow all of them |
| `token_env` | Name of the variable holding the server's bearer token, e.g. `CIVITAI_TOKEN`. Without it the server is called anonymously |

Set `tools` whenever a server does more than you want. Civitai's server has 55 tools,
and with a token most of them act on the account (post, comment, message, delete);
its three search tools above work without a token. Every tool also costs context: the
full Civitai list is about 57,000 characters of descriptions.

The list is applied on every boot. A bad entry is skipped with a warning in
`/workspace/logs/provision.log`; the chat still opens. Servers added by hand in Open
WebUI's admin panel are replaced on the next boot: put them here.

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