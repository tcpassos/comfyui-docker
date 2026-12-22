# ComfyUI One-Click Deploy + Chat

The **ComfyUI One-Click Deploy** template, with a chat that draws. ComfyUI is the same as
before, on port 8188. The chat is on port 8080: you describe the scene in plain words; the
LLM writes the prompt, renders the image in ComfyUI, checks the preview and fixes what
came out different.

```
browser ── :8188 ──  ComfyUI
browser ── :8080 ──  chat (Open WebUI, with login) ──> LLM ──> ComfyUI
                                                        ├──> Danbooru tags and characters
                                                        └──> Civitai search (read only)
```

Image: `tcpassos/comfyui-cloud-chat:0.21.0`, built on `tcpassos/comfyui-cloud`.

## How to use

1. Choose the chat password in `WEBUI_ADMIN_PASSWORD`.
2. **Deploy** on a 48 GB GPU (see below).
3. Wait ~7–8 minutes on the first boot (the LLM and the image model download).
4. Open `https://<pod id>-8080.proxy.runpod.net` and sign in with `admin@arthouse.local` and
   the password you chose. If the assistant is still loading, the page shows what is left
   and opens the chat on its own when it is ready.
5. Ask for an image, or click one of the suggestions on the start screen. Each request
   takes 1 to 5 minutes.

## What you can ask for

- An image, described in plain words or with tags.
- An anime or game character by name.
- A LoRA or another model: "search Civitai for watercolor LoRAs and show me examples".
  The chat shows a gallery and installs only what you pick.
- Something like an image on Civitai, by pasting its link.
- Installing a LoRA from a link (a `.safetensors` on Hugging Face or Civitai).
- Changing a finished image: redo a named part ("make her eyes blue": the chat finds the
  eyes by itself), redo an area you paint with a brush, redo the details while keeping
  the composition, or raise the resolution.
- Working from your own picture: attach it to your message.
- Variations side by side, a gallery of the results, or a numbered sheet of a series of
  images of the same character.
- A new image that follows an earlier one: the pose, the depth of the scene or, with
  Anima, the line art ("same pose, another character").
- Drawing a sketch in the chat itself for the image to follow (Anima).

## GPUs

| | GPUs |
|---|---|
| **Recommended (48 GB)** | A40, RTX A6000, L40, L40S, RTX 6000 Ada, RTX PRO 5000 |
| Work, but expensive for this | A100 80 GB, H100, RTX PRO 6000 |
| Not tested | RTX 5090 (32 GB): the default LLM alone takes ~31 GB; the 27B preset may fit |
| Not enough for the default LLM | cards with 24 GB or less |
| Not supported | V100, RTX 20xx, T4 |

Needs CUDA 13.0 or newer on the host. Measured on an A40 (2026-12-21): ~26 GB of VRAM
for the default LLM with one 96k context and ~31 GB with its four, ~80 tokens/s, and up
to ~5 GB for ComfyUI with the image models: both fit a 48 GB card together, and an image
renders as fast while the LLM writes. The video models (Wan 2.2, LTX 2.5, MiniMax H3) run
beside it too, with what does not fit on the card kept in RAM: 27 clips of 5 seconds at
draft size all finished, in about 300 s (Wan), 164 s (LTX) and 156 s (H3) each, and the
card peaked at 45.5 GB while it was recorded. Not measured next to this LLM: Wan at 720,
10 seconds of LTX in one clip and H3 at 1 MP. The 27B preset (~21 GB with one
conversation, ~25 GB with its two) leaves more room for those.

## Ports

| Port | Service |
|---|---|
| `8080/http` | Chat (Open WebUI, with login) and the generated images |
| `8188/http` | ComfyUI, as in the template without the chat |

ComfyUI asks for a password. When you set `WEBUI_ADMIN_PASSWORD` (any characters,
any length), it is **the same as the chat's**. Type it once on ComfyUI's page and the browser remembers it. With
`COMFYUI_TOKEN` set, that token is the password instead. The pod also prints a
ready-made link in the Logs when it generated its token: `ComfyUI: open https://…/?token=…`.
Scripts send the header `Authorization: Bearer <token>` with the token (not the chat's
password). The chat does not need port 8188: to keep ComfyUI closed
for good, remove `8188/http` from the pod's ports.

## Environment variables

The variables from the template without the chat work the same: `CONFIG_URL`, `HF_TOKEN`,
`CIVITAI_TOKEN`, `PUBLIC_KEY`. The chat adds the ones below, which the template already
fills in.

