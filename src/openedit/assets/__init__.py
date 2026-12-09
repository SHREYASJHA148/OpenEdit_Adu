import hashlib
import re
from pathlib import Path
from typing import Literal

from openedit.errors import Exit, OpenEditError
from openedit.files import atomic_write, local_file, protected, read_bytes
from openedit.recipe import canonical, decode

MAX_ASSET_BYTES = 16 * 1024 * 1024
Kind = Literal["font", "transcript"]


def _unknown() -> OpenEditError:
    return OpenEditError(
        "E_ASSET_UNKNOWN", "Asset is missing, corrupt or invalid.", Exit.VALIDATION
    )


def read_asset(root: Path, asset_id: str) -> bytes:
    if not re.fullmatch(r"(?:font|transcript)-[a-f0-9]{64}", asset_id):
        raise _unknown()
    path = protected(root, "assets", asset_id)
    try:
        data = read_bytes(path, MAX_ASSET_BYTES)
    except FileNotFoundError as exc:
        raise _unknown() from exc
    if hashlib.sha256(data).hexdigest() != asset_id.split("-")[1]:
        raise _unknown()
    return data


def register(root: Path, path: Path, kind: Kind, provenance: str) -> str:
    source = local_file(path)
    data = read_bytes(source, MAX_ASSET_BYTES)
    if kind == "font":
        if data[:4] not in {b"\x00\x01\x00\x00", b"OTTO", b"ttcf"}:
            raise _unknown()
    elif kind == "transcript":
        value = decode(data)
        if not isinstance(value, dict):
            raise _unknown()
        data = canonical(value)
        if len(data) > MAX_ASSET_BYTES:
            raise _unknown()
    else:
        raise _unknown()
    if len(provenance) > 2048:
        raise _unknown()
    checksum = hashlib.sha256(data).hexdigest()
    asset_id = f"{kind}-{checksum}"
    destination = protected(root, "assets", asset_id)
    metadata = protected(root, "assets", asset_id + ".json")
    if destination.exists():
        read_asset(root, asset_id)
    else:
        atomic_write(destination, data)
    if not metadata.exists():
        atomic_write(
            metadata,
            canonical(
                {
                    "id": asset_id,
                    "kind": kind,
                    "original_name": source.name,
                    "sha256": checksum,
                    "bytes": len(data),
                    "provenance": provenance,
                }
            ),
        )
    return asset_id
