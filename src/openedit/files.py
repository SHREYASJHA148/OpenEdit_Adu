import hashlib
import os
import stat
import tempfile
from pathlib import Path

from openedit.errors import Exit, OpenEditError

MAX_SOURCE_BYTES = 64 * 1024**3


def forbidden() -> OpenEditError:
    return OpenEditError(
        "E_PATH_FORBIDDEN", "Expected a safe local file or directory.", Exit.VALIDATION
    )


def forbidden_network(path: Path) -> None:
    if str(path).replace("\\", "/").startswith("//"):
        raise forbidden()


def protected(root: Path, *parts: str) -> Path:
    path = root
    for part in parts:
        if Path(part).name != part or part in {"", ".", ".."} or ":" in part:
            raise forbidden()
        path = path / part
        try:
            entry = path.lstat()
        except FileNotFoundError:
            continue
        if (
            stat.S_ISLNK(entry.st_mode)
            or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise forbidden()
        if not stat.S_ISDIR(entry.st_mode) and (
            not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1
        ):
            raise forbidden()
    return path


def read_bytes(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise OpenEditError("E_RESOURCE_LIMIT", "File exceeds its size limit.", Exit.VALIDATION)
    return data


def sync_directory(path: Path) -> None:
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic_write(path: Path, data: bytes) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + "-")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def local_file(path: Path) -> Path:
    forbidden_network(path)
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise forbidden() from exc
    forbidden_network(resolved)
    if not resolved.is_file():
        raise forbidden()
    return resolved


def source_hash(path: Path, copy_to: Path | None = None) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise forbidden()
        if not 0 < before.st_size <= MAX_SOURCE_BYTES:
            raise OpenEditError(
                "E_RESOURCE_LIMIT", "Source size is outside supported limits.", Exit.VALIDATION
            )
        total = 0
        target = copy_to.open("xb") if copy_to else None
        try:
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > before.st_size:
                    break
                hasher.update(chunk)
                if target:
                    target.write(chunk)
            after = os.fstat(source.fileno())
            if target:
                target.flush()
                os.fsync(target.fileno())
        finally:
            if target:
                target.close()
    identity = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
    if total != before.st_size or identity != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ):
        raise OpenEditError("E_SOURCE_CHANGED", "Source changed while being read.", Exit.SOURCE)
    return hasher.hexdigest()
