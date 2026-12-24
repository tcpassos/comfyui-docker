"""chat/provision-webui.py: the LLM connection, where arthouse's instructions come from,
and the setup against a small stand-in for Open WebUI's API.
Run: python3 -m pytest tests/test_provision_webui.py"""
import importlib.util
import json
import pathlib
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "chat" / "provision-webui.py"
POD = "http://127.0.0.1:8000/v1"
HOME = "http://host.docker.internal:8000/v1"
MINE = "https://openrouter.ai/api/v1"


def load(monkeypatch, **env):
    for name in ("ARTHOUSE_SHARES_ATTACHMENTS", "ARTHOUSE_SKILLS_FROM", "LLM_BASE_URL",
                 "LLM_API_KEY", "LLM_ALIAS", "LLM_CTX", "DANBOORU_HTTP_TOKEN",
                 "WEBUI_ADMIN_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ARTHOUSE_HTTP_TOKEN", "arthouse-token")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    spec = importlib.util.spec_from_file_location("provision_webui", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def connections(urls, keys, configs=None, on=True):
    return {"ENABLE_OPENAI_API": on, "OPENAI_API_BASE_URLS": urls, "OPENAI_API_KEYS": keys,
            "OPENAI_API_CONFIGS": configs or {}}


# ----- the LLM connection --------------------------------------------------------------

@pytest.mark.parametrize("before, wanted, key, ours, after, ours_after", [
    # a new volume, where Open WebUI took ours from its environment
    (connections([HOME], ["k"]), HOME, "k", HOME, None, HOME),
    # a new key in .env
    (connections([HOME], ["old"]), HOME, "k", HOME, connections([HOME], ["k"]), HOME),
    # the pod's volume on a computer: replaced in its place, the user's stay
    (connections([POD, MINE], ["none", "sk"], {"0": {"a": 1}, "1": {"b": 2}}), HOME, "k", POD,
     connections([HOME, MINE], ["k", "sk"], {"1": {"b": 2}}), HOME),
    # the user already had the new address: theirs is used, key and settings included
    (connections([POD, HOME, MINE], ["none", "h", "sk"], {"1": {"c": 3}, "2": {"b": 2}}),
     MINE, "", POD, connections([HOME, MINE], ["h", "sk"], {"0": {"c": 3}, "1": {"b": 2}}), ""),
    (connections([MINE], ["sk"]), MINE, "new", "", connections([MINE], ["new"]), ""),
    # and it stays when the setup moves on
    (connections([MINE], ["sk"]), HOME, "k", "", connections([MINE, HOME], ["sk", "k"]), HOME),
    # none of ours is wanted any more
    (connections([MINE, POD], ["sk", "none"], {"0": {"b": 2}}), "", "", POD,
     connections([MINE], ["sk"], {"0": {"b": 2}}), ""),
    (connections([MINE], ["sk"]), "", "", "", None, ""),
    # ours was never there, and the API was switched off
    (connections([MINE], ["sk"], on=False), POD, "", "",
     connections([MINE, POD], ["sk", "none"]), POD),
    # fewer keys than addresses, as an older Open WebUI may have saved them
    (connections([MINE, POD], ["sk"]), POD, "", POD,
     connections([MINE, POD], ["sk", "none"]), POD),
    # nothing at all
    ({}, "", "", "", None, ""),
])
def test_plan_connections(monkeypatch, before, wanted, key, ours, after, ours_after):
    assert load(monkeypatch).plan_connections(before, wanted, key, ours) == (after, ours_after)


# ----- how the chat signs in to arthouse ---------------------------------------------------

def test_arthouse_auth(monkeypatch):
    beside = load(monkeypatch, ARTHOUSE_SHARES_ATTACHMENTS="1").arthouse_auth()
    assert beside["auth_type"] == "session"
    assert beside["headers"]["X-Arthouse-Token"] == "arthouse-token"
    away = load(monkeypatch, ARTHOUSE_SKILLS_FROM="mcp").arthouse_auth()
    assert away["auth_type"] == "bearer" and away["key"] == "arthouse-token"
    assert set(away["headers"]) == {"X-Arthouse-Chat-Id", "X-Arthouse-User-Message-Id"}
    old = load(monkeypatch).arthouse_auth()
    assert old == {"auth_type": "bearer", "key": "arthouse-token"}


def test_the_rules_say_when_attachments_do_not_reach_arthouse(monkeypatch):
    assert "ask_for_image" in load(monkeypatch, ARTHOUSE_SKILLS_FROM="mcp").chat_rules()
    # On a pod, also with an arthouse from before attachments, which has no such tool.
    assert "ask_for_image" not in load(monkeypatch).chat_rules()


# ----- the whole setup ----------------------------------------------------------------------

class WebUI:
    """What the script uses of Open WebUI's API, kept in memory."""

    def __init__(self):
        self.models, self.skills = {}, {}
        self.config = {
            "/openai/config": connections([POD], ["none"]),
            "/api/v1/configs/tool_servers": {"TOOL_SERVER_CONNECTIONS": []},
            "/api/v1/auths/admin/config": {"ENABLE_SIGNUP": True},
            "/api/v1/chats/config": {}, "/api/v1/system_model/config": {},
            "/api/v1/configs/models": {}, "/api/config": {}}

    def answer(self, path, query, body):
        name = urllib.parse.unquote(query.removeprefix("id="))
        if path == "/health":
            return {}
        if path == "/api/v1/auths/signin":
            return {"token": "t"}
        if path == "/api/v1/models/model":
            return self.models.get(name)
        if path in ("/api/v1/models/create", "/api/v1/models/model/update"):
            if path.endswith("create") == (body["id"] in self.models):
                return None
            # Who may use it stays as it was unless the call says otherwise.
            grants = self.models.get(body["id"], {}).get("access_grants")
            self.models[body["id"]] = {**({"access_grants": grants} if grants else {}), **body}
            return body
        if path == "/api/v1/models/model/access/update":
            self.models[body["id"]]["access_grants"] = body["access_grants"]
            return body
        if path == "/api/v1/skills/id/arthouse/access/update":
            self.skills["arthouse"]["access_grants"] = body["access_grants"]
            return body
        if path == "/api/v1/models/model/delete":
            return self.models.pop(body["id"], None)
        if path.startswith("/api/v1/skills/"):
            if path.endswith("create") or path.endswith("update"):
                self.skills[body["id"]] = body
                return body
            return self.skills.get(path.rsplit("/", 1)[1])
        if path == "/api/v1/configs/suggestions":
            self.config["/api/config"] = {"default_prompt_suggestions": body["suggestions"]}
            return body
        key = path.removesuffix("/update")
        if body is not None:
            self.config[key] = body
        return self.config.get(key)


@pytest.fixture
def webui():
    fake = WebUI()

    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            size = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(size)) if size else None
            path, _, query = self.path.partition("?")
            found = fake.answer(path, query, body)
            data = json.dumps(found if found is not None else {"detail": "no"}).encode()
            self.send_response(200 if found is not None else 404)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = reply

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fake.url = f"http://127.0.0.1:{server.server_port}"
    yield fake
    server.shutdown()


