#!/usr/bin/env python3
"""Set up Open WebUI for arthouse, once per volume and again on every boot (idempotent).

- creates the admin account (WEBUI_ADMIN_EMAIL / WEBUI_ADMIN_PASSWORD, or a generated
  password saved to $OWUI_DATA/admin-credentials.txt) and then closes sign-up;
- registers arthouse and mcp-danbooru as MCP tool servers, with their tokens (and, for
  an arthouse that reads chat attachments, the user's session and the chat's ids);
- registers the integrations that come with arthouse (its skills/<id>/ folders that hold
  an integration.json): a remote MCP server limited to a list of tools, plus a skill
  that tells the LLM how to use it;
- saves arthouse's own instructions as the "arthouse" skill;
- makes those tools and skills, native function calling and vision the defaults of every
  model (Admin > Settings > Models), so arthouse works with any LLM picked in the chat,
  and puts starter prompts on the empty chat screen;
- switches on Open WebUI's context compaction, for this setup's own LLM near the end of
  its context, with a summary within a length.

It runs in two places: on the pod, beside arthouse, and in the light chat image (lite/),
on a computer of the user's, with arthouse on a pod. There ARTHOUSE_SKILLS_FROM=mcp has
it read arthouse's instructions over MCP, and wait for a pod that is off.

What this script owns it rewrites on every boot. What the user set in Open WebUI is
kept: an integration switched on or off (External Tools), tool servers and skills of
their own, the model defaults and the default LLM they chose, starter prompts they edited,
and compaction and summary settings they changed.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("OWUI_INTERNAL_URL", "http://127.0.0.1:3000")
DATA = os.environ.get("OWUI_DATA", "/workspace/open-webui")
ARTHOUSE_MCP = os.environ.get("ARTHOUSE_MCP_URL", "http://127.0.0.1:8765/mcp")
ARTHOUSE_TOKEN = os.environ["ARTHOUSE_HTTP_TOKEN"]
#: Set by start.sh when the installed arthouse reads pictures attached in the chat.
SHARES_ATTACHMENTS = os.environ.get("ARTHOUSE_SHARES_ATTACHMENTS", "") == "1"
DANBOORU_MCP = os.environ.get("DANBOORU_MCP_URL", "http://127.0.0.1:8766/mcp")
# Integration servers the plugin starts as a process: the stack runs the same one
# (start.sh) and the chat reaches it here.
LOCAL_SERVERS = {"civitai": "http://127.0.0.1:8767/mcp"}
DANBOORU_TOKEN = os.environ.get("DANBOORU_HTTP_TOKEN", "")
LLM_ID = os.environ.get("LLM_ALIAS", "arthouse-llm")
#: The LLM this setup brings: the pod's own llama-server, or the one the light image's
#: .env names. Empty: the user adds a provider in Open WebUI (LLM_URL=none).
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "").strip().rstrip("/")
LLM_API_KEY = os.environ.get("LLM_API_KEY", "").strip()
#: "disk": arthouse is installed here, and its skills are files. "mcp": it is on another
#: machine, and they come as its `skill://<name>/SKILL.md` resources.
SKILLS_FROM = os.environ.get("ARTHOUSE_SKILLS_FROM", "disk").strip() or "disk"
#: Seconds between two tries of an arthouse that did not give its skills.
SKILLS_RETRY = 60
SKILL = os.environ.get("ARTHOUSE_SKILL", "/workspace/apps/arthouse/skills/generate-image/SKILL.md")
# The arthouse checkout holds the skill, and next to it the integrations: a skill folder
# with an integration.json, for a server that arthouse's .mcp.json names.
ARTHOUSE_HOME = os.path.dirname(os.path.dirname(os.path.dirname(SKILL)))
INTEGRATIONS = os.path.join(ARTHOUSE_HOME, "skills")
MCP_JSON = os.path.join(ARTHOUSE_HOME, ".mcp.json")
# Starter prompts for the empty chat screen. This runs before ComfyUI is up, so
# nothing says yet which image model is installed: they suit any of them.
STARTERS = [
    {"title": "Make an image", "detail": "describe it in your own words",
     "prompt": "Make an image of a lighthouse on a cliff at sunset, waves below."},
    {"title": "Try three styles", "detail": "of the same idea",
     "prompt": "Make three versions of a fox in a bamboo forest, each in a different style."},
    {"title": "See what is installed", "detail": "image models and LoRAs on this machine",
     "prompt": "Which image models and LoRAs are installed here?"},
]
STATE = os.path.join(DATA, "arthouse-provision.json")
# Older messages are summarised once a conversation comes within COMPACT_RESERVE tokens
# of the end of the LLM's context (LLM_CTX, the value llama-server was started with), or
# fills COMPACT_AT of it, whichever comes later. The reserve is room for a reply (its
# reasoning included, capped at 8,192 by the preset) and for the tool results of one
# round: llama-server has no context shift (off by default, and --mmproj does not allow
# it), so a reply that reaches LLM_CTX stops mid-word. A share alone would leave most of
# a large context unused; the share keeps that room in a small one.
LLM_CTX = int(os.environ.get("LLM_CTX") or 32768)
COMPACT_AT = 0.65
COMPACT_RESERVE = 24576
# That is for this setup's own LLM, in its own settings. Any other uses Open WebUI's
# threshold, which suits the 128k and more of a provider's model, unless the user sets one
# in that model's settings. No model's threshold may pass the cap, so it is out of the way.
COMPACT_OTHERS = 80000
COMPACT_CAP = 1000000
# How Open WebUI asks for the summary. Its own prompt asks for "concise, but complete"
# with no length, so each summary rewrote the last one and grew, and with it the part of
# every request that never goes away. In English, like the chat's other instructions.
COMPACTION_PROMPT = """### Task:
Write the summary of the conversation history that is being removed from the chat's
context. It replaces the previous summary; the assistant continues from it.

