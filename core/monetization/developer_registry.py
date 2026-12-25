"""Developer and agent manifest validation for the proposed 80/20 program."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Protocol

CATEGORIES = {"programming", "research", "automation", "content", "multi_agent", "multi-agent"}
STATUSES = {"draft", "pending_review", "approved", "suspended"}
REQUIRED_FIELDS = {
    "agent_id", "developer_id", "name", "description", "category",
    "developer_share_percent", "platform_share_percent", "status",
}
ALLOWED_FIELDS = REQUIRED_FIELDS | {"version"}
SECRET_FIELD_PATTERN = re.compile(r"(secret|password|api.?key|access.?token|private.?key|wallet)", re.I)
SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class AgentRegistrar(Protocol):
    def register_agent(self, manifest: dict[str, Any]) -> dict[str, Any]: ...


def validate_manifest(manifest: Any) -> list[str]:
    if not isinstance(manifest, dict):
        return ["manifest must be a JSON object"]
    errors = [f"missing required field: {key}" for key in sorted(REQUIRED_FIELDS - manifest.keys())]
    errors.extend(f"unsupported field: {key}" for key in sorted(manifest.keys() - ALLOWED_FIELDS))
    for key in manifest:
        if SECRET_FIELD_PATTERN.search(str(key)):
            errors.append(f"secret-like field is forbidden: {key}")
    for field in ("agent_id", "developer_id"):
        value = manifest.get(field)
        if not isinstance(value, str) or not SLUG_PATTERN.fullmatch(value):
            errors.append(f"{field} must be a lowercase slug of 2-63 characters")
    for field, minimum, maximum in (("name", 2, 100), ("description", 8, 2000)):
        value = manifest.get(field)
        if not isinstance(value, str) or not minimum <= len(value) <= maximum:
            errors.append(f"{field} must be a string of {minimum}-{maximum} characters")
    if manifest.get("category") not in CATEGORIES:
        errors.append(f"category must be one of: {', '.join(sorted(CATEGORIES))}")
    if manifest.get("status") not in STATUSES:
        errors.append(f"status must be one of: {', '.join(sorted(STATUSES))}")
    if type(manifest.get("developer_share_percent")) is not int or manifest.get("developer_share_percent") != 80:
        errors.append("developer_share_percent must be exactly 80")
    if type(manifest.get("platform_share_percent")) is not int or manifest.get("platform_share_percent") != 20:
        errors.append("platform_share_percent must be exactly 20")
    version = manifest.get("version", "1.0.0")
    if not isinstance(version, str) or len(version) > 32:
        errors.append("version must be a string of at most 32 characters")
    return errors


def load_manifest(path: str | Path) -> dict[str, Any]:
    manifest_path = Path(path)
    if manifest_path.name != "agent_manifest.json":
        raise ValueError("agent manifest file must be named agent_manifest.json")
    with manifest_path.open(encoding="utf-8") as handle:
        manifest = json.load(handle)
    errors = validate_manifest(manifest)
    if errors:
        raise ValueError("Invalid agent manifest: " + "; ".join(errors))
    return manifest


def discover_manifests(root: str | Path = "agents") -> list[dict[str, Any]]:
    root_path = Path(root).resolve()
    if not root_path.exists():
        return []
    manifests: list[dict[str, Any]] = []
    for candidate in sorted(root_path.rglob("agent_manifest.json")):
        if candidate.is_symlink() or not candidate.resolve().is_relative_to(root_path):
            continue
        manifests.append(load_manifest(candidate))
    return manifests


def register_manifest(path: str | Path, registrar: AgentRegistrar) -> dict[str, Any]:
    """Validate a manifest and hand it to the persistence layer for human review."""
    return registrar.register_agent(load_manifest(path))
