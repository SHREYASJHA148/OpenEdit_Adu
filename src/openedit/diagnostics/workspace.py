import io
import re
from typing import Any
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from openedit.diagnostics.doctor import doctor
from openedit.errors import OpenEditError
from openedit.files import atomic_write, protected, source_hash, sync_directory
from openedit.recipe import canonical
from openedit.session import Head, Session

PROBE = re.compile(r"probe-([0-9a-f]{64})\.json")


def cache(session: Session, *, collect: bool = False) -> tuple[dict[str, Any], Head]:
    with session.lock(write=collect):
        history = session._load()
        head, _ = session._synchronize(history, repair=collect)
        # The session source binding is immutable across every committed revision.
        active = head.recipe.source.probe_hash
        root = protected(session.root, "cache")
        entries = []
        removed_bytes = 0
        for entry in sorted(root.iterdir()):
            match = PROBE.fullmatch(entry.name)
            if not match:
                continue
            try:
                checked = protected(root, entry.name)
            except OpenEditError:
                continue
            if not checked.is_file():
                continue
            stat = checked.stat()
            referenced = match[1] == active
            if collect and not referenced:
                checked.unlink()
                removed_bytes += stat.st_size
            else:
                entries.append(
                    {
                        "kind": "probe",
                        "key": match[1],
                        "bytes": stat.st_size,
                        "last_modified": stat.st_mtime,
                        "referenced": referenced,
                    }
                )
        if collect:
            sync_directory(root)
    return {
        "entries": entries,
        "bytes": sum(entry["bytes"] for entry in entries),
        "removed_bytes": removed_bytes,
    }, head


def debug_bundle(session: Session) -> tuple[dict[str, Any], Head]:
    report, head = cache(session)
    try:
        environment = doctor()
    except OpenEditError as exc:
        environment = {"error_code": exc.code}
    contents = {
        "schema": "openedit.debug/1",
        "environment": environment,
        "state": head.status(),
        "recipe_drift": head.drift,
        "cache": report,
        "steps": [
            {"operation": s.op, "version": s.op_version, "enabled": s.enabled}
            for s in head.recipe.steps
        ],
    }
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("diagnostics.json", canonical(contents))
    destination = protected(session.root, "diagnostics")
    destination.mkdir(exist_ok=True)
    name = f"debug-{uuid4().hex}.zip"
    path = protected(destination, name)
    atomic_write(path, buffer.getvalue())
    return {
        "artifacts": [
            {"kind": "debug_bundle", "path": f"diagnostics/{name}", "sha256": source_hash(path)}
        ]
    }, head
