# ComfyUI One-Click Deploy + Chat

The **ComfyUI One-Click Deploy** template, with a chat that draws. ComfyUI is the same as
before, on port 8188. The chat is on port 8080: you describe the scene in plain words; the
LLM writes the prompt, renders the image in ComfyUI, checks the preview and fixes what
came out different.

Image: `tcpassos/comfyui-cloud-chat:0.24.0`, built on `tcpassos/comfyui-cloud`.
This page has what you need to start. The rest is in the
[full guide](https://github.com/tcpassos/comfyui-docker/blob/master/chat/GUIDE.md).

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

- An image, described in plain words or with tags, or an anime or game character by name.
- A LoRA or another model: "search Civitai for watercolor LoRAs and show me examples".
  The chat installs only what you pick. A direct link works too.
- Something like an image on Civitai, by pasting its link.
- Changing a finished image: redo a named part ("make her eyes blue"), redo an area you
  paint with a brush, redo the details, or raise the resolution.
- Working from your own picture: attach it to your message.
- Variations side by side, or a numbered sheet of images of the same character.
- A new image that follows the pose or the depth of an earlier one or, with Anima, its
  line art or a sketch you draw in the chat.
- A look that came out well, kept by name and used again in other images.
- Another version of a model, from its Civitai or Hugging Face link, in the place of the
  one the pod came with.
- Video, once a video model is installed (see below).

## GPUs

| | GPUs |
|---|---|
| **Recommended (48 GB)** | A40, RTX A6000, L40, L40S, RTX 6000 Ada, RTX PRO 5000 |
| Work, but expensive for this | A100 80 GB, H100, RTX PRO 6000 |
| Not tested | RTX 5090 (32 GB): the default LLM takes ~21 GB, and the rest is left for the images |
| Not enough for the default LLM and the images | cards with 24 GB or less; the lighter LLM (~14 GB) may fit ([how](https://github.com/tcpassos/comfyui-docker/blob/master/chat/GUIDE.md#changing-the-llm)) |
| Not supported | V100, RTX 20xx, T4 |

Needs CUDA 13.0 or newer on the host.

## Ports

| Port | Service |
|---|---|
| `8080/http` | Chat (Open WebUI, with login) and the generated images |
| `8188/http` | ComfyUI. It asks for a password: the same as the chat's, when you set one |

The chat does not need port 8188: to keep ComfyUI closed, remove `8188/http` from the
pod's ports.

## Environment variables

The template already fills in what it needs. The config in `CONFIG_URL` can name the chat's
LLM; without one there, the default LLM runs. These are the ones you may want to change:

| Variable | What for |
|---|---|
| `WEBUI_ADMIN_PASSWORD` | Password of the chat and of ComfyUI. Best as a secret: `{{ RUNPOD_SECRET_<name> }}`. If empty, the chat's is generated and saved to `/workspace/open-webui/admin-credentials.txt`, and ComfyUI gets its own token (a link in the Logs). The chat only reads it on the first boot of a new volume |
| `CONFIG_URL` | What the pod installs: models, LoRAs, nodes and the chat's LLM. The template installs Anima and the default LLM. **Required** on a new volume |
| `HF_TOKEN`, `CIVITAI_TOKEN` | For gated downloads and for the chat's Civitai searches. Use secrets |
| `CIVITAI_ACCOUNT_LEVEL` | `true`: Civitai searches follow the browsing level of the `CIVITAI_TOKEN` account |
| `LLM_URL` | Only to use an LLM other than the config's: direct link to its GGUF. `none`: no LLM on the pod, and you connect a provider in the chat's settings ([how](https://github.com/tcpassos/comfyui-docker/blob/master/chat/GUIDE.md#an-llm-of-your-own)) |
| `LLM_SHA256`, `MMPROJ_URL`, `MMPROJ_SHA256`, `LLM_CTX`, `LLM_PARALLEL`, `LLM_EXTRA_ARGS` | They describe the LLM in `LLM_URL`: set them together with it ([how](https://github.com/tcpassos/comfyui-docker/blob/master/chat/GUIDE.md#changing-the-llm)) |
| `COMFYUI_TOKEN` | Another password for ComfyUI, in place of the chat's: at least 20 characters from `A-Z a-z 0-9 _ -`. Use a secret |
| `COMFYUI_AUTH_MODE` | `off` removes ComfyUI's password: anyone with the address can run code on the pod |
| `ARTHOUSE_HTTP_TOKEN` | Opens the image tools to Claude Code, Cursor or a chat on your computer, at `https://<pod id>-8080.proxy.runpod.net/mcp`. At least 24 characters; use a secret and keep it like a password |
| `CHAT` | `off`: only ComfyUI and those tools, no chat and no LLM. Needs `ARTHOUSE_HTTP_TOKEN`. A small volume and a 24 GB GPU are enough for images |

## Other models and video

At [comfyforge.app](https://comfyforge.app), turn on **Chat assistant**, tick the models
you want, pick the chat's LLM, publish, and put the link in `CONFIG_URL` ([which files to
pick](https://github.com/tcpassos/comfyui-docker/blob/master/chat/GUIDE.md#another-image-model-or-more-than-one)). The link **expires** in 30 days. With
more than one image model, the chat picks by the request and uses the one you name.

You can also ask for a model in the chat: it says how big it is and installs it after you
confirm.

- **Krea 2:** photos, illustrations and designs, with text in the image.
- **Wan 2.2:** video from an image, loops and transitions. About 40 GB
  ([more about video](https://github.com/tcpassos/comfyui-docker/blob/master/chat/GUIDE.md#video)).
- **LTX 2.5:** video with sound, from an image or a prompt. About 40 GB. Before the first
  boot, accept the terms at
  [Lightricks/LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5) with the account of
  `HF_TOKEN`.
- **MiniMax H3:** video with sound, from an image or a prompt. About 37 GB. Its
  [licence](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) does not cover
  the EU, the UK, South Korea or the US.

The template's 60 GB volume **cannot hold** a video model: create the pod with 110 GB for
one, or 150 GB for both.

## Files on the volume (`/workspace`)

```
models/        LLM, projector and ComfyUI models (with a global volume, the LLM is on the container disk)
apps/          installed arthouse and mcp-danbooru (one per commit)
arthouse/      generations and images
open-webui/    chats, users and settings
logs/          fetch, llama, arthouse, danbooru, open-webui, provision
comfyforge-boot.log   installation of the ComfyUI models
```

To pay less for storage, keep the models on a global volume, with a larger container disk:
[how](https://github.com/tcpassos/comfyui-docker/blob/master/chat/GUIDE.md#cheaper-storage).

## Stopping or terminating

- **Stop:** the GPU is no longer billed; the volume still is. To resume, the GPU on that
  machine has to be free.
- **Terminate:** nothing is billed any more and the volume is deleted, with its chats. A
  new pod from the template is ready in ~6 minutes.

## Common problems

| Symptom | Where to look |
|---|---|
| Port 8080 does not open | `/workspace/logs/provision.log` and `open-webui.log`. The port only opens after the chat is set up |
| The chat answers but does not generate an image | `/workspace/logs/arthouse.log` and `comfyforge-boot.log` (image model missing?) |
| The LLM does not start | `/workspace/logs/fetch.log` (download or hash) and `llama.log` (VRAM) |
| The LLM's download stops for lack of space | With a global volume, the container disk is too small. Otherwise, too many models on the volume, or one that still has an earlier LLM: [what to do](https://github.com/tcpassos/comfyui-docker/blob/master/chat/GUIDE.md#upgrading-a-volume-that-has-an-earlier-llm) |
| The pod restarts right at the start | Pod logs: a mistake in the config's `chat` part, `CHAT=off` without `ARTHOUSE_HTTP_TOKEN`, a secret that was not found, a `COMFYUI_TOKEN` that is too short, `CONFIG_URL` missing on a new volume, or the arthouse install failed (`/workspace/logs/install.log`) |
| ComfyUI asks for a password | Type the chat's (or `COMFYUI_TOKEN`, when set). When the pod generated a token, the ready-made link is in the Logs |
| ComfyUI says "Too many sign-in attempts" | Wait a minute. A browser already signed in is not affected |
| The password does not work after changing the secret | The chat keeps the one from the first boot: change it in your Open WebUI profile. ComfyUI takes the new one on every boot |

## Known limitations

- Refusing sexual content involving minors depends on the chat's instructions; the
  default LLM is abliterated and does not always refuse firmly. There is no block in the
  code.
- The LLM's check of the preview helps, but does not replace looking at the image.
- The LLM has no internet access beyond the Civitai, Hugging Face and Danbooru lookups.