@pytest.fixture
def setup(monkeypatch, tmp_path, webui):
    def make(**env):
        return load(monkeypatch, OWUI_INTERNAL_URL=webui.url, OWUI_DATA=str(tmp_path),
                    WEBUI_ADMIN_PASSWORD="password",
                    ARTHOUSE_SKILL=str(tmp_path / "none" / "skills" / "x" / "SKILL.md"), **env)
    return make


SKILLS = ["---\nname: a\n---\n\nHow to draw.\n", "---\nname: b\n---\nHow to film.\n"]


DEFAULTS = "/api/v1/configs/models"


def defaults(webui):
    return webui.config[DEFAULTS]["DEFAULT_MODEL_METADATA"]


def test_every_llm_gets_arthouse(setup, webui):
    setup(LLM_BASE_URL=MINE, LLM_ALIAS="vendor/model", LLM_CTX="200000",
          DANBOORU_HTTP_TOKEN="d").set_up("t", SKILLS)
    assert "arthouse" not in webui.models
    assert defaults(webui)["toolIds"] == ["server:mcp:arthouse", "server:mcp:danbooru"]
    assert defaults(webui)["skillIds"] == ["arthouse"]
    assert defaults(webui)["capabilities"] == {"builtin_tools": False, "vision": True, "usage": True}
    config = webui.config[DEFAULTS]
    assert config["DEFAULT_MODEL_PARAMS"] == {"function_calling": "native"}
    assert config["DEFAULT_MODELS"] == "vendor/model"
    assert webui.skills["arthouse"]["content"].startswith("How to draw.\n\n\nHow to film.")
    assert webui.config["/api/config"]["default_prompt_suggestions"][0]["title"][0] == "Make an image"
    # LLM_CTX is the context of this LLM only.
    assert webui.models["vendor/model"]["params"] == {"compact_token_threshold": 200000 - 24576}
    chats = webui.config["/api/v1/chats/config"]
    assert chats["CONTEXT_COMPACTION_TOKEN_THRESHOLD"] == 80000
    assert chats["CONTEXT_COMPACTION_TOKEN_CAP"] >= 200000


