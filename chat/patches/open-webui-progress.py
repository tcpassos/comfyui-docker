"""Show MCP progress notifications as Open WebUI's status line, under the reply.

Open WebUI 0.14.0 asks MCP servers for no progress (its call_tool passes no
progress_callback), so arthouse's "Loading the model", "Step 12 of 20" never reach
the chat. This patch passes a callback that turns each notification into a `status`
event, the same grey line Open WebUI shows for its own web search, and hides the line
when the tool returns. Until Open WebUI does this itself.

Usage: python open-webui-progress.py <site-packages>/open_webui
Fails the build when a target text is not found exactly once: a new Open WebUI
version needs this patch checked again (or dropped, if it shows progress by itself).
"""
import sys
from pathlib import Path

root = Path(sys.argv[1])


def patch(rel, old, new):
    path = root / rel
    text = path.read_text()
    if new in text:
        return
    if text.count(old) != 1:
        sys.exit(f"patch target not found once in {rel}: {old[:60]!r}")
    path.write_text(text.replace(old, new))


patch("utils/mcp/client.py",
      "async def call_tool_raw(self, function_name: str, function_args: dict) -> dict:",
      "async def call_tool_raw(self, function_name: str, function_args: dict, progress_callback=None) -> dict:")
patch("utils/mcp/client.py",
      "result = await self.client.call_tool(function_name, function_args, read_timeout_seconds=tool_call_timeout)",
      "result = await self.client.call_tool(function_name, function_args, read_timeout_seconds=tool_call_timeout,\n"
      "                                            progress_callback=progress_callback)")
patch("utils/mcp/client.py",
      "async def call_tool(self, function_name: str, function_args: dict) -> list[dict] | MCPAppResult:\n"
      "        raw = await self.call_tool_raw(function_name, function_args)",
      "async def call_tool(self, function_name: str, function_args: dict, progress_callback=None) -> list[dict] | MCPAppResult:\n"
      "        raw = await self.call_tool_raw(function_name, function_args, progress_callback)")
patch("utils/middleware.py",
      """                                async def tool_function(**kwargs):
                                    return await client.call_tool(
                                        function_name,
                                        function_args=kwargs,
                                    )
""",
      """                                async def tool_function(**kwargs):
                                    # The SDK runs each progress callback as a task of
                                    # its own: the lock keeps a late one from showing
                                    # the line again after the tool returned.
                                    lock, state = asyncio.Lock(), {'shown': None, 'closed': False}

                                    async def progress(value, total, message):
                                        if not event_emitter:
                                            return
                                        text = message or (f'{round(100 * value / total)}%' if total else '')
                                        if not text:
                                            return
                                        async with lock:
                                            if state['closed']:
                                                return
                                            state['shown'] = text
                                            await event_emitter({'type': 'status', 'data': {
                                                'action': 'tool_progress', 'description': text, 'done': False}})

                                    try:
                                        return await client.call_tool(
                                            function_name,
                                            function_args=kwargs,
                                            progress_callback=progress,
                                        )
                                    finally:
                                        async with lock:
                                            state['closed'] = True
                                            if state['shown'] and event_emitter:
                                                try:
                                                    await event_emitter({'type': 'status', 'data': {
                                                        'action': 'tool_progress', 'description': state['shown'],
                                                        'done': True, 'hidden': True}})
                                                except Exception:
                                                    # The tool's result matters more than hiding the line.
                                                    log.exception('could not close the progress status')
""")
print("patched", root)
