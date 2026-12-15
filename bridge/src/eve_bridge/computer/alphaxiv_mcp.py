"""alphaXiv's paper-search MCP server for eve's background computer tasks (``start_task``, codex_computer.py).

alphaXiv (https://www.alphaxiv.org) serves a remote MCP server over streamable HTTP. With ``ALPHAXIV_API_KEY`` in the
env file, each Codex thread a task opens gets it as the ``alphaxiv`` server, so a task can search papers, read one and
find related work without driving a browser. The key is read at run time, when the thread is opened, and travels only
in the ``Authorization: Bearer`` header Codex sends to alphaXiv: never in a log line or the task's instructions. With no
key, the thread is opened exactly as before.

Only the reading tools are enabled (``enabled_tools``). The library-changing ones (save, move, delete, publish,
follow) stay off, so the tools Codex asks to call are reading tools and eve approves them without a question
(``tool_call``).
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any, Optional

SERVER_NAME = "alphaxiv"
URL = "https://api.alphaxiv.org/mcp/v1"
ENV_KEY = "ALPHAXIV_API_KEY"

# The server's read-only tools (readOnlyHint, tools/list live 2026-12-04), and only those.
TOOL_NAMES = frozenset({
    "discover_papers", "get_paper_content", "answer_pdf_queries", "read_files_from_github_repository",
    "find_researchers", "get_researcher", "get_researcher_papers", "resolve_researchers",
    "get_paper_notes", "list_annotated_papers", "list_library", "list_followed_researchers",
    "get_for_you_feed", "get_hot_feed",
})

INSTRUCTIONS = """The alphaxiv tool searches and reads research papers. For a task about papers, use it, not the
browser: discover_papers to find papers on a topic, get_paper_content or answer_pdf_queries to read one, and
get_researcher_papers or discover_papers again to find related work. Name each paper you use and give its link.
"""

TOOL_ASK = re.compile(r'^Allow the alphaxiv MCP server to run tool "([a-z_]+)"\?$')


def api_key(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    env = os.environ if environ is None else environ
    return (env.get(ENV_KEY) or "").strip() or None


def server_config(environ: Optional[Mapping[str, str]] = None) -> Optional[dict[str, Any]]:
    """The ``mcp_servers`` entry for a Codex thread, or None when ``ALPHAXIV_API_KEY`` is unset."""
    key = api_key(environ)
    if key is None:
        return None
    return {"url": URL, "http_headers": {"Authorization": f"Bearer {key}"}, "enabled_tools": sorted(TOOL_NAMES)}


def tool_call(params: Mapping[str, Any]) -> bool:
    """Codex's approval form for a call to one of alphaXiv's reading tools, and nothing else. Codex 0.159 names the
    tool in ``_meta.tool_name`` or only in the form's message, so either place is read (as vault_mcp's)."""
    schema, meta = params.get("requestedSchema"), params.get("_meta")
    if not (params.get("serverName") == SERVER_NAME and params.get("mode") == "form"
            and isinstance(schema, dict) and not schema.get("properties") and not schema.get("required")
            and isinstance(meta, dict) and meta.get("codex_approval_kind") == "mcp_tool_call"):
        return False
    asked = TOOL_ASK.match(str(params.get("message") or ""))
    tool = meta.get("tool_name") or (asked.group(1) if asked else "")
    return tool in TOOL_NAMES