### Rules:
- At most 350 words, as short bullet points. Reply with the summary only: no preamble,
  no tool calls.
- Merge the previous summary in. Keep what still matters; drop what was finished or
  replaced.
- Keep exactly: generation ids, file names, the model package and LoRAs in use, the
  names of characters, styles and places, sizes and settings the user chose, the user's
  preferences and decisions, and the task in progress or the next step.
- Write one bullet "Guides to read again before the next prompt:" with each get_guide
  call to repeat, package and topic: the guides and parts read so far, and the parts
  about LoRAs or model files in use. Their text is gone, and the assistant needs it.
- Do not copy guides, tool descriptions, tool-result JSON or whole prompts: a generation
  id is enough to look a prompt up again.
- Do not invent details.

### Previous Summary:
{{PREVIOUS_SUMMARY}}

### Messages Being Compacted:
{{COMPACTED_MESSAGES}}

### Recent Messages Kept In Context:
{{RECENT_MESSAGES}}"""
# Parameters of Open WebUI's own calls to the LLM: the summary, and the few other tasks
# still on (search and image prompts), which lose nothing by them. The summary is
# written without reasoning: with it, the 27B spent minutes per summary. The prompt
# tells it not to call tools: a tool call sends Open WebUI to a slower summary without
# the prompt cache. tool_choice "none" is not used because llama-server then returns
# such a call as text, which would become the summary. max_tokens is the hard cap behind
# the prompt's word limit. Reasoning is cut with a budget of 0 tokens (llama-server ends
# it at once) rather than by switching thinking off: Qwen4's template opens with the
# effort level ("Reasoning effort is set to low."), so thinking off would rewrite the
# first tokens and the summary would read the whole conversation again instead of
# taking it from llama-server's cache. Turned off with enable_thinking=false, as up to
# 0.18, Qwen4's template even refuses the call next to the preset's effort level. The
# Admin page (Settings > Interface, System Model) shows only its known fields and
# "custom parameters", so the budget goes there, where the user can see and change it;
# Open WebUI decodes its JSON and sends it in the request's body.
SUMMARY_PARAMS = {"max_tokens": 1200,
                  "custom_params": {"reasoning_budget_tokens": "0"}}
#: The same for an LLM that is not a llama-server and may refuse that budget: the cap
#: leaves room for the reasoning the summary then has.
API_SUMMARY_PARAMS = {"max_tokens": 4096, "custom_params": {}}
#: What SUMMARY_PARAMS set up to 0.18: taken out of a volume set up then.
OLD_SUMMARY_CUSTOM = {"chat_template_kwargs": '{"enable_thinking": false}'}
DEFAULT_ADMIN_EMAIL = "admin@arthouse.local"
# The project was called easel until 0.7.0. A volume from before keeps its admin
# account, and its tool server, models and state file are replaced by the new ones.
OLD_NAME = "easel"
OLD_ADMIN_EMAIL = "admin@easel.local"

CHAT_RULES = """

## Rules for this chat
- When a result's `next` says to call `play_video`, `compare_images` or `show_images`,
  call it once. An image or video that one of them puts on screen is not also put in
  the reply; when it says there is no page or player, do what its `next` says.
- Otherwise, after a render, show the image with `![](image_url)`, using the image_url
  field that render returns; after a video, show its contact sheet with
  `![](sheet_url)` and give the video as a link, `[Watch the video](video_url)`.
- When a result says a page (the scene editor, the player) is on screen, it is: the
  user sees it. Never say this chat cannot show it.
"""
#: Added when arthouse is on another machine and cannot read this chat's attachments: without it the LLM first
#: tries `import_image`, is refused, and only then opens the page.
NO_ATTACHMENTS_RULE = """- arthouse cannot open a picture attached in this chat. To work on one, call
  `ask_for_image` right away: the user picks the picture on that page.
"""


def warn(text: str) -> None:
    print(f"[webui] warning: {text}", flush=True)


def load_state() -> dict:
    old = os.path.join(DATA, f"{OLD_NAME}-provision.json")
    if os.path.exists(old) and not os.path.exists(STATE):
        os.replace(old, STATE)
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)


def suggestion(item) -> dict | None:
    """{title, detail, prompt} -> Open WebUI's starter prompt, or None when it is bad."""
    if not isinstance(item, dict) or not str(item.get("title", "")).strip() \
            or not str(item.get("prompt", "")).strip():
        return None
    return {"title": [str(item["title"]).strip(), str(item.get("detail", "") or "").strip()],
            "content": str(item["prompt"])}