def test_a_pod_that_is_off_and_comes_back(setup, webui, monkeypatch):
    chat = setup(ARTHOUSE_SKILLS_FROM="mcp", LLM_BASE_URL=HOME, LLM_API_KEY="k")
    monkeypatch.setattr(chat, "is_llama_server", lambda: True)
    seen = []

    def skills():
        seen.append(webui.skills.get("arthouse"))
        if len(seen) < 4:
            raise chat.NoSkills("start the pod" if len(seen) < 3 else "too old")
        return SKILLS

    monkeypatch.setattr(chat, "load_skills", skills)
    monkeypatch.setattr(chat.time, "sleep", lambda s: None)
    chat.main()
    # The skill is there from the first try, and says what is missing.
    assert "start the pod" in seen[1]["description"]
    assert seen[1]["content"].startswith("## Rules for this chat")
    assert "too old" in seen[3]["description"]
    skill = webui.skills["arthouse"]
    assert skill["description"] == "How to draw through ComfyUI"
    assert skill["content"].startswith("How to draw.\n\n\nHow to film.")
    assert "ask_for_image" in skill["content"]
    assert webui.config["/openai/config"]["OPENAI_API_BASE_URLS"] == [POD, HOME]


def test_a_volume_that_came_from_the_pod(setup, webui, monkeypatch, tmp_path):
    """0.19 did not write down which connection was its own: it was always the pod's."""
    (tmp_path / "arthouse-provision.json").write_text(json.dumps({"pod_llm": "arthouse-llm"}))
    webui.models["arthouse"] = {"id": "arthouse", "base_model_id": "arthouse-llm", "meta": {},
                                "params": {"system": "The pod's instructions."}}
    webui.models["arthouse-llm"] = {"id": "arthouse-llm"}
    webui.config[DEFAULTS] = {"DEFAULT_MODELS": "arthouse", "MODEL_ORDER_LIST": ["arthouse"]}
    chat = setup(ARTHOUSE_SKILLS_FROM="mcp", LLM_BASE_URL=MINE, LLM_API_KEY="sk",
                 LLM_ALIAS="vendor/model")
    monkeypatch.setattr(chat, "is_llama_server", lambda: False)
    chat.set_up("t", None, "start the pod")
    assert webui.skills["arthouse"]["content"] == "The pod's instructions."
    assert "hidden" not in webui.models["vendor/model"]["meta"]
    assert webui.config[DEFAULTS]["DEFAULT_MODELS"] == "vendor/model"
    assert webui.config[DEFAULTS]["MODEL_ORDER_LIST"] == []
    assert webui.config["/openai/config"] == connections([MINE], ["sk"])
    params = webui.config["/api/v1/system_model/config"]["SYSTEM_MODEL_PARAMS"]
    assert params == {"max_tokens": 4096, "custom_params": {}}


ALL = {"principal_type": "user", "principal_id": "*", "permission": "read"}


