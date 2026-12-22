#!/bin/bash
# Open WebUI with the settings both chat images share. The caller gives, in the
# environment: DATA_DIR, HF_HOME, WEBUI_URL, WEBUI_SECRET_KEY and the first LLM connection
# (OPENAI_API_BASE_URL, OPENAI_API_KEY). Its arguments go to `open-webui serve`.
# The extra calls to the LLM (titles, tags, follow-ups, autocomplete) are off: each one
# would push the chat's instructions out of a local LLM's cache.
exec env \
    WEBUI_AUTH=True \
    ENABLE_OLLAMA_API=False \
    OPEN_WEBUI_TRUSTED_APP_MESSAGES="${OPEN_WEBUI_TRUSTED_APP_MESSAGES-arthouse}" \
    ENABLE_TITLE_GENERATION=False ENABLE_TAGS_GENERATION=False \
    ENABLE_FOLLOW_UP_GENERATION=False ENABLE_AUTOCOMPLETE_GENERATION=False \
    /opt/open-webui/bin/open-webui serve "$@"