def load_integrations() -> list[dict]:
    """The integrations of this version of arthouse, one skill folder each:

      integration.json  name, tools (the only tools the chat may call), token_env
                        (variable holding its bearer token, used when set), enabled
                        (state on a new volume), suggestions ([{title, detail, prompt}])
      SKILL.md          front matter (name, description) and how to use the tools

    The server is the entry with the folder's name in arthouse's .mcp.json, the same one
    the plugin uses: its `url`, or, when the plugin starts it as a process, the address
    the stack runs that process at (LOCAL_SERVERS). A broken folder is skipped with a
    warning: the chat must still open.
    """
    found = []
    try:
        names = sorted(os.listdir(INTEGRATIONS))
        with open(MCP_JSON, encoding="utf-8") as f:
            servers = json.load(f).get("mcpServers") or {}
    except (OSError, ValueError) as exc:
        warn(f"no integrations from {ARTHOUSE_HOME}: {exc}")
        return found
    for sid in names:
        folder = os.path.join(INTEGRATIONS, sid)
        if not os.path.isfile(os.path.join(folder, "integration.json")):
            continue
        try:
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", sid) or sid in ("arthouse", "danbooru"):
                raise ValueError("the folder name is not a usable id")
            with open(os.path.join(folder, "integration.json"), encoding="utf-8") as f:
                cfg = json.load(f)
            entry, tools = servers.get(sid) or {}, cfg.get("tools")
            url = str(entry.get("url") or (entry.get("command") and LOCAL_SERVERS.get(sid)) or "")
            if not re.match(r"https?://\S+$", url):
                raise ValueError(f"no server '{sid}' the chat can reach in arthouse's .mcp.json")
            if not isinstance(tools, list) or not tools \
                    or not all(isinstance(t, str) and t for t in tools):
                raise ValueError("tools must be a list of tool names")
            with open(os.path.join(folder, "SKILL.md"), encoding="utf-8") as f:
                text = f.read()
            head, body = {}, text
            if text.startswith("---"):
                _, front, body = text.split("---", 2)
                head = {k.strip(): v.strip() for k, v in
                        (line.split(":", 1) for line in front.splitlines() if ":" in line)}
            token_env = str(cfg.get("token_env", "") or "")
            found.append({
                "id": sid, "name": str(cfg.get("name") or sid), "url": url, "tools": tools,
                "token": os.environ.get(token_env, "").strip() if token_env else "",
                "default_on": bool(cfg.get("enabled", False)),
                "suggestions": [s for s in map(suggestion, cfg.get("suggestions") or []) if s],
                "skill_name": head.get("name") or sid,
                "skill_description": head.get("description", ""),
                "skill": body.lstrip(),
            })
        except (OSError, ValueError) as exc:
            warn(f"integration '{sid}' skipped: {exc}")
    return found