def test_what_the_user_gave_the_old_model_comes_along(setup, webui, tmp_path):
    (tmp_path / "arthouse-provision.json").write_text(json.dumps(
        {"pod_llm": "arthouse-llm", "servers": ["arthouse", "left"], "llm_url": POD}))
    mine = [{"title": ["Mine", ""], "content": "mine"}]
    webui.models["arthouse"] = {
        "id": "arthouse", "base_model_id": "arthouse-llm",
        "meta": {"toolIds": ["server:mcp:arthouse", "server:mcp:left", "server:mcp:theirs"],
                 "skillIds": ["their-skill"], "capabilities": {"builtin_tools": True},
                 "knowledge": [{"id": "k"}],
                 "suggestion_prompts": mine},
        "params": {"system": "old", "function_calling": "native", "temperature": 0.3},
        "access_grants": [ALL]}
    webui.models["arthouse-llm"] = {"id": "arthouse-llm", "meta": {"hidden": True}, "params": {}}
    setup(LLM_BASE_URL=POD).set_up("t", SKILLS)
    assert defaults(webui)["toolIds"] == ["server:mcp:arthouse", "server:mcp:theirs"]
    assert defaults(webui)["skillIds"] == ["their-skill", "arthouse"]
    assert defaults(webui)["capabilities"]["builtin_tools"] is True
    assert webui.config["/api/config"]["default_prompt_suggestions"] == mine
    llm = webui.models["arthouse-llm"]
    assert llm["meta"] == {"knowledge": [{"id": "k"}]}
    assert llm["params"] == {"temperature": 0.3, "compact_token_threshold": 21299}
    assert llm["access_grants"] == webui.skills["arthouse"]["access_grants"] == [ALL]
    assert "arthouse" not in webui.models


def test_an_llm_picked_under_the_old_model_becomes_the_default(setup, webui, tmp_path):
    (tmp_path / "arthouse-provision.json").write_text(json.dumps({"pod_llm": "arthouse-llm"}))
    webui.models["arthouse"] = {"id": "arthouse", "base_model_id": "their/model", "meta": {},
                                "params": {"temperature": 0.3}}
    webui.config[DEFAULTS] = {"DEFAULT_MODELS": "arthouse"}
    setup().set_up("t", SKILLS)   # LLM_URL=none
    assert webui.config[DEFAULTS]["DEFAULT_MODELS"] == "their/model"
    assert list(webui.models) == ["their/model"]
    assert webui.models["their/model"]["params"] == {"temperature": 0.3}


@pytest.mark.parametrize("env", [{}, {"LLM_BASE_URL": MINE, "LLM_ALIAS": "other"}])
def test_the_llm_the_old_model_hid_is_seen_again(setup, webui, tmp_path, env):
    """Also when the volume is moved to a chat with another LLM and comes back later."""
    (tmp_path / "arthouse-provision.json").write_text(json.dumps({"pod_llm": "arthouse-llm"}))
    webui.models["arthouse"] = {"id": "arthouse", "base_model_id": "their/model",
                                "access_grants": [ALL]}
    group = {**ALL, "principal_type": "group", "principal_id": "g"}
    webui.models["their/model"] = {"id": "their/model", "access_grants": [group, ALL]}
    webui.models["arthouse-llm"] = {"id": "arthouse-llm", "meta": {"hidden": True}}
    setup(**env).set_up("t", SKILLS)
    assert "hidden" not in webui.models["arthouse-llm"]["meta"]
    # Those who could already use the LLM still can.
    assert webui.models["their/model"]["access_grants"] == [group, ALL]


def test_a_skill_that_is_not_saved_does_not_stop_the_setup(setup, webui, monkeypatch):
    webui.models["arthouse"] = {"id": "arthouse", "base_model_id": "arthouse-llm",
                                "access_grants": [ALL]}
    chat = setup(LLM_BASE_URL=POD)
    monkeypatch.setattr(chat, "save_skill", lambda *args: False)
    chat.set_up("t", SKILLS)
    assert "arthouse" not in webui.models and webui.models["arthouse-llm"]["access_grants"] == [ALL]


def test_a_compaction_limit_whose_record_was_lost(setup, webui, tmp_path):
    (tmp_path / "arthouse-provision.json").write_text(json.dumps(
        {"pod_llm": "arthouse-llm", "compaction": [True, 21299, 21299, ""]}))
    webui.models["arthouse"] = {"id": "arthouse", "base_model_id": "arthouse-llm"}
    webui.config["/api/v1/chats/config"] = {"CONTEXT_COMPACTION_TOKEN_THRESHOLD": 80000}
    setup(LLM_BASE_URL=POD).set_up("t", SKILLS)
    assert webui.models["arthouse-llm"]["params"]["compact_token_threshold"] == 21299