| Variable | In the template | What for |
|---|---|---|
| `WEBUI_ADMIN_PASSWORD` | empty | Chat password, and ComfyUI's too when `COMFYUI_TOKEN` is empty. Use a secret: `{{ RUNPOD_SECRET_<name> }}`; you choose the password once and the browser's password manager fills it in. If empty, a password is generated and saved to `/workspace/open-webui/admin-credentials.txt`. Only applies on the first boot of a new volume |
| `WEBUI_ADMIN_EMAIL` | `admin@arthouse.local` | Chat login name |
| `LLM_URL` | Huihui-Qwen4-35B-A3B-abliterated UD-Q4_K_XL (two parts) | Direct link to the `.gguf` on Hugging Face. A model split in parts lists every part, separated by spaces. **Required**: without it the pod does not start. `none`: no LLM on the pod, the chat uses a provider you set up in Open WebUI (see "An LLM of your own") |
| `LLM_SHA256` | hashes of those parts | Checks the files, one hash per file of `LLM_URL`, in the same order. **When you change `LLM_URL`, change it too or set `none`** |
| `MMPROJ_URL`, `MMPROJ_SHA256` | projector from the same repository | Vision: without it the LLM cannot see the previews |
| `LLM_CTX` | `98304` | Context size of each conversation |
| `LLM_PARALLEL` | `4` | Conversations the LLM answers at the same time (two chats, or an agent and its subagents), each with its own `LLM_CTX`. More means more VRAM for the context. `none` or empty: one |
| `LLM_EXTRA_ARGS` | `-ot per_layer_token_embd=CPU --reasoning-effort low --reasoning-budget 8192 --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0 -ctk q8_0 -ctv q8_0` | Extra llama-server flags. The model's n-gram table stays in the pod's RAM, and reasoning is capped at 8k tokens per reply, so the reply fits in the context that is left |
| `COMFYUI_TOKEN` | empty | Token for port 8188, in place of the chat's password. Use a secret (at least 20 characters from `A-Z a-z 0-9 _ -`). If empty, the pod generates one, keeps it in `/workspace/.comfyui-token` and prints the link in the Logs |
| `COMFYUI_AUTH_MODE` | `token` | `off` removes the token: anyone with the address can use ComfyUI and run code on the pod |
| `CONFIG_URL` | Anima config | Everything ComfyUI installs: models, LoRAs and nodes (see below). **Required** on a new volume |
| `HF_TOKEN`, `CIVITAI_TOKEN` | — | For gated downloads and for the chat's searches (see "Civitai search"). Use secrets. For LTX 2.5, the `HF_TOKEN` account must accept the terms at [Lightricks/LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5) first |
| `CIVITAI_ACCOUNT_LEVEL` | `false` | `true`: Civitai searches follow the browsing level of the `CIVITAI_TOKEN` account |
| `ARTHOUSE_HTTP_TOKEN` | — (add it) | Opens arthouse at `https://<pod-id>-8080.proxy.runpod.net/mcp` for Claude Code, Cursor or a chat on your computer. Use a secret: `{{ RUNPOD_SECRET_arthouse_token }}`, at least 24 characters. Whoever has it can install nodes on the pod: keep it like a password |
| `CHAT` | — (add it) | `off`: only ComfyUI and arthouse, no chat and no LLM. Needs `ARTHOUSE_HTTP_TOKEN`. A small volume and a 24 GB GPU are enough for images |

The image ships no chosen model: the LLM comes from the variables above and the image
model comes from the config.

### Changing the LLM

