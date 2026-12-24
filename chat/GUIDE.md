# Using the chat template

The longer guide to the Runpod template **ComfyUI One-Click Deploy + Chat**. The
[template's own text](TEMPLATE_README.md) has what you need to start a pod, and the
[image's README](README.md) explains how the image works.

## Another image model, or more than one

The template installs Anima. The chat also works with **Krea 2** (photos, illustrations
and designs from a description, with text in the image), and with both on the same pod.

1. Open [comfyforge.app](https://comfyforge.app) and turn on **Chat assistant**.
2. Tick the models you want. Krea 2 comes in two files: pick
   `krea2_turbo_nvfp4.safetensors` (8 GB of VRAM) or
   `krea2_turbo_fp8_scaled.safetensors` (16 GB).
3. Click **Publish config & get link** and put the link in `CONFIG_URL`, in place of the
   template's value.

There is no variable for which model to use: with more than one installed, the chat
picks by the request (anime goes to Anima, photos to Krea 2) and uses the one you name.
The published link **expires** in 30 days.

A version of a model from Civitai or Hugging Face can take a model's place from the chat:
paste its link and ask to use it. After a try, the chat can delete the old one to free the
room. With the models on a Global volume, the next pod starts with the same choice.

When an image comes out with a look you like, ask the chat to keep it as a style and give
it a name. The style holds that image's model file, steps, cfg, its LoRAs (except those
of a saved character, place or thing) and the negative prompt, when the model used one. Name
it in a later request to use them again on another subject.

## Video

The chat also makes **video from an image** (Wan 2.2, in clips of up to 5 seconds that
can be continued), a **loop** that ends where it starts, and a **transition from one
image to another**, at 480 (quicker) or 720 (more detail). It edits video too: trim,
join, make smoother and upscale. A finished video plays in the chat, in a player with
frame by frame and slow motion, and the line under the reply shows how far each
generation has got. A clip starts as soon as you ask, as a draft unless you say otherwise.
After it the chat offers a larger size, with about how long it takes; made again, the clip
comes out with other movement. With Wan 2.2 you can ask for the fast pace, which is quicker
to make and moves a little slowly. A **timeline** in the chat lays out a scene block by
block (clips, images with a prompt, your own videos) and joins it into one video. These
models do not come with the template. There are two ways
to get them:

- **Through comfyforge**, also ticking `wan22` and `video` in the steps of
  [Another image model](#another-image-model-or-more-than-one).
- **By asking in the chat.** It says what it will download and how big it is, checks the
  space on the volume and installs only after you confirm. The download goes on in the
  background.

Wan 2.2 takes about 40 GB. The template's 60 GB volume **cannot hold** Anima, the chat's
model and Wan 2.2 together: for video, create the pod with a 110 GB volume.

There is also **LTX 2.5**: video with sound (speech, music, effects) from an image or
from a prompt, up to 10 seconds a clip, also as a loop, between two images, through an
image at a moment inside the clip, or continued.
It takes about 40 GB too, so it also needs the 110 GB volume; Wan 2.2 and LTX 2.5
together need about 150 GB. Its Hugging Face repository is gated: before the first boot, open
[huggingface.co/Lightricks/LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5) signed in with
the account of `HF_TOKEN` and accept the terms. Without that the pod starts without LTX and
its log says so.

**MiniMax H3** makes the same kinds of video with sound, 5 to 15 seconds a clip. It takes
about 37 GB. Read its
[licence](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) first: it does not
cover the European Union, the United Kingdom, South Korea or the United States.

## Custom nodes

The chat installs a ComfyUI custom node when you ask for it by its repository link, and
restarts ComfyUI when it is idle. A custom node is code that runs on your pod: ask only
for the ones you know.

## Civitai search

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

## Long conversations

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

## Reasoning effort

The default LLM starts at `low` (`--reasoning-effort low`). Each chat can choose its own in
the chat's controls (Advanced Params > Reasoning Effort): `off`, `low`, `high` or `xhigh`
for the default LLM (`none` means `off`; the field also suggests `medium` and `minimal`,
which this model does not have, and the chat then answers with an error that lists the
levels). The first reply after a change reads the whole conversation again (15-30 s),
because the level is part of the instructions. Reasoning stays capped at 8k tokens per
reply at any level.

## Changing the LLM

The model has to be a GGUF, support tool calling in its chat template and fit in ~42 GB
together with the context of all its conversations.

The easy way is [comfyforge.app](https://comfyforge.app): turn on **Chat assistant**, pick a
tested model under **Chat model**, or paste the link of another one, and publish. The model
goes in the config, so `CONFIG_URL` is the only variable to change.

You can also set it on the pod, which then ignores the config's model. Set `LLM_URL`, and
`MMPROJ_URL` for a model that sees images. A model split in parts lists every part in
`LLM_URL`, separated by spaces; `LLM_SHA256`, optional, takes one hash per part in the same
order. `LLM_CTX` is the context of each conversation: set it to `98304`, because the default
of 32768 is almost all taken by the chat's instructions. `LLM_PARALLEL` is how many
conversations the LLM answers at the same time, each with its own `LLM_CTX`; a dense model
needs far more VRAM for each. `LLM_EXTRA_ARGS` takes other llama-server flags; in the
presets', `--reasoning-effort low` only works with models whose template accepts that level,
and the sampling values are Qwen's. Every new model needs testing: its behavior, refusals included, changes
from one model to the next.

The tested models are in [`presets/`](https://github.com/tcpassos/comfyui-docker/tree/master/chat/presets).
comfyforge.app offers them. To set one on the pod, use every variable of its file:

| Preset | VRAM | Conversations at once | Tokens a second |
|---|---|---|---|
| Qwen4 35B-A3B at 3 bits, the default | ~21 GB | 2 | ~94 (RTX A5000) |
| Inkling 2 Mini at 3 bits, the lightest | ~14 GB | 1 | ~69 (RTX A5000) |
| Qwen4 35B-A3B at 4 bits, the default until 0.21 | ~31 GB | 4 | ~80 (A40) |

Inkling writes plainer prompts than Qwen4, and weaker Portuguese.

## An LLM of your own

At comfyforge.app, choose your provider's API as the chat model, or set `LLM_URL` to `none` on
the pod. It then skips the model download and llama-server: the GPU
is ComfyUI's alone (24 GB is enough for images) and the volume needs about 30 GB less.
Once the chat opens:

1. Admin > Settings > Connections: add the provider (OpenRouter, OpenAI, Anthropic, or a
   llama-server elsewhere) with its key, and test it.
2. Pick one of its models in the message box.

The provider stays on the volume. This also works beside the pod's own LLM: any LLM in the
chat's selector can draw. The model must see images and call tools. Paid providers charge for each
message, about 23,000 tokens of tools and instructions every time.

## VRAM of the default LLM

Measured alone on an RTX A5000 (2026-12-23): ~21 GB of VRAM for the default LLM with its
two 96k contexts, ~94 tokens/s for one conversation and ~55 for each of two that write at
once. Its n-gram table takes up to ~11 GB of the pod's RAM.

Next to ComfyUI, the measures are of the 4-bit version, the default until 0.21, on an A40
(2026-12-21): ~31 GB for the LLM with four contexts, and up to ~5 GB for ComfyUI with the
image models. Both fit a 48 GB card together, and an image renders as fast while the LLM
writes. The video models (Wan 2.2, LTX 2.5, MiniMax H3) run beside it too, with what does not fit on
the card kept in RAM: 27 clips of 5 seconds at draft size all finished, in about 300 s
(Wan), 164 s (LTX) and 156 s (H3) each, and the card peaked at 45.5 GB while it was
recorded. Longer or larger clips finished too: 5 seconds of H3 at 1 MP in 5 min 49 s, 10
seconds of LTX in 3 min 55 s and 5 seconds of Wan at 720p in 15 min 38 s. The current default leaves about 10 GB more of the card to them.

## The chat on your own computer

To keep the chats on your computer and pay for the pod only while it draws, run
[`arthouse-chat`](https://github.com/tcpassos/comfyui-docker/tree/master/chat/lite) there:
the same chat in a light image, with an LLM you choose. The pod then needs
`ARTHOUSE_HTTP_TOKEN`, and `CHAT=off` if you do not want its own chat.

## ComfyUI's password

ComfyUI asks for a password. When you set `WEBUI_ADMIN_PASSWORD` (any characters, up to
3,000 bytes), it is **the same as the chat's**. Type it once on ComfyUI's page and the browser
remembers it. With `COMFYUI_TOKEN` set, that token is the password instead. The pod also
prints a ready-made link in the Logs when it generated its token: `ComfyUI: open
https://…/?token=…`. Scripts send the header `Authorization: Bearer <token>` with the
token (not the chat's password). The chat does not need port 8188: to keep ComfyUI closed
for good, remove `8188/http` from the pod's ports.

## Cheaper storage

Keep the models on a **global volume** (any data center, first 100 GB free) and attach a
**10 GB network volume** for the rest. The pod finds the global volume on its own and puts
the models there; chats, gallery and settings stay on the network volume. With a global
volume alone, chats and the gallery are lost when the pod stops. At each boot the pod
copies the models to its container disk in the background; a model not copied yet takes a
few minutes more to load the first time. The chat's LLM does not go to the global volume:
each new pod downloads it (~30 GB) to the container disk. So give the pod a container disk
of the LLM plus the models plus the largest model plus about 35 GB. A pod made with the
template's 40 GB has no room for the LLM: raise its container disk before you attach a
global volume.

## Pinned models and LoRAs with comfyforge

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

## Upgrading a volume that has an earlier LLM

The default LLM is Qwen4-35B-A3B at 3 bits (~30 GB). A volume that already ran the
template keeps the earlier one: Qwen4 at 4 bits (~37 GB, 0.19 to 0.21) or Qwen3.8 27B
(~18 GB, up to 0.18). On a 60 GB volume the 4-bit Qwen4 and the new one do not fit next to
Anima (the 27B does, with little to spare), and the download stops with a message about
the space. The pod's Logs list each model the LLM no longer uses with its path: delete it (or make the
volume bigger) and restart the pod. To stay on the earlier model, set the variables of
its file on the pod instead: [Qwen4 at 4 bits](presets/huihui-qwen4-35b-a3b-abliterated.env)
or [Qwen3.8 27B](presets/huihui-qwen3.8-27b-abliterated.env); the second is no longer in the list above.

## Advanced: the pieces under the chat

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
