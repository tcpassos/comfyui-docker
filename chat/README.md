# comfyui-cloud-chat

`tcpassos/comfyui-cloud` with a chat that draws. Everything the base image does stays
as it is: ComfyUI on port 8188, the config that says what ComfyUI installs, the
tokens, SSH. This image adds a chat on port 8080: **Open WebUI** talks to a vision LLM
served by **llama-server**, which draws on that same ComfyUI.

```
browser ── :8188 nginx ──  ComfyUI, with its token (as in the base image)
browser ── :8080 nginx ─┬─ /         Open WebUI (login)  ──> llama-server 127.0.0.1:8000
                        └─ /images/  generated images (signed URLs)
Open WebUI ──MCP──> arthouse 127.0.0.1:8765/mcp ──> ComfyUI 127.0.0.1:8189
           ├─MCP──> mcp-danbooru 127.0.0.1:8766/mcp  (tags, characters)
           ├─MCP──> Civitai search 127.0.0.1:8767/mcp  (read only, comes with arthouse)
           └─MCP──> Hugging Face's server  (read only)
```

On Runpod it is the template **ComfyUI One-Click Deploy + Chat**: its text is
[TEMPLATE_README.md](TEMPLATE_README.md) (Runpod's limit is 15,000 characters), and
[GUIDE.md](GUIDE.md) is the longer guide to using it.

## What the chat adds

| Variable | Default | Meaning |
|---|---|---|
| `WEBUI_ADMIN_PASSWORD` | generated | The chat's password. Best set from a Runpod secret (`{{ RUNPOD_SECRET_<name> }}`): you choose it once, your browser's password manager fills it in, and there is nothing to look up on the pod. With the chat on, a secret that does not exist stops the pod at boot. Without it a password is generated and saved in `/workspace/open-webui/admin-credentials.txt`. Only read on the first boot of a volume |
| `WEBUI_ADMIN_EMAIL` | `admin@arthouse.local` | The chat's login name |
| `LLM_URL` | the config's, or the default model | Direct link to the GGUF to serve (see [Which LLM runs](#which-llm-runs)). A model split in parts (`…-00001-of-00002.gguf`) lists every part, separated by spaces; llama-server opens the `-00001-` one. See `presets/`. `none`: no LLM on the pod (see [An LLM of your own](#an-llm-of-your-own)) |
| `LLM_SHA256` | — | Hash of that file, or one per part in the order of `LLM_URL`. Empty = not checked |
| `MMPROJ_URL`, `MMPROJ_SHA256` | — | Vision projector. Empty = no vision (the LLM cannot look at the previews) |
| `LLM_CTX` | `32768` | Context size of each conversation (the presets use `98304`; the chat's instructions and tools alone take ~30k) |
| `LLM_PARALLEL` | `1` | Conversations llama-server answers at the same time, each with its own `LLM_CTX` (`-np`; the default preset uses `2`) |
| `LLM_EXTRA_ARGS` | — | More `llama-server` flags, e.g. `--reasoning-budget 512` |
| `CHAT` | the config's, or `on` | `off`: no chat and no LLM, only ComfyUI and arthouse, for an MCP client elsewhere (see [arthouse for a client outside the pod](#arthouse-for-a-client-outside-the-pod)) |
| `STACK_PUBLIC_URL` | `http://localhost:8080` | Outside Runpod: the address of the chat's port as browsers and clients reach it. Image links and `/mcp`'s host check use it (on Runpod the pod's proxy address is used) |
| `ARTHOUSE_HTTP_TOKEN` | — | Opens arthouse's `/mcp` on the chat's port, for a client outside the pod. At least 24 characters, best from a Runpod secret. Required with `CHAT=off` |

`LLM_SHA256`, `MMPROJ_URL`, `MMPROJ_SHA256`, `LLM_EXTRA_ARGS` and `LLM_PARALLEL` accept `none`, which
means empty: Runpod drops an override with an empty value, so `none` is how a pod drops one
value that its template or its config sets.

The variables of the base image mean the same here: `CONFIG_URL` (**required on a new
volume**), `HF_TOKEN`, `CIVITAI_TOKEN`, `PUBLIC_KEY`. See the [base README](../README.md).

## Which LLM runs

The pod's variables come first, then the config's `chat` block, then the image's default
model:

1. **`LLM_URL` on the pod.** The LLM is then described by the variables above alone; the
   config's is not used, and what is not set stays empty.
2. **The config's `chat` block**, which [comfyforge.app](https://comfyforge.app) writes when
   the chat is on, so that a pod needs no variable for its LLM:

   ```json
   {
     "nodes": [], "models": [], "workflows": [],
     "chat": {
       "llm": {
         "urls": ["https://…-00001-of-00002.gguf", "https://…-00002-of-00002.gguf"],
         "sha256": ["…", "…"],
         "mmprojUrl": "https://…/mmproj.gguf",
         "mmprojSha256": "…",
         "ctx": 98304,
         "parallel": 2,
         "args": "--reasoning-budget 8192"
       }
     }
   }
   ```

   Only `urls` is required. `"llm": "none"` is `LLM_URL=none`, and
   `"chat": { "enabled": false }` is `CHAT=off`. A block with a mistake stops the pod with a
   message. Passwords and tokens never go in it: a config is a public link.
3. **The image's default**, `template_default` of `presets/index.json`: Qwen4 at 3 bits,
   [`presets/huihui-qwen4-35b-a3b-abliterated-iq3.env`](presets/huihui-qwen4-35b-a3b-abliterated-iq3.env).

Without `LLM_URL`, any other of these variables set on the pod replaces that one value of
the config's or the default model: `LLM_PARALLEL=1`, for example. `CHAT` on the pod always
wins over the config.

The lightest model tested is
[`presets/huihui-inkling-2-mini-abliterated.env`](presets/huihui-inkling-2-mini-abliterated.env),
and the previous default, Qwen4 at 4 bits, is there too ([how they compare](GUIDE.md#changing-the-llm)).
`presets/index.json` lists the tested models for tools (comfyforge's "Chat model" picker
reads it): label, disk, VRAM and RAM of each `.env` file. The values themselves live only in
the `.env` files.

## What ComfyUI installs

It comes from the config, by the base image's rule: `CONFIG_URL`, then
`/workspace/config.json`, then a config baked into the image. Without any of them the pod
stops. The chat installs nothing on its own.

The chat draws with one image model, which the config must install (see
[The parts under the chat](#the-parts-under-the-chat)). The Runpod template points
`CONFIG_URL` at the config of Anima, so a pod created straight from the template comes
up with it. To add your own LoRAs and nodes, build a config with comfyforge starting
from that file (`comfyforge init --from`) and use its URL instead.

## An LLM of your own

With `LLM_URL=none`, or `"llm": "none"` in the config, the pod downloads no GGUF and starts no llama-server: the GPU is
ComfyUI's alone, and the chat opens as soon as Open WebUI is up. The chat then uses a
provider set up in Open WebUI itself:

1. Admin > Settings > Connections: add an OpenAI-compatible connection (OpenRouter,
   OpenAI, Anthropic's compatible endpoint, a llama-server or Ollama on another machine)
   with its key, and test it there.
2. Pick one of its models in the message box. Any of them can draw: see
   [Any LLM in the chat](#any-llm-in-the-chat).

Open WebUI keeps the connection in its database on the volume. Back to a GGUF on the
same volume, the pod adds its own connection again beside yours.

Going back to an older image after this: the 0.18.1 image does not rewrite the
connection, so a volume that used a provider of its own keeps it; switch it back in
Admin > Settings > Connections.

## Any LLM in the chat

Every LLM in the chat's selector has arthouse: the pod's own and those of the providers
you add in Admin > Settings > Connections. Switch in the middle of a conversation if you
like. The setup does it with Open WebUI's own defaults for all models (Admin > Settings >
Models): the tools of arthouse and of the integrations, native function calling, and
their instructions as skills (Workspace > Skills).

- **The LLM must see images and call tools.** One that does neither can still chat: turn
  the tools off for it in its own settings, in the same page.
- **Cost.** A paid provider charges for every message, and each one carries about 23,000
  tokens of tools and instructions. For a conversation without images, turn the tools off
  under the message box's `+`. The instructions, about 9,000 tokens, still go.
- **Context.** `LLM_CTX` is the pod's LLM's. Conversations with any other are summarised
  at 80,000 tokens; set "Context Compaction Threshold" in the
  advanced parameters of a model to change it.
- **What you change is kept**, with one exception: saving the defaults page drops the
  default skills, a limit of Open WebUI 0.14. Restart the pod to have them back.
- **A skill you attach to one model** replaces the default ones there: attach `arthouse`
  to it too.
- **After adding a provider beside the pod's LLM**, restart the pod once: the summaries
  then stop using a parameter of llama-server that a provider may refuse.

A volume from before 0.24 had one "arthouse" model on top of one LLM. The first boot
removes it: the LLM under it becomes the default and takes its settings, the tools and
skills you attached to it become defaults, and its conversations go on with the default
LLM.

## arthouse for a client outside the pod

With `ARTHOUSE_HTTP_TOKEN` set by the template, arthouse answers at
`https://<pod-id>-8080.proxy.runpod.net/mcp` for an MCP client elsewhere: Claude Code,
Cursor, or this image's own chat on your computer ([`arthouse-chat`](lite/README.md), a
light image without CUDA, ComfyUI or an LLM). The client sends
`Authorization: Bearer <token>`. Generated images keep their signed links on the same
address, and links already in the chats keep working (they are signed with the token the
volume had before).

`CHAT=off` runs only ComfyUI and arthouse: no Open WebUI, no LLM, no Danbooru or Civitai
search servers (those belong to the chat). The public port then serves `/mcp`,
`/images/` and `/health`, and ComfyUI's port takes its own token, not the chat's
password (the sign-in page says so).

Outside Runpod, set `STACK_PUBLIC_URL` to the address the client uses (for example
`https://my-server.example`, with HTTPS in front of port 8080). arthouse only accepts
requests addressed to that host or to `localhost`, so without it a remote client gets
HTTP 421. On your own machine the default, `http://localhost:8080`, already fits.

The token gives full use of the pod: with it a client can install custom nodes, whose
code runs on the machine. Keep it like the pod's password. Without it, `/mcp` stays
inside the pod, as before.

## Integrations

An integration gives the LLM a remote service to read from. They come with arthouse, at
the version in `ARTHOUSE_REF`: a server in its `.mcp.json` and a skill folder with the
same name.

```
.mcp.json            the MCP server's address (the one arthouse's plugin connects to)
skills/civitai/
  integration.json   the only tools the chat may call, the variable that holds its
                     token, whether it starts on, starter prompts
  SKILL.md           how the LLM uses those tools
```

| Integration | Starts | What the LLM can do | Token |
|---|---|---|---|
| `civitai` | on | Search LoRAs and image models with example images; read the prompt of an image from its link | `CIVITAI_TOKEN`, when set |
| `huggingface` | off | Look inside a repository to find a file and its link | `HF_TOKEN`, when set |

There is nothing to configure at deploy. The rules:

- **On or off** is a switch in the chat: Admin Panel > Settings > External Tools. The
  choice is kept on the volume. It takes full effect on the next restart, which also
  adds or removes the integration's instructions and starter prompts.
- **Only reading.** The Civitai server is the one that comes with arthouse
  (`vendor/civitai-mcp-server.mjs`, a build of Civitai's own), run inside the pod with
  only its 7 tools that search and read. The other 48, which post, comment, message and
  delete, do not exist in it. The chat's list of allowed tools is set again on every
  boot as a second barrier.
- **The token** is the pod's own. With `CIVITAI_TOKEN` set, searches run with that
  account's key; without it, anonymously. Either way the results are what anyone sees,
  unless you set `CIVITAI_ACCOUNT_LEVEL=true`: then they follow the browsing level
  saved in that account, mature content included when the account allows it.
- **Downloads** are never made by an integration. The LLM shows what it found, and
  arthouse's `install_file` downloads the file the user picked, after a confirmation.
- **Images name what they used.** A generated PNG, both the one in the chat and the one
  in ComfyUI's `output` folder, says which Civitai model and LoRAs made it, so Civitai
  links them when you upload the image there. It still opens in ComfyUI as a workflow.

Tool servers and skills you add yourself in Open WebUI (External Tools, Workspace >
Skills) are kept across restarts, and so are starter prompts you edit.

Open WebUI's own tools for the LLM (notes, calendar, automations, knowledge: about 30)
are switched off. They cost a local LLM thousands of tokens on every message. To have
them back, turn on "Builtin Tools" in a model's settings; the choice is kept.

## Progress of a render

While arthouse waits on ComfyUI it reports where the render is ("Loading the model",
"Step 12 of 20", "Decoding") as MCP progress notifications. Open WebUI 0.14 does not ask
for them, so the image patches it (`patches/open-webui-progress.py`) to show each one
as the grey status line under the reply, which goes away when the tool returns. The
build fails if a new Open WebUI version no longer matches the patch.

## Several conversations at once

llama-server answers `LLM_PARALLEL` conversations in the same pass over the model
(continuous batching), so two chats, or an agent and its subagents, write at the same
time instead of queueing. Each gets its own `LLM_CTX` and its own cache
(`--no-kv-unified`): the first message in each pays once for the ~30k tokens of
instructions and tools, and the later ones reuse them. Measured on an A40 with the
4-bit Qwen4 preset (2026-12-21): ~80 tokens a second for one conversation, ~125 in all for
four, 31 GB of VRAM with four contexts of 96k, and an image rendering at the same time
lost no speed on either side. Open WebUI itself has no subagents: in it, the gain is
chats that answer at the same time.

Each chat can pick its reasoning effort in its controls (Advanced Params > Reasoning
Effort). Open WebUI sends it as the API's `reasoning_effort` and llama-server hands it to
the model's template; a level the template does not have comes back as an error that
lists the ones it has (`off`, `low`, `high`, `xhigh` for Qwen4).

## Long conversations

This is about the pod's own LLM; for others see [Any LLM in the chat](#any-llm-in-the-chat).
Open WebUI's context compaction is switched on: once a conversation comes within 24k
tokens of the end of the LLM's context (`LLM_CTX`), or fills 65% of it when that comes
later (a small context), the older messages are replaced by a summary written by the same
LLM, and the recent ones stay as they are. The rest is room for the reply, its reasoning
and one round of tool results. The chat also shows how much of that limit a conversation
uses. Open WebUI ships this off, with a limit of 80,000 tokens, which a local LLM would
overflow before reaching. Settings changed in Open WebUI are kept; a volume still on the
earlier default moves to the new one at the next boot.

The summary has its own prompt (at most ~350 words, merging the previous summary,
keeping generation ids, files, LoRAs, names and the user's decisions) and is written
without reasoning and within 1,200 tokens, set as Open WebUI's System Model parameters
(`max_tokens`, and the custom parameter `reasoning_budget_tokens` at `0`, which ends the
reasoning at once and keeps the prompt as it was, so llama-server's cache still holds
the conversation; Admin > Settings > Interface). With
Open WebUI's default prompt and the chat's reasoning, each summary took minutes and
rewrote the last one, growing every time.

The presets cap the LLM's reasoning (`--reasoning-budget 8192` in `LLM_EXTRA_ARGS`)
so that a reply fits in that room. llama-server has no context
shift (off by default, and `--mmproj` does not allow it): a reply that reaches `LLM_CTX`
stops mid-word, with no error in the chat.

A reply that stops mid-word has one of two causes, and the end of
`/workspace/logs/llama.log` tells which: `stop processing: ... truncated = 1` is a full
context (lower the compaction limit), `[stack] llama exited` is llama-server crashing
and being restarted.

## Build

```bash
docker build -f chat/Dockerfile -t tcpassos/comfyui-cloud-chat:<version> chat
```

It is built on a fixed version of the base image, the default of `BASE_IMAGE` in the
Dockerfile, and uses only what the base promises to
[images built on top of it](../README.md#building-an-image-on-top-of-this-one). A new base
is published first, then its version goes in that line. To try a base that is not
published yet:

```bash
docker build -t comfyui-cloud:dev .                        # from the repo root
docker build -f chat/Dockerfile --build-arg BASE_IMAGE=comfyui-cloud:dev -t comfyui-cloud-chat:dev chat
```

Run it outside Runpod with a config:

```bash
docker run --gpus all -p 8080:8080 -p 8188:8188 -v comfyui:/workspace \
    -e CONFIG_URL=https://raw.githubusercontent.com/tcpassos/arthouse/main/models/anima/comfyforge.json \
    -e WEBUI_ADMIN_PASSWORD=<your password> \
    tcpassos/comfyui-cloud-chat:0.24.0
```

Build args: `LLAMA_CPP_REF` (default `v1.2.0`), `CUDA_ARCHS` (default
`80;86;89;90;120`), `BUILD_JOBS` (default 4), `OPEN_WEBUI_VERSION` (default `0.14.0`),
`BASE_IMAGE` (its CUDA is the one the image uses). Up to 0.24.0 each version was built on
the base image tagged `latest` at the time.

A newer Open WebUI changes its database the first time it starts on a volume, and the
older version cannot open it afterwards. Going from 0.13.5 to 0.14.0 kept the accounts,
the settings this image makes and the conversations; to be able to go back, copy
`/workspace/open-webui` first.

Versions up to 0.3.1 were published as `tcpassos/easel-stack`.

## Run on Runpod

| Setting | Value |
|---|---|
| GPU | 48 GB (A40, RTX A6000, L40S, RTX 6000 Ada), CUDA ≥ 13.0 |
| Ports | `8080/http` (chat), `8188/http` (ComfyUI) |
| Container disk | 40 GB; with the models on a global volume, more (see [Files on the volume](#files-on-the-volume)) |
| Volume | 60 GB at `/workspace`, or a global volume for the models plus a 10 GB network volume for the data (see below) |

Open `https://<pod id>-8080.proxy.runpod.net`, sign in, and ask for an image.
ComfyUI is at `https://<pod id>-8188.proxy.runpod.net`: the first time, type the chat's
password there (see "ComfyUI's token" below).

First boot downloads the LLM (~30 GB with the default preset, ~3 min with parallel ranges) and
what the config lists (~5 GB for Anima, ~13 GB for Krea 2 with
`krea2_turbo_nvfp4.safetensors`, ~19 GB for both), then loads the LLM. Until the chat can answer, port 8080 shows a page that says what
is loading (the LLM download with its progress, the LLM loading on the GPU, the chat's
setup, or what failed) and opens the chat by itself, with the pod's LLM already
selected, once the LLM answers and Open WebUI has its admin account. That page never
reaches Open WebUI, so nobody else can claim the first sign-up. Before it, while
ComfyUI's own models download and ComfyUI starts, the port is still closed and Runpod
shows that it is not ready.

### ComfyUI's token

ComfyUI's port asks for a token, as in the base image ([Access](../README.md#access-the-comfyui-token)).
**One password for the pod**: when the template sets `WEBUI_ADMIN_PASSWORD` (any
characters, up to 3,000 bytes) and neither `COMFYUI_TOKEN` nor `OPEN_BUTTON_TOKEN`, ComfyUI's
sign-in page takes the chat's password. `COMFYUI_LOGIN_PASSWORD` gives that page another one. The chat's admin can already run code on the pod (Open
WebUI's Functions and Tools), so this gives nobody more than the chat's password already
does. It is the `WEBUI_ADMIN_PASSWORD` of the template on this boot: Open WebUI only takes
it on a volume's first boot, so after changing the password inside the chat, or the
secret later, the two differ. The password only works on the sign-in page, which allows
about 10 tries a minute for the whole pod (about 14,000 a day: choose a password that is
not a phrase people use; the boot says so when it is under 12 bytes); the cookie it sets, the link and the header use the pod's
token. Someone who keeps trying can hold that page back; the link in the Logs still
works. When the template sets no password for the chat, ComfyUI's sign-in page says so and
what to do instead.

The token is `COMFYUI_TOKEN` when set (use a Runpod secret; it is not printed), else
`OPEN_BUTTON_TOKEN` (Vast.ai), else one generated on the first boot, kept in
`/workspace/.comfyui-token` and printed as a link in the pod's log (with a chat password
too). Scripts and a local arthouse send the header `Authorization: Bearer <token>`
(`ARTHOUSE_COMFYUI_AUTH`). The sign-in page and the pod's log say what to type. nginx's
config in the container holds the chat's password (encoded, not hashed), like the rest
of the pod's secrets that ComfyUI, as root, could read.
`COMFYUI_AUTH_MODE=off` drops it. The chat's own arthouse reaches ComfyUI inside the pod,
on `127.0.0.1:8189`, and needs no token; the token is not passed to the chat's
services.

Whoever gets into ComfyUI can run code on the pod, and the chat's password and tokens
are files on the same volume. The chat does not need port 8188: leave `8188/http` out of
the pod's ports to keep ComfyUI closed altogether.

## The parts under the chat

Most people never touch these. The chat is made of two small servers that the LLM
calls, both installed from GitHub on every boot, so a change to either needs a push and
a restart, not a new image:

- **arthouse** ([tcpassos/arthouse](https://github.com/tcpassos/arthouse)) turns a request into
  a ComfyUI render. It has one *model package* per image model it knows (a workflow,
  a prompt guide and the list of files the model needs), and ships the instructions the
  LLM follows. Nothing names the model here: arthouse uses the one whose files the config
  installed. With the files of more than one, the LLM chooses by what was asked, and
  the user can name the model.
- **mcp-danbooru** ([tcpassos/mcp-danbooru](https://github.com/tcpassos/mcp-danbooru))
  serves Danbooru tags and character lookups (a character's usual appearance and
  outfit).

| Variable | Default | Meaning |
|---|---|---|
| `ARTHOUSE_REF`, `ARTHOUSE_REPO` | the release's tag (`v0.24.0`), `https://github.com/tcpassos/arthouse` | arthouse version installed on boot: branch, tag or commit |
| `DANBOORU_REF`, `DANBOORU_REPO` | `v0.3.0`, `https://github.com/tcpassos/mcp-danbooru` | mcp-danbooru version installed on boot: branch, tag or commit. Images up to 0.19.0 use `master`, which stays frozen at 0.1.0 (the last version named `mcp-danbooru-characters`) |
| `CIVITAI_ACCOUNT_LEVEL` | `false` | `true`: Civitai searches follow the browsing level saved in the `CIVITAI_TOKEN` account, instead of what anyone sees |
| `ARTHOUSE_RENDER_WAIT` | `90` | Seconds a render waits before answering "running" |
| `STACK_PORT` | `8080` | The chat's port |

Each image release pins its defaults:

| Image | arthouse (`ARTHOUSE_REF`) | Open WebUI | llama.cpp | mcp-danbooru |
|---|---|---|---|---|
| `comfyui-cloud-chat:0.24.0`, `arthouse-chat:0.24.0` (every LLM in the chat has arthouse, and the pod's LLM can come from the config; an older image ignores the config's `chat` block) | `v0.24.0` (template and image default) | 0.14.0 | v1.2.0 (not in `arthouse-chat`) | `v0.3.0` |
| `comfyui-cloud-chat:0.23.0`, `arthouse-chat:0.23.0` (a model deleted from the chat stays deleted; on an older image, even with this arthouse, the next boot downloads it again) | `v0.23.0` (template and image default) | 0.14.0 | v1.2.0 (not in `arthouse-chat`) | `v0.2.0` |
| `comfyui-cloud-chat:0.22.0`, `arthouse-chat:0.22.0` | `v0.22.0` (template and image default) | 0.14.0 | v1.2.0 (not in `arthouse-chat`) | `v0.2.0` |
| `comfyui-cloud-chat:0.21.1` (with the models on a global volume, the LLM stays on the container's disk) | `v0.21.0` (template and image default) | 0.14.0 | v1.2.0 | `v0.2.0` |
| `comfyui-cloud-chat:0.21.0`, `arthouse-chat:0.21.0` | `v0.21.0` (template and image default) | 0.14.0 | v1.2.0 (not in `arthouse-chat`) | `v0.2.0` |
| `comfyui-cloud-chat:0.20.0` | `v0.20.0` (template and image default) | 0.14.0 | v1.2.0 | `v0.2.0` |
| `comfyui-cloud-chat:0.19.0` | `v0.19.0` (template and image default) | 0.14.0 | v1.2.0 | `master` |
| `comfyui-cloud-chat:0.18.1` | `v0.18.1` (template; image default `main`) | 0.14.0 | v1.1.0 | `master` |
| next | its release tag (image default too) | 0.14.0 | see `LLAMA_CPP_REF` | `v0.3.0` |

On every boot, `arthouse-install-apps` resolves `ARTHOUSE_REF` and `DANBOORU_REF` to a commit
and installs each into `/workspace/apps/`, unless that commit is already there. The
second boot at the same commits takes about a second; without network, the installed
version is used. Pin the refs to a tag or a commit in the template to know exactly what
every pod runs. When `ARTHOUSE_REF` is pinned, point `CONFIG_URL` at the model package's
`comfyforge.json` of the same ref.

The config decides which image models the chat has: each arthouse model package
(`models/<name>/` in arthouse) lists its files in a `comfyforge.json`, and the chat works
with every package whose files the config installed. For another package, a package's
other file (Krea 2 comes as `fp8_scaled` and as `nvfp4`) or several packages in one
pod, turn on **Chat assistant** at [comfyforge.app](https://comfyforge.app), tick the
models and publish: the link it gives is the `CONFIG_URL`. With more than one model
installed the chat picks by what is asked, or uses the one you name.

The starter prompts on the chat's empty screen are the chat's own, which suit any
image model, and those of each integration that is on.

Generated once and kept on the volume: arthouse's and mcp-danbooru's HTTP tokens
(`/workspace/arthouse/http-token`, `/workspace/arthouse/danbooru-token`) and Open WebUI's
secret key.

## Files on the volume

```
/workspace/models/       the LLM, its projector and ComfyUI's models
/workspace/apps/         arthouse and mcp-danbooru, installed from GitHub
/workspace/arthouse/        generations and images
/workspace/open-webui/   chats, users, settings
/workspace/logs/         fetch, llama, arthouse, danbooru, open-webui, provision
/workspace/comfyforge-boot.log   ComfyUI provisioning (from the base image)
```

ComfyUI's models can live on a Runpod global volume instead, which mounts
in any data center and is free up to 100 GB: attach it together with a small network
volume, and the pod finds it on its own and keeps the models there
(`/workspace/models` becomes a link to `/workspace-global/models`). Chats, gallery and
settings stay on the network volume. A global volume alone also works, but then those
are lost when the pod stops, and the waiting page says so. ComfyUI loads models slowly
straight from a global volume (it reads them in small pieces over the network), so the
pod copies them to the container's disk in the background at each boot,
the config's models first, and ComfyUI reads that copy. The LLM never goes to the global
volume: it is downloaded to the container's disk (`/var/tmp/comfy-scratch/llm`) by each
new pod, because llama-server reads the file while it answers too. Give the pod a
container disk of the LLM (~30 GB with the default preset) plus the models plus the
largest model plus about 35 GB; without room for the LLM, the chat does not start and the
waiting page says so. A model not copied yet still loads from the
global volume, a few minutes slower for a video model. See
[Storage](../README.md#storage-models-and-data) in the base README.
