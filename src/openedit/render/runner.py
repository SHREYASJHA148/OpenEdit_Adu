import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from typing import BinaryIO

from openedit.errors import Exit, OpenEditError
from openedit.files import MAX_SOURCE_BYTES


def output_budget(folder: Path) -> int:
    available = shutil.disk_usage(folder).free - 64 * 1024**2
    if available <= 0:
        raise OpenEditError(
            "E_RESOURCE_LIMIT", "Insufficient disk space for rendering.", Exit.VALIDATION
        )
    return min(MAX_SOURCE_BYTES, available)


def check_size(output: Path, budget: int) -> None:
    if output.stat().st_size >= budget:
        raise OpenEditError("E_RESOURCE_LIMIT", "Render reached its disk budget.", Exit.VALIDATION)


def execute(
    args: list[str],
    *,
    timeout: float,
    cancel: threading.Event | None = None,
    progress: Callable[[int], None] | None = None,
    cwd: Path | None = None,
    log_line: Callable[[str], None] | None = None,
) -> None:
    """Drain both pipes concurrently. The owner always reaps its child."""
    with subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd
    ) as proc:
        assert proc.stdout and proc.stderr
        tail = bytearray()
        current = [0]
        diagnostic_errors: list[Exception] = []

        def check_diagnostics() -> None:
            if diagnostic_errors:
                raise OpenEditError(
                    "E_RENDER_FAILED", "Could not process render diagnostics.", Exit.PROCESS
                ) from diagnostic_errors[0]

        def diagnostics(stream: BinaryIO) -> None:
            while chunk := stream.readline(8192):
                if log_line and not diagnostic_errors:
                    try:
                        log_line(chunk.decode("utf-8", "replace"))
                    except Exception as exc:
                        diagnostic_errors.append(exc)
                tail.extend(chunk)
                del tail[:-16384]

        def frames(stream: BinaryIO) -> None:
            while line := stream.readline(1024):
                key, _, value = line.strip().partition(b"=")
                if key == b"frame" and value.strip().isdigit() and len(value) < 16:
                    current[0] = int(value)

        threads = [
            threading.Thread(target=diagnostics, args=(proc.stderr,)),
            threading.Thread(target=frames, args=(proc.stdout,)),
        ]
        for thread in threads:
            thread.start()
        deadline = monotonic() + timeout
        last = -1
        try:
            while True:
                check_diagnostics()
                if cancel and cancel.is_set():
                    raise KeyboardInterrupt
                if monotonic() >= deadline:
                    raise OpenEditError("E_RENDER_FAILED", "Render timed out.", Exit.PROCESS)
                if progress and current[0] != last:
                    last = current[0]
                    progress(last)
                try:
                    proc.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            for thread in threads:
                thread.join()
        check_diagnostics()
        if proc.returncode:
            raise OpenEditError(
                "E_RENDER_FAILED",
                "FFmpeg failed during export.",
                Exit.PROCESS,
                details={
                    "exit_code": proc.returncode,
                    "diagnostic": tail.decode("utf-8", "replace")[-2048:],
                },
            )
        if progress and current[0] != last:
            progress(current[0])
