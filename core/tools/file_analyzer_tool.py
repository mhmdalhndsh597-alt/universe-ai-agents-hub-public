"""Safe, bounded extraction of text/code and PDF files.

No file content or provider exception details are logged or returned in errors.
"""

from __future__ import annotations

import io
import os
import stat
from pathlib import Path
from typing import Any

MAX_BYTES = 2_000_000
MAX_PAGES = 50
MAX_CHARS = 100_000

_TEXT_SUFFIXES = frozenset(
    {
        ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json",
        ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".log",
        ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
        ".java", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".go",
        ".rs", ".rb", ".php", ".sh", ".bash", ".zsh", ".sql", ".html",
        ".htm", ".css", ".scss", ".xml", ".r", ".swift", ".kt", ".kts",
        ".dart", ".vue", ".svelte", ".dockerfile", ".makefile",
    }
)


def _validated_limit(max_bytes: int) -> int:
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    return min(max_bytes, MAX_BYTES)


def _load_pdf_reader() -> type[Any]:
    """Load pypdf only for PDF analysis, keeping text-only use dependency-free."""
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ValueError("PDF analysis is unavailable") from None
    return PdfReader


def _result(filename: str, media_type: str, size: int, text: str, truncated: bool,
            page_count: int | None = None) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "filename": filename,
        "media_type": media_type,
        "size_bytes": size,
    }
    if page_count is not None:
        metadata["page_count"] = page_count
    return {"metadata": metadata, "extracted_text": text, "truncated": truncated}


def analyze_bytes(filename: str, content: bytes, max_bytes: int = MAX_BYTES) -> dict[str, Any]:
    """Extract UTF-8 text from an allowlisted suffix or text from a PDF.

    Input larger than the configured hard limit is rejected. Extracted text is
    limited to ``MAX_CHARS``; PDF extraction also stops after ``MAX_PAGES``.
    """
    if not isinstance(filename, str) or not filename or "\x00" in filename:
        raise ValueError("filename must be a non-empty string")
    if not isinstance(content, bytes):
        raise ValueError("content must be bytes")
    limit = _validated_limit(max_bytes)
    if len(content) > limit:
        raise ValueError("file exceeds the maximum allowed size")

    suffix = Path(filename).suffix.casefold()
    if suffix in _TEXT_SUFFIXES:
        try:
            decoded = content.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            raise ValueError("text file is not valid UTF-8") from None
        if "\x00" in decoded:
            raise ValueError("text file contains binary data")
        truncated = len(decoded) > MAX_CHARS
        return _result(
            filename, "text/plain; charset=utf-8", len(content), decoded[:MAX_CHARS], truncated
        )

    if suffix != ".pdf":
        raise ValueError("unsupported file type")

    try:
        reader = _load_pdf_reader()(io.BytesIO(content), strict=True)
        if getattr(reader, "is_encrypted", False):
            raise ValueError("encrypted PDF files are not supported")
        page_count = len(reader.pages)
        parts: list[str] = []
        remaining = MAX_CHARS
        truncated = page_count > MAX_PAGES
        pages_to_process = min(page_count, MAX_PAGES)
        for page_index, page in enumerate(reader.pages[:MAX_PAGES]):
            page_text = page.extract_text() or ""
            if not isinstance(page_text, str):
                page_text = str(page_text)
            if parts:
                if remaining == 0:
                    truncated = True
                    break
                parts.append("\n")
                remaining -= 1
            if len(page_text) > remaining:
                parts.append(page_text[:remaining])
                truncated = True
                remaining = 0
                break
            parts.append(page_text)
            remaining -= len(page_text)
            if remaining == 0 and page_index + 1 < pages_to_process:
                truncated = True
                break
        return _result(
            filename,
            "application/pdf",
            len(content),
            "".join(parts)[:MAX_CHARS],
            truncated,
            page_count,
        )
    except ValueError:
        raise
    except Exception:
        # Parser errors may embed document text or internal details.
        raise ValueError("PDF could not be safely analyzed") from None


def _relative_parts(path: str | os.PathLike[str], root: Path) -> tuple[str, ...]:
    """Resolve a caller path lexically beneath root, rejecting traversal."""
    candidate = Path(path)
    if any(part == ".." for part in candidate.parts):
        raise ValueError("path traversal is not allowed")
    if candidate.is_absolute():
        try:
            relative = candidate.relative_to(root)
        except ValueError:
            raise ValueError("path is outside the allowed root") from None
    else:
        relative = candidate
    parts = tuple(part for part in relative.parts if part not in {"", "."})
    if not parts or any(part in {"..", os.sep} for part in parts):
        raise ValueError("path must identify a file inside the allowed root")
    return parts


def _read_confined(path: str | os.PathLike[str], allowed_root: str | os.PathLike[str], limit: int) -> bytes:
    """Open each path component relative to a trusted root without following links."""
    try:
        root = Path(allowed_root).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("allowed_root must be a directory")
        parts = _relative_parts(path, root)
        directory_fd = os.open(root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            for part in parts[:-1]:
                next_fd = os.open(
                    part,
                    os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=directory_fd,
                )
                os.close(directory_fd)
                directory_fd = next_fd
            file_fd = os.open(
                parts[-1],
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=directory_fd,
            )
            try:
                if not stat.S_ISREG(os.fstat(file_fd).st_mode):
                    raise ValueError("path must identify a regular file")
                with os.fdopen(file_fd, "rb", closefd=False) as stream:
                    data = stream.read(limit + 1)
            finally:
                os.close(file_fd)
        finally:
            os.close(directory_fd)
    except ValueError:
        raise
    except (OSError, RuntimeError):
        raise ValueError("file could not be safely accessed") from None
    if len(data) > limit:
        raise ValueError("file exceeds the maximum allowed size")
    return data


def analyze_file(path: str | os.PathLike[str], allowed_root: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Read and analyze an allowlisted file, optionally confined to a root."""
    try:
        file_path = Path(path)
    except (TypeError, ValueError):
        raise ValueError("path must identify a supported file") from None
    if not file_path.name or "\x00" in str(path):
        raise ValueError("path must identify a supported file")
    suffix = file_path.suffix.casefold()
    if suffix not in _TEXT_SUFFIXES and suffix != ".pdf":
        raise ValueError("unsupported file type")

    limit = MAX_BYTES
    if allowed_root is None:
        try:
            with file_path.open("rb") as stream:
                content = stream.read(limit + 1)
        except OSError:
            raise ValueError("file could not be safely accessed") from None
        if len(content) > limit:
            raise ValueError("file exceeds the maximum allowed size")
    else:
        content = _read_confined(path, allowed_root, limit)
    return analyze_bytes(file_path.name, content, max_bytes=limit)