def test_a_compaction_limit_of_the_user_goes_to_the_llm(setup, webui, tmp_path):
    (tmp_path / "arthouse-provision.json").write_text(json.dumps(
        {"pod_llm": "arthouse-llm", "compaction": [True, 21299, 21299, ""]}))
    webui.models["arthouse"] = {"id": "arthouse", "base_model_id": "arthouse-llm"}
    webui.config["/api/v1/chats/config"] = {"CONTEXT_COMPACTION_TOKEN_THRESHOLD": 9000}
    for _ in range(2):
        setup(LLM_BASE_URL=POD).set_up("t", SKILLS)
        assert webui.models["arthouse-llm"]["params"]["compact_token_threshold"] == 9000


@pytest.mark.parametrize("step", ["set_model_defaults", "set_starters", "set_compaction",
                                  "set_summary_params", "drop_old_models"])
def test_a_setup_that_stopped_halfway(setup, webui, monkeypatch, step):
    """Its own values are not taken for the user's: they still follow what changes."""
    chat = setup(LLM_BASE_URL=POD, LLM_CTX="98304")
    with monkeypatch.context() as broken:
        broken.setattr(chat, step, lambda *args: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            chat.set_up("t", SKILLS)
    chat = setup(LLM_BASE_URL=POD, LLM_CTX="32768")
    monkeypatch.setattr(chat, "STARTERS", chat.STARTERS[:1])
    chat.set_up("t", SKILLS)
    assert webui.models["arthouse-llm"]["params"]["compact_token_threshold"] == 21299
    assert len(webui.config["/api/config"]["default_prompt_suggestions"]) == 1
    assert webui.config[DEFAULTS]["DEFAULT_MODELS"] == "arthouse-llm"


def test_what_the_user_chose_stays(setup, webui):
    chat = setup(LLM_BASE_URL=POD, DANBOORU_HTTP_TOKEN="d")
    chat.set_up("t", SKILLS)
    config = webui.config[DEFAULTS]
    config["DEFAULT_MODELS"] = "their/model"
    config["DEFAULT_MODEL_PARAMS"] = {"function_calling": "default"}
    # Saving the page of the defaults drops skillIds.
    config["DEFAULT_MODEL_METADATA"] = {"toolIds": ["server:mcp:arthouse", "theirs"],
                                        "capabilities": {"builtin_tools": True}}
    webui.models["arthouse-llm"]["params"]["compact_token_threshold"] = 5000
    webui.models["arthouse-llm"]["name"] = "My LLM"
    webui.skills["arthouse"]["is_active"] = False
    starters = {"default_prompt_suggestions": []}
    webui.config["/api/config"] = starters
    chat.set_up("t", SKILLS)
    config = webui.config[DEFAULTS]
    assert config["DEFAULT_MODELS"] == "their/model"
    assert config["DEFAULT_MODEL_PARAMS"] == {"function_calling": "default"}
    assert defaults(webui) == {"toolIds": ["server:mcp:arthouse", "theirs"],
                               "skillIds": ["arthouse"], "capabilities": {"builtin_tools": True}}
    assert webui.models["arthouse-llm"]["params"]["compact_token_threshold"] == 5000
    assert webui.models["arthouse-llm"]["name"] == "My LLM"
    assert webui.skills["arthouse"]["is_active"] is False
    assert webui.config["/api/config"] == starters


def test_another_llm_in_the_environment(setup, webui):
    setup(LLM_BASE_URL=MINE, LLM_ALIAS="one").set_up("t", SKILLS)
    webui.models["one"]["params"]["temperature"] = 0.3
    setup(LLM_BASE_URL=MINE, LLM_ALIAS="two").set_up("t", SKILLS)
    assert webui.config[DEFAULTS]["DEFAULT_MODELS"] == "two"
    # None at all: the default does not point to one that is gone.
    setup().set_up("t", SKILLS)
    assert webui.config[DEFAULTS]["DEFAULT_MODELS"] is None
    # And back to the first, which is the default again and kept its settings.
    setup(LLM_BASE_URL=MINE, LLM_ALIAS="one", LLM_CTX="98304").set_up("t", SKILLS)
    assert webui.config[DEFAULTS]["DEFAULT_MODELS"] == "one"
    assert webui.models["one"]["params"] == {"temperature": 0.3, "compact_token_threshold": 73728}


def test_the_pod_setup_is_the_same_on_a_second_boot(setup, webui):
    chat = setup(LLM_BASE_URL=POD, ARTHOUSE_SHARES_ATTACHMENTS="1")
    chat.set_up("t", SKILLS)
    first = json.dumps([webui.models, webui.skills, webui.config], sort_keys=True)
    chat.set_up("t", SKILLS)
    assert json.dumps([webui.models, webui.skills, webui.config], sort_keys=True) == first
    params = webui.config["/api/v1/system_model/config"]["SYSTEM_MODEL_PARAMS"]
    assert params == {"max_tokens": 1200, "custom_params": {"reasoning_budget_tokens": "0"}}


def test_the_summary_suits_a_provider_added_beside_the_pods_llm(setup, webui):
    """A provider may refuse llama-server's own parameter, and the parameters are for all."""
    chat = setup(LLM_BASE_URL=POD)
    chat.set_up("t", SKILLS)
    webui.config["/openai/config"] = connections([POD, MINE], ["none", "sk"])
    chat.set_up("t", SKILLS)
    params = webui.config["/api/v1/system_model/config"]["SYSTEM_MODEL_PARAMS"]
    assert params == {"max_tokens": 4096, "custom_params": {}}


def test_a_connection_of_the_user_to_the_pods_address(setup, webui, tmp_path):
    """A 0.19 pod with LLM_URL=none and a server of the user's own on port 8000."""
    (tmp_path / "arthouse-provision.json").write_text(json.dumps({"pod_llm": "arthouse-llm"}))
    theirs = connections([POD], ["their-key"], {"0": {"b": 2}})
    webui.config["/openai/config"] = theirs
    setup().set_up("t", SKILLS)
    assert webui.config["/openai/config"] == theirs


@pytest.mark.parametrize("status, answer", [(200, True), (401, False), (404, False), (503, True)])
def test_is_llama_server(monkeypatch, status, answer):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"owned_by": "llamacpp"}]}).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    chat = load(monkeypatch, LLM_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1")
    assert chat.is_llama_server() is answer
    server.shutdown()


@pytest.fixture
def mcp_server():
    """Serve an MCP server over HTTP and return its address."""
    mcpserver = pytest.importorskip("mcp.server.mcpserver")
    uvicorn = pytest.importorskip("uvicorn")
    running = []

    def serve(skills):
        app = mcpserver.MCPServer("arthouse")
        for name, text in skills.items():
            app.add_resource(_text(name, text))
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app.streamable_http_app(), port=port,
                                               log_level="error"))
        threading.Thread(target=server.run, daemon=True).start()
        while not server.started:
            time.sleep(0.05)
        running.append(server)
        return f"http://127.0.0.1:{port}/mcp"

    yield serve
    for server in running:
        server.should_exit = True


def _text(name, text):
    from mcp.server.mcpserver.resources import TextResource
    return TextResource(uri=f"skill://{name}/SKILL.md", name=name, text=text)


def test_skills_over_mcp(monkeypatch, mcp_server):
    url = mcp_server({"generate-video": SKILLS[1], "generate-image": SKILLS[0]})
    chat = load(monkeypatch, ARTHOUSE_SKILLS_FROM="mcp", ARTHOUSE_MCP_URL=url)
    assert chat.load_skills() == SKILLS


def test_an_arthouse_without_the_skills(monkeypatch, mcp_server):
    chat = load(monkeypatch, ARTHOUSE_SKILLS_FROM="mcp", ARTHOUSE_MCP_URL=mcp_server({}))
    with pytest.raises(chat.NoSkills, match="too old"):
        chat.load_skills()


def test_an_arthouse_that_does_not_answer(monkeypatch):
    pytest.importorskip("mcp.client.streamable_http")
    chat = load(monkeypatch, ARTHOUSE_SKILLS_FROM="mcp",
                ARTHOUSE_MCP_URL="http://127.0.0.1:9/mcp")
    with pytest.raises(chat.NoSkills, match="does not answer"):
        chat.load_skills()
