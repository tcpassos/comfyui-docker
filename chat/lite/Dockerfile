# =============================================================================
#  arthouse-chat: the chat of comfyui-cloud-chat on its own, for a computer without a
#  big GPU. Open WebUI here, ComfyUI and arthouse on a pod (comfyui-cloud-chat with
#  CHAT=off), and the LLM wherever LLM_BASE_URL points: a program on this computer, an
#  API, a serverless endpoint. No CUDA, no ComfyUI, no LLM.
#
#  Build (the context is chat/, whose files both images share):
#    docker build -f chat/lite/Dockerfile -t tcpassos/arthouse-chat:<version> chat
#
#  Run: see README.md and compose.yaml in this folder.
# =============================================================================

FROM node:22-slim AS node

# ----- The searches beside the chat --------------------------------------------
# Civitai's server and the list of what the LLM may call come with arthouse, Danbooru's
# is a package. Use the arthouse of the same release. (This Python image has git.)
FROM python:3.12 AS sources
ARG ARTHOUSE_REPO=https://github.com/tcpassos/arthouse
ARG ARTHOUSE_REF=v0.23.0
ARG DANBOORU_REPO=https://github.com/tcpassos/mcp-danbooru
ARG DANBOORU_REF=v0.2.0
RUN git clone -q --depth 1 --branch "${ARTHOUSE_REF}" "${ARTHOUSE_REPO}" /src/arthouse \
    && git clone -q --depth 1 --branch "${DANBOORU_REF}" "${DANBOORU_REPO}" /src/mcp-danbooru
# Of arthouse, only what runs beside the chat. Its own instructions come from the pod.
RUN mkdir -p /out/arthouse/skills && cd /src/arthouse \
    && cp -r .mcp.json LICENSE vendor /out/arthouse/ \
    && for file in skills/*/integration.json; do \
        cp -r "$(dirname "$file")" /out/arthouse/skills/; done \
    && test -f /out/arthouse/vendor/civitai-mcp-server.mjs \
    && test -f /out/arthouse/skills/civitai/integration.json

# ----- The chat ------------------------------------------------------------------
FROM python:3.12-slim
ARG OPEN_WEBUI_VERSION=0.14.0

RUN pip install --no-cache-dir uv
COPY --from=node /usr/local/bin/node /usr/local/bin/node

COPY install-open-webui.sh patches/ /tmp/open-webui/
RUN bash /tmp/open-webui/install-open-webui.sh "${OPEN_WEBUI_VERSION}" /tmp/open-webui \
    && rm -r /tmp/open-webui

# The embedding model of its tag search is downloaded now, so the chat starts without it.
ENV FASTEMBED_CACHE_PATH=/opt/fastembed
COPY --from=sources /src/mcp-danbooru /tmp/mcp-danbooru
RUN uv venv -q /opt/mcp-danbooru --python 3.12 \
    && uv pip install -q --no-cache --python /opt/mcp-danbooru/bin/python \
        /tmp/mcp-danbooru \
    && /opt/mcp-danbooru/bin/python -c "from mcp_danbooru.tag_search import warm; warm()" \
    && rm -r /tmp/mcp-danbooru

COPY --from=sources /out/arthouse /opt/arthouse

COPY provision-webui.py /usr/local/bin/arthouse-provision-webui
COPY run-open-webui.sh /usr/local/bin/arthouse-run-open-webui
COPY lite/start.sh /usr/local/bin/arthouse-chat-start
RUN chmod +x /usr/local/bin/arthouse-provision-webui /usr/local/bin/arthouse-run-open-webui \
              /usr/local/bin/arthouse-chat-start

VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=3 \
    CMD ["python3", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8080/health', timeout=4)"]

ENTRYPOINT ["/usr/local/bin/arthouse-chat-start"]