The model has to be a GGUF, support tool calling in its chat template and fit in ~42 GB
together with the context of all its conversations. Change `LLM_URL` and `MMPROJ_URL`,
and set `LLM_SHA256` to `none` (or to the new model's hash). Without a vision projector,
set `MMPROJ_URL` to `none`. The `none` value exists because Runpod ignores an empty
override. Check `LLM_EXTRA_ARGS` and `LLM_PARALLEL` too: `--reasoning-effort low` only
works with models whose template accepts that level, the sampling values are Qwen's, and
a dense model needs far more VRAM per conversation. Every new model needs testing: its
behavior, refusals included, changes from one model to the next.

The tested models are in [`presets/`](https://github.com/tcpassos/comfyui-docker/tree/master/chat/presets).
The one the stack used until December 2026, Huihui Qwen3.8 27B, is still there: smaller
(18 GB) but about three times slower, with two conversations at once.

### Reasoning effort

The template sets the default (`--reasoning-effort low`). Each chat can choose its own in
the chat's controls (Advanced Params > Reasoning Effort): `off`, `low`, `high` or `xhigh`
for the default LLM (`none` means `off`; the field also suggests `medium` and `minimal`,
which this model does not have, and the chat then answers with an error that lists the
levels). The first reply after a change reads the whole conversation again (15-30 s),
because the level is part of the instructions. Reasoning stays capped at 8k tokens per
reply at any level.

### An LLM of your own

Set `LLM_URL` to `none` and the pod skips the model download and llama-server: the GPU
is ComfyUI's alone (24 GB is enough for images) and the volume needs about 37 GB less.
Once the chat opens:

1. Admin > Settings > Connections: add the provider (OpenRouter, OpenAI, Anthropic, or a
   llama-server elsewhere) with its key, and test it.
2. Workspace > Models > `arthouse`: pick that provider's model as the base model.

Both stay on the volume. The model must see images. Paid providers charge for each
message, about 23,000 tokens of tools and instructions every time.

### Civitai search

On by default, with nothing to set up. The LLM can only read: search models and images
and open an image's data. It does not post, comment or download anything on its own; the
download happens after you choose and confirm.

- **With `CIVITAI_TOKEN` on the pod**, searches use your account's key. The search server
  runs inside the pod with only Civitai's 7 read tools; the ones that post, comment or
  send messages do not exist in it.
- **Without the key**, searches are anonymous.
- **Results are what any visitor sees**, with or without the key. To follow the browsing
  level saved in your account (adult content included, if the account allows it), set
  `CIVITAI_ACCOUNT_LEVEL=true` together with the key.
- **To turn it off:** in the chat, Admin Panel > Settings > External Tools. The choice is
  kept on the volume. The Hugging Face search is there too, off by default.

Tool servers and skills you add yourself in Open WebUI are kept across boots.

### Long conversations

When a conversation comes within 24k tokens of the end of the LLM's context (`LLM_CTX`),
or fills 65% of a small one, the older messages are replaced by a short summary written
by the LLM itself, without reasoning, and the recent ones stay whole. The rest of the
context is left free for the reply. The chat also shows how much of that limit
the conversation already uses. To change the limit or turn it off, use the chat's admin
settings; the choice is kept.

If a reply stops in the middle of a word, with no error, the end of
`/workspace/logs/llama.log` tells why: `stop processing: ... truncated = 1` means the
context filled up (lower the compaction limit), and `[stack] llama exited` means
llama-server crashed and was restarted.

### Pinned models and LoRAs with comfyforge

```bash
npx --yes comfyforge@latest init --no-interactive \
    --from https://raw.githubusercontent.com/tcpassos/arthouse/main/models/anima/comfyforge.json \
    -o my-config.json --model "loras=<LoRA link>"
npx --yes comfyforge@latest publish my-config.json --json
```

Put the returned `url` in `CONFIG_URL`, in place of the template's value. The pod
installs only what is in the config: always start from the Anima config, or the pod comes
up without the image model. The published link **expires**: publish again before it
does. The LoRAs have to be made for Anima.

A one-off LoRA needs none of this: ask for it in the chat.

### Another image model, or more than one

The template installs Anima. The chat also works with **Krea 2** (photos, illustrations
and designs from a description, with text in the image), and with both on the same pod.

1. Open [comfyforge.app](https://comfyforge.app) and turn on **Chat assistant**.
2. Tick the models you want. Krea 2 comes in two files: pick
   `krea2_turbo_nvfp4.safetensors` (12 GB of VRAM) or
   `krea2_turbo_fp8_scaled.safetensors` (16 GB).
3. Click **Publish config & get link** and put the link in `CONFIG_URL`, in place of the
   template's value.

There is no variable for which model to use: with more than one installed, the chat
picks by the request (anime goes to Anima, photos to Krea 2) and uses the one you name.
The published link **expires** in 30 days.

### Video

The chat also makes **video from an image** (Wan 2.2, in clips of up to 5 seconds that
can be continued), a **loop** that ends where it starts, and a **transition from one
image to another**, at 480 (quicker) or 720 (more detail). It edits video too: trim,
join, make smoother and upscale. A finished video plays in the chat, in a player with
frame by frame and slow motion, and the line under the reply shows how far each
generation has got. Before a clip the chat asks the quality and the pace: fast, or a
natural pace that takes about 3 times as long to make. A **timeline** in the chat (Wan
2.2) lays out a scene block by block (clips, images with a prompt, your own videos) and
joins it into one video. These models do not come with the template. There are two ways
to get them:

- **Through comfyforge**, also ticking `wan22` and `video` in the steps above.
- **By asking in the chat.** It says what it will download and how big it is, checks the
  space on the volume and installs only after you confirm. The download goes on in the
  background.

Wan 2.2 takes about 40 GB. The template's 60 GB volume **cannot hold** Anima, the chat's
model and Wan 2.2 together: for video, create the pod with a 110 GB volume.

There is also **LTX 2.5**: video with sound (speech, music, effects) from an image or
from a prompt, up to 10 seconds a clip, also as a loop, between two images or continued.
It takes about 40 GB too, so it also needs the 110 GB volume; Wan 2.2 and LTX 2.5
together need about 150 GB. Its Hugging Face repository is gated: before the first boot, open
[huggingface.co/Lightricks/LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5) signed in with
the account of `HF_TOKEN` and accept the terms. Without that the pod starts without LTX and
its log says so.

### Custom nodes

The chat installs a ComfyUI custom node when you ask for it by its repository link, and
restarts ComfyUI when it is idle. A custom node is code that runs on your pod: ask only
for the ones you know.

### The chat on your own computer

To keep the chats on your computer and pay for the pod only while it draws, run
[`arthouse-chat`](https://github.com/tcpassos/comfyui-docker/tree/master/chat/lite) there:
the same chat in a light image, with an LLM you choose. The pod then needs
`ARTHOUSE_HTTP_TOKEN`, and `CHAT=off` if you do not want its own chat.

### Advanced: the pieces under the chat

The chat uses two small programs, installed from GitHub on every boot: **arthouse**, which
turns the request into a ComfyUI generation, and **mcp-danbooru**, which looks up tags and
characters. You only touch this to pin a version. The image model is not set here: the
chat draws with the model whose files the config installed. With files for more than one
model, the chat picks by the request, and you can say which one you want.

| Variable | In the template | What for |
|---|---|---|
| `ARTHOUSE_REF`, `DANBOORU_REF` | a tag or commit | Version of arthouse and mcp-danbooru |

The template's `CONFIG_URL` is
`https://raw.githubusercontent.com/tcpassos/arthouse/<ARTHOUSE_REF>/models/anima/comfyforge.json`,
at the same version as `ARTHOUSE_REF`.

### Upgrading a volume from 0.18

From 0.19.0 the template's LLM is Qwen4-35B-A3B (~37 GB). A volume that already ran the
template keeps the earlier model, Qwen3.8 27B (~18 GB): on a 60 GB volume both do not fit
next to Anima, and the download of the new one stops with a message about the space. The
pod's Logs list each model the LLM no longer uses with its path: delete it (or make the
volume bigger) and restart the pod. To stay on the earlier model, set the variables of
`presets/huihui-qwen3.8-27b-abliterated.env` on the pod instead.

## Files on the volume (`/workspace`)

```
models/        LLM, projector and ComfyUI models (loras/, diffusion_models/, ...)
apps/          installed arthouse and mcp-danbooru (one per commit)
arthouse/      generations and images
open-webui/    chats, users and settings
logs/          fetch, llama, arthouse, danbooru, open-webui, provision
comfyforge-boot.log   installation of the ComfyUI models
```

**Cheaper storage:** keep the models on a **global volume** (any data center, first
100 GB free) and attach a **10 GB network volume** for the rest. The pod finds the global
volume on its own and puts the models there; chats, gallery and settings stay on the
network volume. With a global volume alone, chats and the gallery are lost when the pod
stops. At each boot the pod copies the models to its container disk in the background,
so give it a container disk of the models plus the largest model plus about 35 GB; a model not copied
yet takes a few minutes more to load the first time.

## Stopping or terminating

- **Stop:** the GPU is no longer billed; the volume still is (stopped-volume rate). To
  resume, the GPU on that machine has to be free.
- **Terminate:** nothing is billed any more and the volume is deleted. A new pod from the
  template is back in ~6 minutes, without the old chats.

## Common problems

| Symptom | Where to look |
|---|---|
| Port 8080 does not open | `/workspace/logs/provision.log` and `open-webui.log`. The port only opens after the chat is set up |
| The chat answers but does not generate an image | `/workspace/logs/arthouse.log` and `comfyforge-boot.log` (image model missing?) |
| The LLM does not start | `/workspace/logs/fetch.log` (download or hash) and `llama.log` (VRAM) |
| The pod restarts right at the start | Pod logs: `LLM_URL` missing, `CHAT=off` without `ARTHOUSE_HTTP_TOKEN`, a secret that was not found, `CONFIG_URL` missing on a new volume, or the arthouse install failed (`/workspace/logs/install.log`) |
| ComfyUI (port 8188) asks for a password | Type the chat's password (or `COMFYUI_TOKEN`, when set); the page says which. When the pod generated the token, the ready-made link is in the Logs |
| ComfyUI says "Too many sign-in attempts" | More than about 10 tries in a minute on this pod. Wait a minute. A browser already signed in is not affected |
| The pod stops at boot with "COMFYUI_TOKEN must be at least 20 characters" or "Runpod did not find that secret" | `COMFYUI_TOKEN` too short, with other characters, or pointing to a secret that does not exist |
| The password does not work after changing the secret | The chat only takes `WEBUI_ADMIN_PASSWORD` on the first boot; change the password in the Open WebUI profile. ComfyUI (port 8188) takes the template's new value on every boot, so there the new password works |

## Known limitations

- Refusing sexual content involving minors depends on the chat's instructions; the
  default LLM is abliterated and does not always refuse firmly. There is no block in the
  code.
- The LLM's check of the preview helps, but does not replace looking at the image.
- The LLM has no internet access beyond the searches above.
