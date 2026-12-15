"""Let an MCP App page call its own page-only tools without a "Tool call" dialog.

Open WebUI 0.14.0 asks the user to confirm every tools/call an MCP App page makes,
even for tools the server marked `_meta.ui.visibility: ["app"]`, which the model can
never call and which exist only to carry what the user did on the page (arthouse's
save_mask, save_sketch, save_picture, scene_edit). Each click on the page's own
button then pops a dialog with raw JSON. This patch:

1. backend: the page's `ui/resource` answer also lists the server's app-only tools;
2. frontend: oncalltool skips the dialog when the tool is in that list. Tools the
   model can also call still ask, as before. The backend still refuses any tool the
   page may not call.

Usage: python open-webui-app-tools.py <site-packages>/open_webui
Fails the build when a target is not found exactly once: a new Open WebUI version
needs this patch checked again (or dropped, if it stops asking for app-only tools).
"""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
MARK = "app_tools"


def patch_backend():
    path = root / "routers" / "tools.py"
    text = path.read_text(encoding="utf-8")
    if "'app_tools'" in text:
        return
    old = "                        'tool': origin,\n"
    new = (old +
           "                        'app_tools': sorted(\n"
           "                            name for name, tool in client.tool_definitions.items()\n"
           "                            if tool_visible_to(tool, 'app') and not tool_visible_to(tool, 'model')\n"
           "                        ),\n")
    if text.count(old) != 1:
        sys.exit("patch target not found once in routers/tools.py: 'tool': origin")
    path.write_text(text.replace(old, new), encoding="utf-8")


CALL = re.compile(
    r'oncalltool=async\(\{name:(?P<name>[\w$]+),arguments:[\w$]+\},[\w$]+\)=>\{'
    r'(?P<body>[\s\S]{0,300}?)'
    r'if\(!await (?P<ask>[\w$]+\([\w$]+\(\)\.t\("Tool call"\),[\w$]+,[\w$]+\))\)'
    r'throw new Error\("Tool call cancelled"\)')
RESOURCE = re.compile(r'toolInfo:\{tool:(?P<res>[\w$]+)\.tool\}')


def patch_frontend():
    chunks = root / "frontend" / "_app" / "immutable" / "chunks"
    hits = [p for p in chunks.glob("*.js") if '"Tool call cancelled"' in p.read_text(encoding="utf-8")]
    if len(hits) != 1:
        sys.exit(f"expected one frontend chunk with the tool call dialog, found {len(hits)}")
    path = hits[0]
    text = path.read_text(encoding="utf-8")
    if f".{MARK}" in text:
        return
    calls, resources = CALL.findall(text), RESOURCE.findall(text)
    if len(calls) != 1 or len(resources) != 1:
        sys.exit(f"frontend targets not found once in {path.name}: {len(calls)} calls, {len(resources)} resources")
    res = resources[0]
    if res == calls[0][0]:
        sys.exit(f"frontend names clash in {path.name}: {res}")

    def fix(m):
        return (m.group(0)
                .replace(f'if(!await {m.group("ask")})',
                         f'if(!({res}.{MARK}||[]).includes({m.group("name")})&&!await {m.group("ask")})'))

    text = CALL.sub(fix, text)
    text = re.sub(r"\n//# sourceMappingURL=[^\n]*\s*$", "\n", text)
    path.write_text(text, encoding="utf-8")
    # The source map would now point at the wrong columns; Open WebUI works without it.
    path.with_name(path.name + ".map").unlink(missing_ok=True)


patch_backend()
patch_frontend()
