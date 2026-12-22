#!/bin/bash
# =============================================================================
#  Open WebUI at build time, the same in both chat images (Dockerfile, for the pod, and
#  lite/Dockerfile): its own venv, CPU-only torch and the patches in this folder.
#
#  usage: install-open-webui.sh <version> <folder with the patches>
#  Needs uv and node (which checks that the patched page still parses).
# =============================================================================
set -euo pipefail
version="$1" patches="$2"
python=/opt/open-webui/bin/python
package=/opt/open-webui/lib/python3.12/site-packages/open_webui

# CPU-only torch: Open WebUI only uses it for its local embedding model. The venv's
# python is named explicitly: the pod's base sets UV_SYSTEM_PYTHON=1, and without it uv
# installs into the system python, over ComfyUI's CUDA torch.
uv venv /opt/open-webui --python 3.12
uv pip install --python "$python" --no-cache \
    --index-url https://download.pytorch.org/whl/cpu torch
uv pip install --python "$python" --no-cache "open-webui==$version"
"$python" -c "import open_webui"

# Show the MCP servers' progress (arthouse's "Step 12 of 20") as the status line under
# the reply. Fails the build if this Open WebUI version no longer matches. The patched
# files are compiled, not imported: importing Open WebUI's modules needs
# WEBUI_SECRET_KEY and a data folder, which the build has neither of.
"$python" "$patches/open-webui-progress.py" "$package"
"$python" -m py_compile "$package/utils/middleware.py" "$package/utils/mcp/client.py"

# MCP App pages (the mask painter, the timeline) call their own page-only tools
# (`visibility: ["app"]`) on every click; Open WebUI asks "Tool call" for each one.
# Skip that dialog for those tools only: tools the model can call still ask, and
# downloads still ask. A message a page sends to the chat skips its own dialog only for
# arthouse's pages (OPEN_WEBUI_TRUSTED_APP_MESSAGES); other servers' pages ask. Fails
# the build if this Open WebUI version no longer matches. The checks after it confirm
# both edits are in and that the patched frontend chunk still parses (as a module:
# plain --check skips ESM).
"$python" "$patches/open-webui-app-tools.py" "$package"
"$python" -m py_compile "$package/routers/tools.py"
grep -q "'app_tools': sorted(" "$package/routers/tools.py"
grep -q "'trusted_messages': server_id in" "$package/routers/tools.py"
chunk=$(grep -l '.app_tools||\[\]).includes(' "$package"/frontend/_app/immutable/chunks/*.js)
[ -n "$chunk" ]
grep -q '.trusted_messages&&!await' "$chunk"
node --check --input-type=module < "$chunk"
