"""Reusable agent wrapper that combines text generation with explicit tool calls.

Tools are opt-in per run. Model output is never parsed as a tool request and is
never executed; code execution requires code supplied directly in ``tool_inputs``
and is delegated to the Docker-only executor.
"""
from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from core.llm_provider import generate_text
from core.tools import TOOL_DISPATCH, TOOL_NAMES


_INPUT_FIELDS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "search_web": (frozenset({"query", "max_results"}), frozenset({"query"})),
    "analyze_bytes": (
        frozenset({"filename", "content", "max_bytes"}),
        frozenset({"filename", "content"}),
    ),
    "analyze_file": (frozenset({"path"}), frozenset({"path"})),
    "execute_python": (
        frozenset({"code", "timeout_seconds"}),
        frozenset({"code"}),
    ),
    "github_issues": (
        frozenset({"repo", "state", "limit"}),
        frozenset({"repo"}),
    ),
    "github_pull_requests": (
        frozenset({"repo", "state", "limit"}),
        frozenset({"repo"}),
    ),
}


class AgentTemplate:
    """Generate a response and optionally run explicitly selected safe tools.

    ``available_tools`` is the agent's fixed capability set. ``selected_tools``
    must be supplied explicitly for each run; its default is empty. For
    ``analyze_file``, ``allowed_root`` (or ``AGENT_ALLOWED_ROOT``) is trusted
    configuration and cannot be overridden through per-run tool inputs.
    """

    def __init__(
        self,
        id: str,
        name: str,
        description: str,
        available_tools: Sequence[str],
        *,
        allowed_root: str | os.PathLike[str] | None = None,
    ) -> None:
        self.id = self._required_text(id, "id")
        self.name = self._required_text(name, "name")
        self.description = self._required_text(description, "description")
        if isinstance(available_tools, (str, bytes)) or not isinstance(available_tools, Sequence):
            raise ValueError("available_tools must be a sequence of allowed tool names")
        configured: list[str] = []
        for tool_name in available_tools:
            if not isinstance(tool_name, str) or tool_name not in TOOL_NAMES:
                raise ValueError(f"unknown available tool: {tool_name!r}")
            if tool_name in configured:
                raise ValueError(f"duplicate available tool: {tool_name}")
            configured.append(tool_name)
        self.available_tools = tuple(configured)

        configured_root = allowed_root
        if configured_root is None:
            configured_root = os.environ.get("AGENT_ALLOWED_ROOT") or None
        self.allowed_root: Path | None = None
        if configured_root is not None:
            try:
                root = Path(configured_root).resolve(strict=True)
            except (OSError, RuntimeError, TypeError, ValueError):
                raise ValueError("allowed_root must identify an existing directory") from None
            if not root.is_dir():
                raise ValueError("allowed_root must identify an existing directory")
            self.allowed_root = root

    @staticmethod
    def _required_text(value: Any, field: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
        return value.strip()

    def _validate_selection(self, selected_tools: Sequence[str] | None) -> list[str]:
        if selected_tools is None:
            return []
        if isinstance(selected_tools, (str, bytes)) or not isinstance(selected_tools, Sequence):
            raise ValueError("selected_tools must be a sequence; tools are off by default")
        selected: list[str] = []
        for tool_name in selected_tools:
            if not isinstance(tool_name, str) or tool_name not in TOOL_NAMES:
                raise ValueError(f"unknown selected tool: {tool_name!r}")
            if tool_name not in self.available_tools:
                raise ValueError(f"tool is not allowed for this agent: {tool_name}")
            if tool_name in selected:
                raise ValueError(f"duplicate selected tool: {tool_name}")
            selected.append(tool_name)
        return selected

    @staticmethod
    def _validated_inputs(
        tool_name: str, raw_inputs: Any
    ) -> Mapping[str, Any]:
        if raw_inputs is None:
            raw_inputs = {}
        if not isinstance(raw_inputs, Mapping):
            raise ValueError(f"inputs for {tool_name} must be a mapping")
        allowed_fields, required_fields = _INPUT_FIELDS[tool_name]
        unknown = set(raw_inputs) - allowed_fields
        if unknown:
            raise ValueError(f"unsupported input field(s) for {tool_name}: {', '.join(sorted(map(str, unknown)))}")
        missing = required_fields - set(raw_inputs)
        if missing:
            raise ValueError(f"missing required input field(s) for {tool_name}: {', '.join(sorted(missing))}")
        return raw_inputs

    def run(
        self,
        prompt: str,
        provider: str = "auto",
        selected_tools: Sequence[str] | None = None,
        tool_inputs: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Generate text and invoke only the explicitly selected tools once.

        Tool inputs are keyed by fixed tool name. Per-tool validation or runtime
        errors are returned as sanitized entries while other selected tools
        continue. Invalid tool names, disallowed selections, or malformed
        top-level inputs are rejected with ``ValueError``.
        """
        selected = self._validate_selection(selected_tools)
        if tool_inputs is None:
            inputs_by_tool: Mapping[str, Mapping[str, Any]] = {}
        elif isinstance(tool_inputs, Mapping):
            inputs_by_tool = tool_inputs
        else:
            raise ValueError("tool_inputs must be a mapping keyed by selected tool name")
        unexpected_input_tools = set(inputs_by_tool) - set(selected)
        if unexpected_input_tools:
            names = ", ".join(sorted(map(str, unexpected_input_tools)))
            raise ValueError(f"tool_inputs supplied for unselected tool(s): {names}")

        generation = generate_text(prompt, provider=provider)
        tool_results: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        for tool_name in selected:
            try:
                inputs = self._validated_inputs(tool_name, inputs_by_tool.get(tool_name))
                if tool_name == "analyze_file":
                    if self.allowed_root is None:
                        raise ValueError(
                            "analyze_file requires allowed_root or AGENT_ALLOWED_ROOT configuration"
                        )
                    result = TOOL_DISPATCH[tool_name](inputs, str(self.allowed_root))
                else:
                    # Static name-to-callable dispatch only. Never derive a module,
                    # attribute, or executable code from prompt/model output.
                    result = TOOL_DISPATCH[tool_name](inputs)
                available = not (isinstance(result, Mapping) and result.get("available") is False)
                entry: dict[str, Any] = {"ok": available, "result": result}
                if not available:
                    entry["error"] = str(result.get("reason") or "tool unavailable")
            except ValueError as exc:
                entry = {"ok": False, "error": str(exc)}
            except Exception:
                # Avoid leaking provider, filesystem, or subprocess exception details.
                entry = {"ok": False, "error": "tool execution failed"}
            tool_results[tool_name] = entry
            if not entry["ok"]:
                errors.append(f"{tool_name}: {entry['error']}")

        return {
            "success": not errors,
            "agent": {"id": self.id, "name": self.name},
            "generation": generation,
            "tool_results": tool_results,
            "errors": errors,
        }


__all__ = ["AgentTemplate"]
