"""Fail CI if tracked secret files or common credential-shaped tokens appear."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

FORBIDDEN_NAME = re.compile(r"(^|/)(\.env(?!\.example)$|secrets?(/|$))|\.(sqlite3?|db)$|\.(pem|p12|pfx|key)$", re.I)
TOKEN_PATTERNS = [
    re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(rb"\bsk-(?:proj-)?[A-Za-z0-9_-]{24,}\b"),
    re.compile(rb"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]


def main() -> int:
    try:
        paths = subprocess.check_output(["git", "ls-files", "-z"], stderr=subprocess.DEVNULL).split(b"\0")
    except (OSError, subprocess.CalledProcessError):
        print("Unable to enumerate tracked files.", file=sys.stderr)
        return 2
    failures: list[str] = []
    for raw_path in paths:
        if not raw_path:
            continue
        relative = raw_path.decode("utf-8", errors="replace")
        if FORBIDDEN_NAME.search(relative):
            failures.append(relative)
            continue
        path = Path(relative)
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 5_000_000:
                continue
            content = path.read_bytes()
        except OSError:
            failures.append(relative)
            continue
        if any(pattern.search(content) for pattern in TOKEN_PATTERNS):
            failures.append(relative)
    if failures:
        print("Potential secret-bearing tracked paths detected (contents withheld):")
        for item in sorted(set(failures)):
            print(f"- {item}")
        return 1
    print("Tracked-file secret safety checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
