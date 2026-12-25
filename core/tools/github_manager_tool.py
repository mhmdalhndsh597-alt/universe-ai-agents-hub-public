"""Read-only, bounded GitHub issues and pull-request REST adapter.

The adapter makes no requests at import time. Network and provider failures return
an empty list, and only explicitly selected, bounded fields are exposed.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

API_BASE_URL = "https://api.github.com"
REQUEST_TIMEOUT_SECONDS = 10
DEFAULT_RESULT_LIMIT = 20
MAX_RESULTS = 100
MAX_RESPONSE_BYTES = 2_000_000
_FIELD_MAX_CHARS = 2_000
_LABELS_MAX = 30
_COMPONENT_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?$")
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")


def _validated_repo(repo: str) -> str:
    if not isinstance(repo, str):
        raise ValueError("repo must be in owner/repo format")
    parts = repo.split("/")
    if len(parts) != 2:
        raise ValueError("repo must be in owner/repo format")
    owner, name = parts
    if (
        len(owner) > 39
        or not _OWNER_RE.fullmatch(owner)
        or len(name) > 100
        or not _COMPONENT_RE.fullmatch(name)
        or name in {".", ".."}
    ):
        raise ValueError("repo must be in owner/repo format")
    return f"{owner}/{name}"


def _repo_is_allowed(repo: str) -> bool:
    configured = os.environ.get("GITHUB_ALLOWED_REPOS")
    if configured is None or not configured.strip():
        return True

    entries = [entry.strip() for entry in configured.split(",")]
    if any(not entry for entry in entries):
        return False
    try:
        allowed = {_validated_repo(entry).casefold() for entry in entries}
    except ValueError:
        return False
    return repo.casefold() in allowed


def _validated_limit(limit: int) -> int:
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")
    return min(limit, MAX_RESULTS)


def _validated_state(state: str) -> str:
    if not isinstance(state, str) or state not in {"open", "closed", "all"}:
        raise ValueError("state must be 'open', 'closed', or 'all'")
    return state


def _auth_token() -> str | None:
    token = os.environ.get("GITHUB_TOKEN")
    if token is None or not token:
        return None
    # Do not allow malformed environment values to become request headers.
    if token != token.strip() or "\r" in token or "\n" in token:
        raise ValueError("invalid GITHUB_TOKEN configuration")
    return token


def _safe_text(value: Any, token: str | None = None, limit: int = _FIELD_MAX_CHARS) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if token:
        text = text.replace(token, "[REDACTED]")
    return text[:limit]


def _safe_github_url(value: Any, token: str | None) -> str:
    url = _safe_text(value, token, limit=500)
    if not url:
        return ""
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme.lower() != "https"
            or parsed.hostname != "github.com"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
        ):
            return ""
    except ValueError:
        return ""
    return url


def _sanitize_item(item: Any, token: str | None, *, pull_request: bool) -> dict[str, Any] | None:
    if not isinstance(item, Mapping):
        return None
    number = item.get("number")
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        return None

    title = _safe_text(item.get("title"), token)
    state = _safe_text(item.get("state"), token, limit=20)
    if not title or state not in {"open", "closed"}:
        return None

    user_value = item.get("user")
    user = _safe_text(user_value.get("login"), token, limit=100) if isinstance(user_value, Mapping) else ""
    labels: list[str] = []
    raw_labels = item.get("labels")
    if isinstance(raw_labels, list):
        for label in raw_labels[:_LABELS_MAX]:
            label_name = _safe_text(label.get("name"), token, limit=100) if isinstance(label, Mapping) else ""
            if label_name:
                labels.append(label_name)

    result: dict[str, Any] = {
        "number": number,
        "title": title,
        "state": state,
        "body": _safe_text(item.get("body"), token),
        "html_url": _safe_github_url(item.get("html_url"), token),
        "user": user,
        "labels": labels,
        "created_at": _safe_text(item.get("created_at"), token, limit=64),
        "updated_at": _safe_text(item.get("updated_at"), token, limit=64),
    }
    if pull_request:
        result["draft"] = item.get("draft") if isinstance(item.get("draft"), bool) else False
        head = item.get("head")
        base = item.get("base")
        result["head_ref"] = _safe_text(head.get("ref"), token, limit=256) if isinstance(head, Mapping) else ""
        result["base_ref"] = _safe_text(base.get("ref"), token, limit=256) if isinstance(base, Mapping) else ""
    return result


def _request_items(repo: str, endpoint: str, state: str, limit: int) -> list[dict[str, Any]]:
    normalized_repo = _validated_repo(repo)
    if not _repo_is_allowed(normalized_repo):
        raise ValueError("repository is not allowed")
    normalized_state = _validated_state(state)
    result_limit = _validated_limit(limit)
    try:
        token = _auth_token()
    except ValueError:
        return []

    query = urlencode({"state": normalized_state, "per_page": result_limit})
    url = f"{API_BASE_URL}/repos/{normalized_repo}/{endpoint}?{query}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "universe-ai-agents-hub-read-only",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, headers=headers, method="GET")

    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw_body = response.read(MAX_RESPONSE_BYTES + 1)
        if not isinstance(raw_body, bytes) or len(raw_body) > MAX_RESPONSE_BYTES:
            return []
        payload = json.loads(raw_body.decode("utf-8"))
        if not isinstance(payload, list):
            return []
        output: list[dict[str, Any]] = []
        for item in payload:
            if endpoint == "issues" and isinstance(item, Mapping) and "pull_request" in item:
                continue
            sanitized = _sanitize_item(item, token, pull_request=endpoint == "pulls")
            if sanitized is not None:
                output.append(sanitized)
                if len(output) >= result_limit:
                    break
        return output
    except Exception:
        # Never surface exception text: it may include sensitive request details.
        return []


def list_issues(repo: str, state: str = "open", limit: int = DEFAULT_RESULT_LIMIT) -> list[dict[str, Any]]:
    """List sanitized issues from ``owner/repo``; pull requests are excluded."""
    return _request_items(repo, "issues", state, limit)


def list_pull_requests(
    repo: str, state: str = "open", limit: int = DEFAULT_RESULT_LIMIT
) -> list[dict[str, Any]]:
    """List sanitized pull requests from ``owner/repo``."""
    return _request_items(repo, "pulls", state, limit)
