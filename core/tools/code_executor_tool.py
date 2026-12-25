"""Run untrusted Python only inside a preinstalled rootless Docker image."""

from __future__ import annotations

import json
import os
import selectors
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

DOCKER_IMAGE = "python:3.12-alpine"
MAX_CODE_BYTES = 16 * 1024
MAX_OUTPUT_BYTES = 8 * 1024
MAX_TIMEOUT_SECONDS = 8
DEFAULT_TIMEOUT_SECONDS = 5
PREFLIGHT_TIMEOUT_SECONDS = 3


def _result(
    *,
    available: bool,
    stdout: str = "",
    stderr: str = "",
    returncode: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    return {
        "available": available,
        "stdout": stdout,
        "stderr": stderr,
        "returncode": returncode,
        "reason": reason,
    }


def _preflight(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=PREFLIGHT_TIMEOUT_SECONDS,
        check=False,
    )


def _docker_is_rootless() -> bool:
    try:
        info = _preflight(["docker", "info", "--format", "{{json .SecurityOptions}}"])
    except FileNotFoundError:
        raise RuntimeError("docker_unavailable") from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise RuntimeError("docker_preflight_failed") from None

    if info.returncode != 0:
        raise RuntimeError("docker_preflight_failed")
    try:
        options = json.loads(info.stdout)
    except (TypeError, json.JSONDecodeError):
        raise RuntimeError("docker_preflight_failed") from None
    if not isinstance(options, list) or not all(isinstance(option, str) for option in options):
        raise RuntimeError("docker_preflight_failed")
    return any("rootless" in option.lower() for option in options)


def _image_is_present() -> bool:
    try:
        inspected = _preflight(["docker", "image", "inspect", DOCKER_IMAGE])
    except FileNotFoundError:
        raise RuntimeError("docker_unavailable") from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise RuntimeError("docker_preflight_failed") from None
    return inspected.returncode == 0


def _kill_container(container_name: str) -> None:
    """Best-effort cleanup if the Docker client is stopped before `--rm` can act."""
    try:
        subprocess.run(
            ["docker", "rm", "--force", container_name],
            capture_output=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _execute_bounded(
    command: list[str], timeout_seconds: int, container_name: str
) -> tuple[bytes, bytes, int | None, str | None]:
    """Drain Docker output without buffering more than the configured combined cap."""
    stdout = bytearray()
    stderr = bytearray()
    total = 0
    deadline = time.monotonic() + timeout_seconds
    timed_out = False
    output_exceeded = False

    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
    except OSError:
        return b"", b"", None, "docker_execution_failed"

    assert process.stdout is not None
    assert process.stderr is not None
    streams = {process.stdout: stdout, process.stderr: stderr}
    selector = selectors.DefaultSelector()
    for stream in streams:
        os.set_blocking(stream.fileno(), False)
        selector.register(stream, selectors.EVENT_READ)

    try:
        while selector.get_map() or process.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            events = selector.select(min(remaining, 0.1))
            for key, _ in events:
                try:
                    chunk = os.read(key.fileobj.fileno(), 4096)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                allowance = MAX_OUTPUT_BYTES - total
                if allowance > 0:
                    kept = chunk[:allowance]
                    streams[key.fileobj].extend(kept)
                    total += len(kept)
                if len(chunk) > allowance or total >= MAX_OUTPUT_BYTES:
                    # At the exact cap, poll once more below only if the streams remain open;
                    # if there is additional data it will be cut off on the next read.
                    if len(chunk) > allowance:
                        output_exceeded = True
                        break
            if output_exceeded:
                break
            if process.poll() is not None and not selector.get_map():
                break
    finally:
        selector.close()

    if timed_out or output_exceeded:
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        _kill_container(container_name)
        # Pipes may still be registered/open when the loop was interrupted.
        for stream in streams:
            if not stream.closed:
                stream.close()
        return (
            bytes(stdout),
            bytes(stderr),
            process.returncode,
            "execution_timeout" if timed_out else "output_limit_exceeded",
        )

    returncode = process.wait()
    for stream in streams:
        if not stream.closed:
            stream.close()
    reason = None
    combined_err = bytes(stderr).lower()
    docker_error = any(
        marker in combined_err
        for marker in (
            b"docker:",
            b"error response from daemon",
            b"failed to create shim",
            b"oci runtime",
            b"unknown flag",
        )
    )
    if returncode != 0 and docker_error and any(
        marker in combined_err
        for marker in (
            b"memory limit",
            b"cpu quota",
            b"cpus",
            b"pids limit",
            b"resource limits are unsupported",
            b"cgroup",
            b"not supported",
            b"failed to apply",
            b"failed to set",
        )
    ):
        reason = "resource_limits_unavailable"
    elif returncode != 0 and docker_error:
        reason = "docker_execution_failed"
    return bytes(stdout), bytes(stderr), returncode, reason


def execute_python(code: str, timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Execute Python in rootless Docker, returning a bounded, sanitized result."""
    if not isinstance(code, str):
        return _result(available=False, reason="invalid_code")
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int):
        return _result(available=False, reason="invalid_timeout")
    if timeout_seconds < 1 or timeout_seconds > MAX_TIMEOUT_SECONDS:
        return _result(available=False, reason="invalid_timeout")
    try:
        code_bytes = code.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return _result(available=False, reason="invalid_code")
    if len(code_bytes) > MAX_CODE_BYTES:
        return _result(available=False, reason="code_too_large")

    try:
        if not _docker_is_rootless():
            return _result(available=False, reason="docker_not_rootless")
        if not _image_is_present():
            return _result(available=False, reason="python_image_missing")
    except RuntimeError as error:
        return _result(available=False, reason=str(error))

    container_name = f"python-exec-{uuid.uuid4().hex}"
    try:
        with tempfile.TemporaryDirectory(prefix="python-exec-") as temporary:
            workdir = Path(temporary)
            os.chmod(workdir, 0o755)
            source = workdir / "main.py"
            source.write_bytes(code_bytes)
            os.chmod(source, 0o644)
            command = [
                "docker",
                "run",
                "--rm",
                "--name",
                container_name,
                "--pull=never",
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--pids-limit=32",
                "--memory=128m",
                "--cpus=0.5",
                "--user=65534:65534",
                "--mount",
                f"type=bind,source={workdir},target=/workspace,readonly",
                DOCKER_IMAGE,
                "python",
                "-I",
                "-B",
                "/workspace/main.py",
            ]
            stdout_bytes, stderr_bytes, returncode, execution_reason = _execute_bounded(
                command, timeout_seconds, container_name
            )
    except OSError:
        return _result(available=False, reason="temporary_workspace_failed")

    stdout = stdout_bytes.decode("utf-8", errors="replace")
    stderr = stderr_bytes.decode("utf-8", errors="replace")
    if execution_reason in {"resource_limits_unavailable", "docker_execution_failed"}:
        return _result(
            available=False,
            stdout=stdout,
            stderr=stderr,
            returncode=returncode,
            reason=execution_reason,
        )
    if returncode is None and execution_reason == "docker_execution_failed":
        return _result(available=False, reason=execution_reason)
    return _result(
        available=True,
        stdout=stdout,
        stderr=stderr,
        returncode=returncode,
        reason=execution_reason,
    )