def call(path: str, body=None, token: str | None = None, method: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers=headers,
                                 method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def find(path: str, token: str) -> dict | None:
    """What is at `path`, or None: Open WebUI says 401 or 404 for what is not there."""
    try:
        return call(path, token=token)
    except urllib.error.HTTPError as exc:
        if exc.code not in (401, 404):
            raise
        return None


def wait_ready() -> None:
    for _ in range(300):
        try:
            urllib.request.urlopen(BASE + "/health", timeout=5)
            return
        except OSError:
            time.sleep(2)
    raise SystemExit("[webui] Open WebUI did not come up")


def admin_credentials() -> tuple[str, str]:
    path = os.path.join(DATA, "admin-credentials.txt")
    email = os.environ.get("WEBUI_ADMIN_EMAIL", "").strip() or DEFAULT_ADMIN_EMAIL
    password = os.environ.get("WEBUI_ADMIN_PASSWORD", "").strip()
    if password:   # a password alone is enough: the e-mail has a default
        return email, password
    if os.path.exists(path):
        saved = dict(line.split("=", 1) for line in open(path).read().splitlines() if "=" in line)
        return saved["email"], saved["password"]
    password = secrets.token_urlsafe(18)
    os.makedirs(DATA, exist_ok=True)
    with open(path, "w") as f:
        f.write(f"email={email}\npassword={password}\n")
    os.chmod(path, 0o600)
    print(f"[webui] generated admin password, saved in {path}", flush=True)
    return email, password


def sign_in(email: str, password: str) -> str | None:
    """The admin's token. None when the volume already has accounts and these
    credentials do not open the admin one (the password was changed in Open WebUI, or
    the secret was changed after the first boot)."""
    try:
        return call("/api/v1/auths/signin", {"email": email, "password": password})["token"]
    except urllib.error.HTTPError:
        pass
    # No account yet: the first sign-up becomes the admin.
    try:
        token = call("/api/v1/auths/signup",
                     {"name": "admin", "email": email, "password": password})["token"]
    except urllib.error.HTTPError as exc:
        if exc.code == 403:   # sign-up closed: the admin account exists already
            return None
        raise
    print(f"[webui] created admin account {email}", flush=True)
    return token


def close_signup(token: str) -> None:
    cfg = call("/api/v1/auths/admin/config", token=token)
    if cfg.get("ENABLE_SIGNUP"):
        cfg["ENABLE_SIGNUP"] = False
        call("/api/v1/auths/admin/config", cfg, token)
        print("[webui] sign-up closed", flush=True)


def server_id(connection: dict) -> str:
    return str((connection.get("info") or {}).get("id") or "")


def arthouse_auth() -> dict:
    """How Open WebUI signs in to arthouse.

    An arthouse that reads pictures attached in the chat gets the user's own session as
    `Authorization` (it reads that chat and its files from Open WebUI with it, so it sees
    only what the user can see), its token in `X-Arthouse-Token`, and the ids of the
    conversation, which Open WebUI fills in on each request. The language model neither
    writes nor sees them. An older arthouse gets its token as the bearer, as before.

    Open WebUI 0.14.0 runs a chat with no session behind it (its timers and some
    automations) without a token, and a "session" connection then fails: arthouse is
    not offered in those runs. The chat image uses neither.

    An arthouse on another machine cannot reach this Open WebUI, so it gets no session:
    its token is the bearer. The ids still go: by them arthouse tells a yes the user
    wrote from a call repeated in the same message.
    """
    ids = {"X-Arthouse-Chat-Id": "{{CHAT_ID}}",
           "X-Arthouse-User-Message-Id": "{{USER_MESSAGE_ID}}"}
    if SHARES_ATTACHMENTS:
        return {"auth_type": "session", "key": "",
                "headers": {"X-Arthouse-Token": ARTHOUSE_TOKEN, **ids}}
    if SKILLS_FROM == "mcp":
        return {"auth_type": "bearer", "key": ARTHOUSE_TOKEN, "headers": ids}
    return {"auth_type": "bearer", "key": ARTHOUSE_TOKEN}


def register_servers(token: str, integrations: list[dict], state: dict) -> set[str]:
    """arthouse, danbooru and the integrations, next to the servers the user added.

    For an integration, the url, the token and the list of allowed tools are set again
    on every boot: with a token, that list is what keeps the LLM to reading. Whether it
    is on is the user's switch (Admin > Settings > External Tools) and is kept.

    Returns the ids of the servers an earlier version registered and this one does not.
    """
    existing = (call("/api/v1/configs/tool_servers", token=token) or {}) \
        .get("TOOL_SERVER_CONNECTIONS") or []
    before = {server_id(c): c for c in existing}
    ours = {"arthouse", "danbooru"} | {i["id"] for i in integrations}
    # An integration that left arthouse takes its server with it.
    gone = (set(state.get("servers", [])) | {OLD_NAME}) - ours
    servers = [{
        "url": ARTHOUSE_MCP, "path": "", "type": "mcp",
        **arthouse_auth(),
        "config": {"enable": True},
        "info": {"id": "arthouse", "name": "arthouse"},
    }]
    if DANBOORU_TOKEN:
        # Danbooru tag tools and character lookups.
        servers.append({
            "url": DANBOORU_MCP, "path": "", "type": "mcp",
            "auth_type": "bearer", "key": DANBOORU_TOKEN,
            "config": {"enable": True},
            "info": {"id": "danbooru", "name": "danbooru"},
        })
    for item in integrations:
        old = before.get(item["id"])
        item["on"] = bool((old.get("config") or {}).get("enable", True)) if old else item["default_on"]
        servers.append({
            "url": item["url"], "path": "", "type": "mcp",
            "auth_type": "bearer" if item["token"] else "none", "key": item["token"],
            "config": {"enable": item["on"],
                       "function_name_filter_list": ",".join(item["tools"])},
            "info": {"id": item["id"], "name": item["name"]},
        })
        print(f"[webui] integration '{item['id']}': {'on' if item['on'] else 'off'}, "
              f"{'with' if item['token'] else 'without'} a token, "
              f"tools: {', '.join(item['tools'])}", flush=True)
    kept = [c for c in existing if server_id(c) not in ours | gone]
    if kept:
        print(f"[webui] kept {len(kept)} tool server(s) added in Open WebUI", flush=True)
    call("/api/v1/configs/tool_servers", {"TOOL_SERVER_CONNECTIONS": servers + kept}, token)
    state["servers"] = sorted(ours)
    return gone


def save_skill(token: str, form: dict) -> bool:
    try:
        old = find(f"/api/v1/skills/id/{form['id']}", token)
        path = f"/api/v1/skills/id/{form['id']}/update" if old else "/api/v1/skills/create"
        call(path, form, token)
        return True
    except urllib.error.HTTPError as exc:
        warn(f"skill '{form['id']}' not saved ({exc.code} {exc.read()[:200]!r}); "
             "its tools work without the instructions")
        return False


def upsert_skills(token: str, integrations: list[dict], skills: list[str] | None,
                  note: str, old: dict) -> list[str]:
    """arthouse's skill, and one per integration, active while the integration is on.
    Returns the ids of those that are there.

    `skills` is None when arthouse did not answer: its skill keeps the instructions it
    has, and `note` says so in its description. Whether it is active is the user's switch
    (Workspace > Skills)."""
    before = find("/api/v1/skills/id/arthouse", token) or {}
    if skills is not None:
        content = instructions(skills)
    else:
        content = before.get("content") or (old.get("params") or {}).get("system") \
            or chat_rules().lstrip()
    forms = [{"id": "arthouse", "name": "arthouse",
              "description": "How to draw through ComfyUI" + (f" ({note})" if note else ""),
              "content": content, "is_active": before.get("is_active", True)}]
    forms += [{"id": item["id"], "name": item["skill_name"],
               "description": item["skill_description"], "content": item["skill"],
               "is_active": item["on"]} for item in integrations]
    return [form["id"] for form in forms if save_skill(token, form)]


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class NoSkills(Exception):
    """arthouse did not give its skills. The message is for the log and the user."""


def skills_from_disk() -> list[str]:
    # The video skill comes after the image one, from an arthouse that has it.
    texts = []
    for path in (SKILL, os.path.join(INTEGRATIONS, "generate-video", "SKILL.md")):
        if path != SKILL and not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            texts.append(f.read())
    return texts


async def _read_skills() -> list[str]:
    # The MCP SDK is in Open WebUI's venv, which runs this script in the light image;
    # on the pod it is not needed.
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    headers = {"Authorization": f"Bearer {ARTHOUSE_TOKEN}"}
    async with create_mcp_http_client(headers=headers) as client, \
            streamable_http_client(ARTHOUSE_MCP, http_client=client) as streams, \
            ClientSession(streams[0], streams[1]) as session:
        await session.initialize()
        there = {str(r.uri) for r in (await session.list_resources()).resources}
        wanted = [f"skill://{name}/SKILL.md" for name in ("generate-image", "generate-video")]
        return [(await session.read_resource(uri)).contents[0].text
                for uri in wanted if uri in there]


def skills_from_mcp() -> list[str]:
    try:
        texts = asyncio.run(asyncio.wait_for(_read_skills(), 60))
    except BaseException as exc:   # the SDK raises groups of whatever went wrong inside
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        raise NoSkills("arthouse does not answer at ARTHOUSE_MCP_URL: start the pod, and "
                       "check the address and ARTHOUSE_HTTP_TOKEN") from exc
    if not texts:
        raise NoSkills("the arthouse on the pod is too old to give them: start the pod with "
                       "a newer image")
    return texts


def load_skills() -> list[str]:
    return skills_from_mcp() if SKILLS_FROM == "mcp" else skills_from_disk()


def chat_rules() -> str:
    return CHAT_RULES + (NO_ATTACHMENTS_RULE if SKILLS_FROM == "mcp" else "")


def instructions(skills: list[str]) -> str:
    system = ""
    for text in skills:
        if text.startswith("---"):
            text = text.split("---", 2)[2].lstrip()
        system += ("\n\n" if system else "") + text.rstrip() + "\n"
    return system + chat_rules()


def old_model(token: str) -> dict:
    """The "arthouse" model of a volume from before 0.24, which held the tools and the
    instructions on top of one LLM."""
    for name in ("arthouse", OLD_NAME):
        if model := find(f"/api/v1/models/model?id={name}", token):
            return model
    return {}


def picked_llm(old: dict, state: dict) -> str:
    """The LLM the user had put under the "arthouse" model in place of this setup's."""
    base = old.get("base_model_id") or ""
    return "" if base in (LLM_ID, state.get("pod_llm"), f"{OLD_NAME}-llm") else base


def save_llm(token: str, llm: str, change) -> None:
    """Change the settings Open WebUI has for an LLM (Admin > Settings > Models), keeping
    the rest. Those of an LLM that is not there now wait for it, unseen."""
    query = urllib.parse.quote(llm, safe="")
    before = find(f"/api/v1/models/model?id={query}", token) or {}
    model = {"id": llm, "name": before.get("name") or llm, "base_model_id": None,
             "meta": dict(before.get("meta") or {}), "params": dict(before.get("params") or {}),
             "is_active": before.get("is_active", True)}
    change(model)
    call(f"/api/v1/models/model/update?id={query}" if before else "/api/v1/models/create",
         model, token)


def carry_over(token: str, state: dict, old: dict, skill_ids: list[str]) -> None:
    """Give the LLM under the "arthouse" model what the user had set on that model and is
    not a default for every LLM now: a temperature, a knowledge base, who may use it."""
    ours = {"toolIds", "skillIds", "capabilities", "builtinTools", "suggestion_prompts",
            "description", "hidden"}

    def change(model: dict) -> None:
        for part, skip in (("meta", ours), ("params", {"system", "function_calling"})):
            for key, value in (old.get(part) or {}).items():
                if key not in skip and value is not None and model[part].get(key) is None:
                    model[part][key] = value

    llm = picked_llm(old, state) or LLM_ID
    save_llm(token, llm, change)
    # That model hid the bare LLM of the setup, which may not be the one in use now.
    for hidden in {llm, LLM_ID, state.get("pod_llm") or LLM_ID}:
        if find(f"/api/v1/models/model?id={urllib.parse.quote(hidden, safe='')}", token):
            save_llm(token, hidden, lambda model: model["meta"].pop("hidden", None))
    if old.get("access_grants"):
        share(token, f"/api/v1/models/model?id={urllib.parse.quote(llm, safe='')}",
              "/api/v1/models/model/access/update", {"id": llm}, old["access_grants"])
        if "arthouse" in skill_ids:
            share(token, "/api/v1/skills/id/arthouse", "/api/v1/skills/id/arthouse/access/update",
                  {}, old["access_grants"])


def share(token: str, path: str, update: str, body: dict, grants: list[dict]) -> None:
    """Add who may use a model or a skill to those who already may."""
    keys = ("principal_type", "principal_id", "permission")
    both = ((find(path, token) or {}).get("access_grants") or []) + grants
    unique = {tuple(g.get(k) for k in keys): {k: g.get(k) for k in keys} for g in both}
    call(update, {**body, "access_grants": list(unique.values())}, token)


def set_llm_threshold(token: str, state: dict, old: dict) -> None:
    """When to summarise with this setup's own LLM, for its context. A value the user
    changed is kept, also one they had set for the whole chat while this LLM was its only
    one."""
    saved = state.setdefault("llm_thresholds", {})
    ours = max(int(LLM_CTX * COMPACT_AT), LLM_CTX - COMPACT_RESERVE)
    before = state.get("compaction")
    now = (call("/api/v1/chats/config", token=token) or {}).get("CONTEXT_COMPACTION_TOKEN_THRESHOLD")
    # COMPACT_OTHERS: written by this setup, on a first try that stopped halfway.
    theirs = now if old and before and now not in (before[1], COMPACT_OTHERS) else None

    def change(model: dict) -> None:
        params = model["params"]
        if params.get("compact_token_threshold") in (None, saved.get(LLM_ID)):
            params["compact_token_threshold"] = theirs or ours
            saved[LLM_ID] = ours
        print(f"[webui] '{LLM_ID}' summarises at {params['compact_token_threshold']} of "
              f"{LLM_CTX} tokens", flush=True)

    save_llm(token, LLM_ID, change)


def set_model_defaults(token: str, state: dict, old: dict, gone: set[str],
                       skill_ids: list[str]) -> None:
    """Give every model arthouse's tools and instructions, and choose the first LLM.

    Open WebUI adds these defaults to each model that does not say otherwise. After the
    first boot only what is new goes in: a tool the user took out stays out, and the
    default LLM is theirs. The skills are put back every time, because saving that page in
    Open WebUI drops them; to be without one, the user switches it off in Workspace >
    Skills.
    """
    cfg = call("/api/v1/configs/models", token=token) or {}
    before = json.dumps(cfg, sort_keys=True)
    meta, params = dict(cfg.get("DEFAULT_MODEL_METADATA") or {}), dict(cfg.get("DEFAULT_MODEL_PARAMS") or {})
    old_meta = old.get("meta") or {}

    def merged(ours: list[str], *lists, prefix: str = "") -> list[str]:
        left = {prefix + name for name in gone}
        found = [x for ids in (*lists, ours) for x in ids or [] if x not in left]
        return list(dict.fromkeys(found))

    tools = [f"server:mcp:{name}" for name in state["servers"]
             if name != "danbooru" or DANBOORU_TOKEN]
    new = [t for t in tools if t not in state.get("default_tools", [])]
    meta["toolIds"] = merged(new, meta.get("toolIds"), old_meta.get("toolIds"),
                             prefix="server:mcp:")
    meta["skillIds"] = merged(skill_ids, meta.get("skillIds"), old_meta.get("skillIds"))
    state["default_tools"] = tools

    if not state.get("defaults"):
        # Open WebUI's own tools (notes, calendar, automations, knowledge: about 30 of
        # them) cost a local LLM thousands of tokens per message and are not what this
        # chat is for. "usage" has the LLM report the tokens of each reply, which the
        # context meter and the compaction count from. An integration's skill is part of
        # the instructions of every conversation, not something the LLM has to remember
        # to open: Open WebUI's skill tool stays off.
        meta["capabilities"] = {**(meta.get("capabilities") or {}), "builtin_tools": False,
                                "vision": True, "usage": True,
                                **(old_meta.get("capabilities") or {})}
        meta["builtinTools"] = {**(meta.get("builtinTools") or {}),
                                **(old_meta.get("builtinTools") or {}), "skills": False}
        params["function_calling"] = "native"

    ours = picked_llm(old, state) or (LLM_ID if LLM_BASE_URL else "")
    replaced = {"arthouse", OLD_NAME, state.get("pod_llm")} - {LLM_ID if LLM_BASE_URL else None}
    default = [m for m in (cfg.get("DEFAULT_MODELS") or "").split(",") if m]
    # Empty is the user's choice too, unless there was no LLM of ours to put there.
    first = not state.get("defaults") or not state.get("pod_llm")
    if any(m in replaced for m in default) or (not default and first and ours):
        cfg["DEFAULT_MODELS"] = ours or None
        print(f"[webui] default LLM: {ours or 'none'}", flush=True)
    cfg["MODEL_ORDER_LIST"] = [m for m in cfg.get("MODEL_ORDER_LIST") or [] if m not in replaced]
    cfg["DEFAULT_MODEL_METADATA"], cfg["DEFAULT_MODEL_PARAMS"] = meta, params
    cfg.setdefault("DEFAULT_MODELS", None)
    cfg.setdefault("DEFAULT_PINNED_MODELS", None)
    if json.dumps(cfg, sort_keys=True) != before:
        call("/api/v1/configs/models", cfg, token)
    state["defaults"] = True
    print(f"[webui] every model has the tools {', '.join(meta['toolIds']) or 'none'} and the "
          f"skills {', '.join(meta['skillIds']) or 'none'}", flush=True)


def set_starters(token: str, integrations: list[dict], state: dict, old: dict) -> None:
    """Starter prompts: the chat's own, then each integration's that is on. A list the
    user edited in Open WebUI is no longer the one saved here, and is kept."""
    wanted = [suggestion(s) for s in STARTERS] \
        + [s for i in integrations if i["on"] for s in i["suggestions"]]
    current = (call("/api/config", token=token) or {}).get("default_prompt_suggestions")
    edited = (old.get("meta") or {}).get("suggestion_prompts")
    if edited and digest(edited) != state.get("suggestions"):
        wanted = edited
    elif current is not None and digest(current) != state.get("suggestions"):
        print("[webui] starter prompts were edited in Open WebUI, kept", flush=True)
        return
    if current != wanted:
        call("/api/v1/configs/suggestions", {"suggestions": wanted}, token)
    if wanted is not edited:
        state["suggestions"] = digest(wanted)


def set_compaction(token: str, state: dict) -> None:
    """Summarise the older messages before the conversation outgrows the LLM's context.

    Open WebUI ships this off. Its threshold is for every LLM without one of its own;
    ours has one (set_llm_threshold). The summary is written by the chat's own model, with
    COMPACTION_PROMPT. Settings changed in Open WebUI (Admin > Settings) are
    no longer the ones saved here, and are kept.
    """
    cfg = call("/api/v1/chats/config", token=token)
    keys = ("ENABLE_CONTEXT_COMPACTION", "CONTEXT_COMPACTION_TOKEN_THRESHOLD",
            "CONTEXT_COMPACTION_TOKEN_CAP", "CONTEXT_COMPACTION_PROMPT_TEMPLATE")
    current = [cfg.get(k) for k in keys]
    saved = state.get("compaction")
    if saved is not None:
        # A volume set up before the prompt was ours has Open WebUI's default there, "".
        saved = list(saved) + [""] * (len(keys) - len(saved))
        if current != saved:
            print("[webui] context compaction was changed in Open WebUI, kept", flush=True)
            return
    wanted = [True, COMPACT_OTHERS, COMPACT_CAP, COMPACTION_PROMPT]
    if current != wanted:
        cfg.update(dict(zip(keys, wanted)))
        call("/api/v1/chats/config", cfg, token)
    state["compaction"] = wanted
    print(f"[webui] context compaction at {COMPACT_OTHERS} tokens for other LLMs", flush=True)


def only_llama_server(token: str) -> bool:
    """Whether every call goes to a llama-server of ours. Open WebUI has one set of summary
    parameters for all LLMs, so with a provider beside it they must suit both."""
    urls = {u.rstrip("/") for u in
            (call("/openai/config", token=token) or {}).get("OPENAI_API_BASE_URLS") or []}
    return bool(LLM_BASE_URL) and urls <= {LLM_BASE_URL} and is_llama_server()


def is_llama_server() -> bool:
    """Whether the LLM is a llama-server, which knows `reasoning_budget_tokens`; a
    provider's API may refuse a call that carries it. One that does not answer is taken
    for a llama-server not started yet: a provider's API is always there."""
    if LLM_BASE_URL == POD_LLM_URL:
        return True
    req = urllib.request.Request(f"{LLM_BASE_URL}/models",
                                 headers={"Authorization": f"Bearer {LLM_API_KEY or 'none'}"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            models = json.load(r).get("data") or []
        return any(m.get("owned_by") == "llamacpp" for m in models)
    except urllib.error.HTTPError as exc:
        return exc.code >= 500   # still starting, or a proxy in front of it says so
    except (ValueError, AttributeError):
        return False
    except OSError:
        return True


def set_summary_params(token: str, state: dict) -> None:
    """Have Open WebUI's own calls to the LLM (the summary) use SUMMARY_PARAMS.

    The parameters are Open WebUI's "System Model" ones (Admin > Settings > Interface).
    On the first boot, ours are added to what the user set there, and win where both set
    the same one; once changed there after this, they are kept as they are.
    """
    cfg = call("/api/v1/system_model/config", token=token)
    current = cfg.get("SYSTEM_MODEL_PARAMS") or {}
    old_custom = current.get("custom_params") or {}
    # Our switch from before 0.19 goes in any case, even where the user changed the
    # rest: Qwen4's template refuses every summary call that carries it.
    custom = {k: v for k, v in old_custom.items() if OLD_SUMMARY_CUSTOM.get(k) != v}
    params = SUMMARY_PARAMS
    if not only_llama_server(token):
        params = API_SUMMARY_PARAMS
        custom = {k: v for k, v in custom.items()
                  if SUMMARY_PARAMS["custom_params"].get(k) != v}
    saved = state.get("summary_params")
    if saved is not None and current != saved:
        if custom == old_custom:
            print("[webui] summary parameters were changed in Open WebUI, kept", flush=True)
            return
        wanted = {**current, "custom_params": {**custom, **SUMMARY_PARAMS["custom_params"]}}
        print("[webui] summary parameters were changed in Open WebUI, kept; the old "
              "enable_thinking switch is replaced by reasoning_budget_tokens", flush=True)
    else:
        wanted = {**current, **params,
                  "custom_params": {**custom, **params["custom_params"]}}
    if current != wanted:
        cfg["SYSTEM_MODEL_PARAMS"] = wanted
        call("/api/v1/system_model/config/update", cfg, token)
    state["summary_params"] = wanted
    print(f"[webui] summaries of at most {params['max_tokens']} tokens"
          + (", without reasoning" if params is SUMMARY_PARAMS else ""), flush=True)


POD_LLM_URL = "http://127.0.0.1:8000/v1"


def plan_connections(cfg: dict, wanted: str, key: str, ours: str) -> tuple[dict | None, str]:
    """Open WebUI's LLM connections with ours in place (None when nothing changes), and
    the address that is ours from now on.

    `wanted` is the LLM this setup brings ("" for none) and `ours` the address an earlier
    boot put there. Ours is replaced where it was, so a volume moved between the pod and
    a computer does not collect dead addresses. A connection the user added stays: when
    it has the wanted address it is used as it is, with its own key unless `key` gives
    one, and never becomes ours. OPENAI_API_CONFIGS is keyed by position, so it moves
    along when a connection is taken out.
    """
    urls = list(cfg.get("OPENAI_API_BASE_URLS") or [])
    keys = (list(cfg.get("OPENAI_API_KEYS") or []) + [""] * len(urls))[:len(urls)]
    configs = cfg.get("OPENAI_API_CONFIGS") or {}
    rows = [[url, keys[i], configs.get(str(i))] for i, url in enumerate(urls)]
    before = [list(row) for row in rows]

    def at(url: str) -> int | None:
        return next((i for i, row in enumerate(rows) if url and row[0].rstrip("/") == url), None)

    here, old = at(wanted), at(ours)
    mine = wanted
    if here is not None:
        rows[here][1] = key or rows[here][1] or "none"
        if wanted != ours:
            mine = ""
            if old is not None:
                del rows[old]
    elif wanted and old is not None:
        rows[old] = [wanted, key or "none", None]
    elif wanted:
        rows.append([wanted, key or "none", None])
    elif old is not None:
        del rows[old]
    enabled = bool(cfg.get("ENABLE_OPENAI_API"))
    if rows == before and (enabled or not wanted):
        return None, mine
    return {"ENABLE_OPENAI_API": enabled or bool(wanted),
            "OPENAI_API_BASE_URLS": [row[0] for row in rows],
            "OPENAI_API_KEYS": [row[1] for row in rows],
            "OPENAI_API_CONFIGS": {str(i): row[2] for i, row in enumerate(rows)
                                   if row[2] is not None}}, mine


def set_llm_connection(token: str, state: dict) -> None:
    """Open WebUI reads OPENAI_API_BASE_URL only until its list is saved in the database,
    so a volume from another boot needs ours put in the list. The answer holds the keys,
    so nothing of it is printed."""
    if "llm_url" in state:
        ours = state["llm_url"]
    elif state:
        # Up to 0.19 ours was the pod's and was not written down. Without an LLM to put
        # in its place, a connection to that address may be one the user added.
        ours = POD_LLM_URL if LLM_BASE_URL else ""
    else:
        ours = LLM_BASE_URL   # a new volume: Open WebUI took it from its environment
    try:
        cfg = call("/openai/config", token=token) or {}
        plan, ours = plan_connections(cfg, LLM_BASE_URL, LLM_API_KEY, ours)
        if plan is not None:
            call("/openai/config/update", plan, token)
            print(f"[webui] connection to the LLM: {LLM_BASE_URL or 'none of ours'}", flush=True)
        state["llm_url"] = ours
    except urllib.error.HTTPError as exc:
        warn(f"could not check the connection to the LLM ({exc.code}); add "
             f"{LLM_BASE_URL or 'your provider'} in Admin > Settings > Connections if it is "
             "missing")


def drop_old_models(token: str) -> None:
    """The "arthouse" model of a volume from before 0.24, under both its names. A chat that
    used it goes on with the default LLM."""
    for name in ("arthouse", OLD_NAME, f"{OLD_NAME}-llm"):
        try:
            call("/api/v1/models/model/delete", {"id": name}, token)
            print(f"[webui] removed the old model '{name}'", flush=True)
        except urllib.error.HTTPError:
            pass


def set_up(token: str, skills: list[str] | None, note: str = "") -> None:
    """Each step's record is saved with it: one that a later failure left unwritten would
    make the next boot take this setup's own values for the user's. The old model goes
    last, since a setup that stopped halfway still needs it."""
    state, integrations = load_state(), load_integrations()
    old = old_model(token)
    set_llm_connection(token, state)
    gone = register_servers(token, integrations, state)
    skill_ids = upsert_skills(token, integrations, skills, note, old)
    if old:
        carry_over(token, state, old, skill_ids)
    if LLM_BASE_URL:
        set_llm_threshold(token, state, old)
        save_state(state)
    set_model_defaults(token, state, old, gone, skill_ids)
    save_state(state)
    set_starters(token, integrations, state, old)
    save_state(state)
    set_compaction(token, state)
    save_state(state)
    set_summary_params(token, state)
    drop_old_models(token)
    state["pod_llm"] = LLM_ID if LLM_BASE_URL else ""
    save_state(state)


def main() -> None:
    wait_ready()
    email, password = admin_credentials()
    token = sign_in(email, password)
    if token is None and email == DEFAULT_ADMIN_EMAIL:
        token = sign_in(OLD_ADMIN_EMAIL, password)   # the account of an older volume
    if token is None:
        # The admin account exists and sign-up is closed, so the public port is safe to
        # open. The settings from the earlier boots stay as they were.
        print("[webui] warning: these admin credentials do not open the existing admin "
              "account (its password was changed after the first boot). Skipping the "
              "setup and keeping the settings from earlier boots. To have the setup run "
              "again, put the account's current password in WEBUI_ADMIN_PASSWORD.",
              flush=True)
        print("[webui] ready (setup skipped)", flush=True)
        return
    close_signup(token)
    said = ""
    while True:
        try:
            skills = load_skills()
        except NoSkills as exc:
            # The chat opens without them, and they are asked for until they come: the
            # chat's computer is often on before the pod.
            if str(exc) != said:
                said = str(exc)
                warn(f"no instructions from arthouse: {said}. Trying again every "
                     f"{SKILLS_RETRY} s.")
                set_up(token, None, f"without arthouse's instructions yet: {said}")
                print("[webui] ready (waiting for arthouse)", flush=True)
            time.sleep(SKILLS_RETRY)
            continue
        set_up(token, skills)
        print("[webui] ready", flush=True)
        return


if __name__ == "__main__":
    try:
        # "credentials": only make the admin's password, before Open WebUI starts.
        admin_credentials() if sys.argv[1:] == ["credentials"] else main()
    except urllib.error.HTTPError as exc:
        # The path only: an answer can carry keys, a query string a token.
        sys.exit(f"[webui] {exc.code} on {urllib.parse.urlsplit(exc.url).path}")
