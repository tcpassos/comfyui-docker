#!/usr/bin/env python3
"""Set up Open WebUI for easel, once per volume and again on every boot (idempotent).

- creates the admin account (WEBUI_ADMIN_EMAIL / WEBUI_ADMIN_PASSWORD, or a generated
  password saved to $OWUI_DATA/admin-credentials.txt) and then closes sign-up;
- registers easel and mcp-danbooru as MCP tool servers, with their bearer tokens,
  plus the remote MCP servers listed in CHAT_MCP_SERVERS (search tools, for example);
- creates or updates the "easel" model: the LLM plus easel's tools, native function
  calling, vision on, and the generate-image skill as its system prompt;
- hides the bare LLM and makes "easel" the default model.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("OWUI_INTERNAL_URL", "http://127.0.0.1:3000")
DATA = os.environ.get("OWUI_DATA", "/workspace/open-webui")
EASEL_MCP = os.environ.get("EASEL_MCP_URL", "http://127.0.0.1:8765/mcp")
EASEL_TOKEN = os.environ["EASEL_HTTP_TOKEN"]
DANBOORU_MCP = os.environ.get("DANBOORU_MCP_URL", "http://127.0.0.1:8766/mcp")
DANBOORU_TOKEN = os.environ.get("DANBOORU_HTTP_TOKEN", "")
LLM_ID = os.environ.get("LLM_ALIAS", "easel-llm")
SKILL = os.environ.get("EASEL_SKILL", "/workspace/apps/easel/skills/generate-image/SKILL.md")
DEFAULT_ADMIN_EMAIL = "admin@easel.local"

CHAT_RULES = """

## Rules for this chat
- After a render, show the image with `![](image_url)`, using the image_url field that
  render returns.
"""


def extra_servers() -> list[dict]:
    """Remote MCP servers from CHAT_MCP_SERVERS, as Open WebUI connections.

    The variable is a JSON list of objects:
      id         short name, shown in the chat's tool list (required)
      url        the server's streamable-HTTP endpoint (required)
      tools      the only tools the chat may call, a list or "a,b,c" (optional, but
                 a server with many tools costs context and can do more than intended)
      token_env  name of the environment variable that holds its bearer token
                 (optional; without it the server is called anonymously)
    A bad entry is skipped with a warning: the chat must still open.
    """
    raw = os.environ.get("CHAT_MCP_SERVERS", "").strip()
    if not raw or raw == "none":
        return []
    try:
        items = json.loads(raw)
        if not isinstance(items, list):
            raise ValueError("it must be a JSON list")
    except ValueError as exc:
        print(f"[webui] warning: CHAT_MCP_SERVERS ignored, not valid JSON: {exc}", flush=True)
        return []
    servers, seen = [], {"easel", "danbooru"}
    for item in items:
        if not isinstance(item, dict):
            print(f"[webui] warning: MCP server entry skipped, not an object: {item!r}", flush=True)
            continue
        sid, url = str(item.get("id", "")), str(item.get("url", ""))
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", sid) or sid in seen:
            print(f"[webui] warning: MCP server skipped, bad or repeated id: {sid!r}", flush=True)
            continue
        if not re.match(r"https?://\S+$", url):
            print(f"[webui] warning: MCP server '{sid}' skipped, bad url: {url!r}", flush=True)
            continue
        tools = item.get("tools") or []
        if isinstance(tools, str):
            tools = tools.split(",")
        tools = [t.strip() for t in tools if str(t).strip()]
        token_env = str(item.get("token_env", "") or "")
        token = os.environ.get(token_env, "").strip() if token_env else ""
        if token_env and not token:
            print(f"[webui] MCP server '{sid}': {token_env} is not set, calling it without a token",
                  flush=True)
        seen.add(sid)
        servers.append({
            "url": url, "path": "", "type": "mcp",
            "auth_type": "bearer" if token else "none", "key": token,
            "config": {"enable": True, "function_name_filter_list": ",".join(tools)},
            "info": {"id": sid, "name": sid},
        })
        print(f"[webui] MCP server '{sid}': {url}"
              + (f", tools: {', '.join(tools)}" if tools else ", all its tools"), flush=True)
    return servers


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


def register_easel(token: str, extra: list[dict]) -> None:
    servers = [{
        "url": EASEL_MCP, "path": "", "type": "mcp",
        "auth_type": "bearer", "key": EASEL_TOKEN,
        "config": {"enable": True},
        "info": {"id": "easel", "name": "easel"},
    }]
    if DANBOORU_TOKEN:
        # Danbooru tag tools and character lookups, filtered to appearance and clothing.
        servers.append({
            "url": DANBOORU_MCP, "path": "", "type": "mcp",
            "auth_type": "bearer", "key": DANBOORU_TOKEN,
            "config": {"enable": True},
            "info": {"id": "danbooru", "name": "danbooru"},
        })
    call("/api/v1/configs/tool_servers", {"TOOL_SERVER_CONNECTIONS": servers + extra}, token)


def upsert_model(token: str, extra: list[dict]) -> None:
    system = open(SKILL, encoding="utf-8").read()
    if system.startswith("---"):
        system = system.split("---", 2)[2].lstrip()
    model = {
        "id": "easel", "name": "easel", "base_model_id": LLM_ID,
        "meta": {"description": "Chat that draws through ComfyUI",
                 "toolIds": ["server:mcp:easel"] + (["server:mcp:danbooru"] if DANBOORU_TOKEN else [])
                            + [f"server:mcp:{s['info']['id']}" for s in extra],
                 "capabilities": {"vision": True}},
        "params": {"system": system + CHAT_RULES, "function_calling": "native"},
        "access_control": None, "is_active": True,
    }
    try:
        call("/api/v1/models/create", model, token)
        print("[webui] model 'easel' created", flush=True)
    except urllib.error.HTTPError:
        call("/api/v1/models/model/update?id=easel", model, token)
        print("[webui] model 'easel' updated", flush=True)


def hide_base_model(token: str) -> None:
    """Hide the bare LLM from the model list: without easel's tools it cannot draw."""
    entry = {"id": LLM_ID, "name": LLM_ID, "base_model_id": None,
             "meta": {"hidden": True}, "params": {}, "access_control": None, "is_active": True}
    try:
        call("/api/v1/models/create", entry, token)
    except urllib.error.HTTPError:
        call(f"/api/v1/models/model/update?id={LLM_ID}", entry, token)
    print(f"[webui] model '{LLM_ID}' hidden", flush=True)


def default_to_easel(token: str) -> None:
    cfg = call("/api/v1/configs/models", token=token)
    cfg["DEFAULT_MODELS"] = "easel"
    cfg["MODEL_ORDER_LIST"] = ["easel"]
    call("/api/v1/configs/models", cfg, token)
    print("[webui] default model: easel", flush=True)


def main() -> None:
    wait_ready()
    email, password = admin_credentials()
    token = sign_in(email, password)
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
    extra = extra_servers()
    register_easel(token, extra)
    upsert_model(token, extra)
    hide_base_model(token)
    default_to_easel(token)
    print("[webui] ready", flush=True)


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as exc:
        sys.exit(f"[webui] {exc.code} {exc.url}: {exc.read()[:300]!r}")
