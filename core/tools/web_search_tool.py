"""Bounded DuckDuckGo web search adapter with sanitized output."""
from __future__ import annotations

MAX_QUERY_LENGTH = 1_000
MAX_RESULTS = 10
DEFAULT_RESULTS = 5


def search_web(query: str, max_results: int = DEFAULT_RESULTS) -> list[dict[str, str]]:
    """Search public web results without accepting arbitrary network destinations."""
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_LENGTH:
        raise ValueError("query must be non-empty and at most 1000 characters")
    if type(max_results) is not int or not 1 <= max_results <= MAX_RESULTS:
        raise ValueError("max_results must be an integer from 1 to 10")

    try:
        from duckduckgo_search import DDGS

        raw_results = DDGS().text(query.strip(), max_results=max_results)
        if raw_results is None:
            return []
        results: list[dict[str, str]] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            title = item.get("title")
            url = item.get("href") or item.get("url")
            snippet = item.get("body") or item.get("snippet")
            results.append(
                {
                    "title": str(title or "")[:500],
                    "url": str(url or "")[:2_000],
                    "snippet": str(snippet or "")[:2_000],
                }
            )
            if len(results) >= max_results:
                break
        return results
    except ValueError:
        raise
    except Exception:
        # Do not surface provider/network internals through agent responses.
        raise ValueError("web search is temporarily unavailable") from None
