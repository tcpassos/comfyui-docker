# arthouse-chat

The chat of [comfyui-cloud-chat](../README.md) on its own, for a computer without a big
GPU: Open WebUI runs on your computer, and a pod does the drawing.

```
your computer                                         pod (comfyui-cloud-chat, CHAT=off)
browser ── localhost:3000 ── Open WebUI ──MCP, token──> :8080/mcp  arthouse ──> ComfyUI
                               ├─ mcp-danbooru, Civitai search (in the same container)
                               └─ LLM_BASE_URL ──> an LLM on this computer, or an API
```

The image has no CUDA, no ComfyUI and no LLM. It is the same Open WebUI as on the pod,
with the same patches and arthouse already set up. Chats stay on your
computer and open with the pod off; only drawing needs the pod.

## Start

1. **The pod.** Deploy comfyui-cloud-chat with `CHAT=off` (comfyforge.app writes it in the
   config when you choose your own app) and `ARTHOUSE_HTTP_TOKEN` from a Runpod secret ([how](../README.md#arthouse-for-a-client-outside-the-pod)). Its arthouse
   must be the one of this release or newer.
2. **Docker.** Install [Docker Desktop](https://docs.docker.com/desktop/) (with Docker
   Compose 2.30 or newer). Put
   `compose.yaml` and `.env.example` of this folder in a folder of yours, copy
   `.env.example` to `.env`, and fill in the pod's address, the token and the LLM.
3. `docker compose up -d`, then open <http://localhost:3000>. The login is
   `admin@arthouse.local` with your `WEBUI_ADMIN_PASSWORD`, or the one in
   `docker compose exec chat cat /data/open-webui/admin-credentials.txt`.

A new pod has a new address: change `ARTHOUSE_MCP_URL` and run `docker compose up -d`
again. Pictures in older chats are links to the pod they were made on, and open only
while that pod is on.

With the pod off, the chat still opens. On a first start arthouse's
instructions are then missing, and its skill in Workspace > Skills says so; they are asked
for once a minute and arrive by themselves when the pod answers. Afterwards they are read again each time
the container starts, so restart it after updating the pod.

## The LLM

Any server with the OpenAI API works, with a model that **sees images** and **calls
tools**. `.env` names the first one, and changing it there changes the chat's connection on
the next `docker compose up -d`. Add more in the chat itself, in Admin > Settings >
Connections, and switch between them in any conversation: all of them have arthouse
([Any LLM in the chat](../README.md#any-llm-in-the-chat)).

| | `LLM_BASE_URL` | Good to know |
|---|---|---|
| An API | the provider's address, ending in `/v1` | `LLM_ALIAS` is the model's name there. The instructions and tools (about 20,000 tokens) go with every call: a provider with prompt caching costs much less, and so does a smaller `LLM_CTX` |
| A serverless endpoint of yours | the endpoint's address, ending in `/v1` | Paid while it runs; the first reply after a pause waits for it to start |
| This computer | `http://host.docker.internal:8000/v1` | Free, but it needs the computer's memory almost to itself (below) |

### On this computer (Windows)

`llama-server.bat` starts [llama.cpp](https://github.com/ggml-org/llama.cpp/releases)
(v1.2.0, build b13368 or newer, the CUDA zip and its `cudart` zip in one folder) with the settings below. It reads
the same `.env`, where you set the folder of llama.cpp and the model's files. Set
`LLM_API_KEY` too: without a key, a web page open in your browser could use the LLM.

The model is the pod's default,
[Qwen4-35B-A3B abliterated, `unsloth/UD-IQ3_XXS`](https://huggingface.co/huihui-ai/Huihui-Qwen4-35B-A3B-abliterated-GGUF/tree/main/unsloth/UD-IQ3_XXS)
(two files, 28.7 GB, side by side) and `unsloth/mmproj-BF16.gguf`. Measured on 2026-12-21
on an RTX 3070 8 GB limited to 100 W, with a Ryzen 5 9600X and 32 GB of DDR5-4800:

- It writes about 30 tokens a second. Alone on the computer, the first message reads the
  instructions in 12 to 17 s; the next ones start in about a second, and now and then it reads them again.
- In 14 test requests with simulated tool results it always chose a sensible tool and
  made no malformed call.
- **Memory is the limit, so give Docker less of it.** By default Docker Desktop may take
  half of the computer's memory, and with 32 GB the first message ran out of it. Put this
  in `%UserProfile%\.wslconfig` (it applies to everything that runs in WSL), run
  `wsl --shutdown` and open Docker again; the chat itself uses about 1 GB:

  ```
  [wsl2]
  memory=4GB
  ```

  With that, the whole path worked with a pod: a drawing, an edit and a question about an
  attached picture. The first message took about 50 s to be read and the next ones 3 s,
  and it wrote 20 to 29 tokens a second. Free memory still went down to 0.2 GB for
  moments, since Windows keeps the model's file in it. A long
  conversation (47,000 tokens) with a browser open ran short of memory even without
  Docker. ComfyUI does not fit beside it.

If the computer becomes slow, use an API or a serverless endpoint instead.

## Pictures you attach

The LLM sees a picture attached in the chat, but arthouse, on the pod, cannot open it. To
edit one, ask for it: the chat shows arthouse's page for choosing a picture, and the
browser sends the file straight to the pod.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `ARTHOUSE_MCP_URL` | none, **required** | `https://<pod id>-8080.proxy.runpod.net/mcp` |
| `ARTHOUSE_HTTP_TOKEN` | none, **required** | The pod's token |
| `LLM_BASE_URL` | none, **required** | Where the LLM answers |
| `LLM_API_KEY` | none | Its key |
| `LLM_ALIAS` | `arthouse-llm` | The model's name there |
| `LLM_CTX` | `98304` | Context of a conversation with this LLM; older messages are summarised near its end |
| `WEBUI_ADMIN_PASSWORD`, `WEBUI_ADMIN_EMAIL` | generated, `admin@arthouse.local` | The login. The password sets the admin's on the first start, and the setup signs in with it on every start: after changing it in the chat, change it here too, or changes to this file stop reaching the chat (the log says so) |
| `CHAT_PORT` | `3000` | The chat's port on this computer |
| `CIVITAI_TOKEN`, `HF_TOKEN`, `CIVITAI_ACCOUNT_LEVEL` | none, none, `false` | As on the pod |

**Security.** `.env` holds a token that runs code on the pod: keep it out of git and of
synced folders such as OneDrive. The chat's port only answers this computer.

## Moving the chats of a pod here

Open WebUI's database only moves to the same or a newer version: use the image of the
pod's release, or a newer one, and the other way round on the way back.

1. Restart the pod with `CHAT=off`, so nothing writes to the database.
2. In the pod's terminal: `tar czf /workspace/owui.tgz -C /workspace open-webui`, then
   `runpodctl send /workspace/owui.tgz`. On this computer, `runpodctl receive <code>`.
3. In the folder with `owui.tgz`, with the chat stopped (`docker compose down`) and
   **before its first start**, since this overwrites the chats in the volume (in
   PowerShell; in the Command Prompt write `%cd%` for `${PWD}`):

   ```
   docker run --rm -v arthouse-chat:/data -v "${PWD}:/in" --entrypoint tar tcpassos/arthouse-chat xzf /in/owui.tgz -C /data
   ```
4. Set `WEBUI_ADMIN_PASSWORD` to the pod's chat password and start the chat. Its setup
   points the volume at the pod's arthouse and at your LLM. If you had made another LLM
   the default on the pod, it stays so: pick yours in the chat. Then delete both copies of
   `owui.tgz`: they hold your account and the chat's secret key.

## Build

```
docker build -f chat/lite/Dockerfile -t tcpassos/arthouse-chat:<version> chat
```

The context is `chat/`: this image and the pod's share `install-open-webui.sh`, `patches/`,
`run-open-webui.sh` and `provision-webui.py`. Build arguments: `OPEN_WEBUI_VERSION`,
`ARTHOUSE_REF`, `DANBOORU_REF`; keep them the same as the pod image's of the release.
