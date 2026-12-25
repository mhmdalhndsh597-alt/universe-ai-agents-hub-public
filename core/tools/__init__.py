"""Explicit, read-only-safe tool dispatch surface for agent templates.

The exported registry is intentionally fixed: callers cannot request imports by
module or function name. Importing this package performs no network activity.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from . import code_executor_tool, file_analyzer_tool, github_manager_tool, web_search_tool


def search_web_tool(inputs: Mapping[str, Any]) -> list[dict[str, str]]:
    """Run a bounded web search using validated tool arguments."""
    return web_search_tool.search_web(
        inputs["query"], inputs.get("max_results", 5)
    )


def analyze_bytes_tool(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Analyze caller-supplied bytes; no filesystem access is performed."""
    return file_analyzer_tool.analyze_bytes(
        inputs["filename"], inputs["content"], inputs.get("max_bytes", file_analyzer_tool.MAX_BYTES)
    )


def analyze_file_tool(inputs: Mapping[str, Any], allowed_root: str) -> dict[str, Any]:
    """Analyze a file strictly beneath the agent's configured root."""
    return file_analyzer_tool.analyze_file(inputs["path"], allowed_root=allowed_root)


def execute_python_tool(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Run explicitly supplied code through the Docker-only sandbox adapter."""
    return code_executor_tool.execute_python(
        inputs["code"], inputs.get("timeout_seconds", code_executor_tool.DEFAULT_TIMEOUT_SECONDS)
    )


def github_issues_tool(inputs: Mapping[str, Any]) -> list[dict[str, Any]]:
    """List read-only GitHub issues."""
    return github_manager_tool.list_issues(
        inputs["repo"], inputs.get("state", "open"), inputs.get("limit", github_manager_tool.DEFAULT_RESULT_LIMIT)
    )


def github_pull_requests_tool(inputs: Mapping[str, Any]) -> list[dict[str, Any]]:
    """List read-only GitHub pull requests."""
    return github_manager_tool.list_pull_requests(
        inputs["repo"], inputs.get("state", "open"), inputs.get("limit", github_manager_tool.DEFAULT_RESULT_LIMIT)
    )


TOOL_NAMES = frozenset(
    {
        "search_web",
        "analyze_bytes",
        "analyze_file",
        "execute_python",
        "github_issues",
        "github_pull_requests",
    }
)

# Immutable by design; all callables are statically defined above.
TOOL_DISPATCH: Mapping[str, Callable[..., Any]] = MappingProxyType(
    {
        "search_web": search_web_tool,
        "analyze_bytes": analyze_bytes_tool,
        "analyze_file": analyze_file_tool,
        "execute_python": execute_python_tool,
        "github_issues": github_issues_tool,
        "github_pull_requests": github_pull_requests_tool,
    }
)

__all__ = ["TOOL_NAMES", "TOOL_DISPATCH"]
