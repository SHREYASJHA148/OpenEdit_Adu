import hashlib
import json
import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import uuid4

import portalocker
from pydantic import Field, ValidationError

from openedit.assets import Kind, read_asset, register
from openedit.errors import Exit, OpenEditError
from openedit.files import (
    atomic_write,
    forbidden_network,
    local_file,
    protected,
    read_bytes,
    source_hash,
    sync_directory,
)
from openedit.recipe import (
    MAX_RECIPE_BYTES,
    Captions,
    Digest,
    Id,
    Model,
    Recipe,
    canonical,
    decode,
    digest,
    parse_recipe,
    recipe_json,
)

MAX_JOURNAL_BYTES = 8 * 1024 * 1024


class ExportRecord(Model):
    id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    revision: int
    manifest_hash: Digest


class StagedEdit(Model):
    id: Id
    base_revision: int
    base_hash: Digest
    recipe: Recipe


class Event(Model):
    seq: int
    event: Literal["commit", "undo", "redo", "checkpoint", "revert", "export"]
    head: int
    parent: int | None
    sha256: Digest
    name: Id | None = None
    export: ExportRecord | None = None


@dataclass
class Head:
    recipe: Recipe
    sequence: int
    head: int
    hash: str
    checkpoints: dict[str, int] = field(default_factory=dict)
    drift: bool = False

    def status(self) -> dict[str, Any]:
        return {
            "head_revision": self.head,
            "staged_attempt": None,
            "recipe_hash": "sha256:" + self.hash,
        }


@dataclass
class History:
    events: list[Event] = field(default_factory=list)
    revisions: dict[int, str] = field(default_factory=dict)
    checkpoints: dict[str, int] = field(default_factory=dict)
    undo: list[int] = field(default_factory=list)
    redo: list[int] = field(default_factory=list)
    used_ids: set[str] = field(default_factory=set)
    active_ids: dict[str, str] = field(default_factory=dict)
    truncated_at: int | None = None
    head: int | None = None
    recipe: Recipe | None = None

    def current(self) -> Head:
        if self.head is None or self.recipe is None:
            raise corrupt("Session has no committed revision.")
        return Head(
            self.recipe,
            len(self.events),
            self.head,
            self.revisions[self.head],
            self.checkpoints.copy(),
        )


def corrupt(message: str) -> OpenEditError:
    return OpenEditError("E_STATE_CORRUPT", message, Exit.STATE)


def invalid(message: str) -> OpenEditError:
    return OpenEditError("E_STATE_INVALID", message, Exit.STATE)


def _drift() -> OpenEditError:
    return OpenEditError(
        "E_RECIPE_DRIFT",
        "The materialized recipe was edited externally.",
        Exit.STATE,
        hint="Use openedit recipe adopt to validate and commit it.",
    )


def _ids(recipe: Recipe) -> dict[str, str]:
    return {
        **{step.id: step.op for step in recipe.steps},
        **{mark.id: "mark" for mark in recipe.marks},
    }


def _check_ids(history: History, proposed: dict[str, str]) -> None:
    reused = (proposed.keys() - history.active_ids.keys()) & history.used_ids
    changed = any(history.active_ids.get(key, kind) != kind for key, kind in proposed.items())
    if reused or changed:
        raise invalid("A step or mark identifier cannot be reassigned or reused.")


def _append(path: Path, event: Event) -> None:
    data = canonical(event.model_dump(mode="json")) + b"\n"
    with path.open("ab") as stream:
        if stream.tell() + len(data) > MAX_JOURNAL_BYTES:
            raise OpenEditError("E_RESOURCE_LIMIT", "Journal size limit reached.", Exit.VALIDATION)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _is_incomplete(line: bytes) -> bool:
    if not line.startswith(b"{") or line.rstrip().endswith(b"}"):
        return False
    try:
        json.loads(line)
    except json.JSONDecodeError as exc:
        return (
            exc.pos == len(exc.doc)
            or exc.msg.startswith("Unterminated string")
            or exc.doc[exc.pos :] in {"t", "tr", "tru", "f", "fa", "fal", "fals", "n", "nu", "nul"}
        )
    except (ValueError, RecursionError):
        return False
    return False


class Session:
    def __init__(self, root: Path) -> None:
        forbidden_network(root)
        absolute = root.absolute()
        self.root = absolute.parent.resolve() / absolute.name
        forbidden_network(self.root)
        protected(self.root.parent, self.root.name)
        if not self.root.is_dir():
            raise invalid("Session directory is missing.")

    @classmethod
    def initialize(
        cls,
        root: Path,
        source: Path,
        *,
        copy: bool = False,
        recipe_fields: dict[str, Any] | None = None,
        probe_hash: str | None = None,
        ingest: bool = False,
    ) -> "Session":
        source = local_file(source)
        forbidden_network(root)
        root = root.absolute()
        parent = root.parent.resolve()
        forbidden_network(parent)
        if not root.name or not parent.is_dir():
            raise invalid("The session parent directory must already exist.")
        destination = protected(parent, root.name)
        if destination.exists():
            raise invalid("Session destination already exists.")
        suffix = source.suffix.lower()
        name = "source" + (suffix if re.fullmatch(r"\.[a-z0-9]{1,12}", suffix) else ".bin")
        with tempfile.TemporaryDirectory(dir=parent, prefix=".openedit-init-") as work:
            staged = Path(work) / "session"
            staged.mkdir()
            for directory in (
                "history/revisions",
                "assets",
                "cache",
                "previews",
                "renders",
                "exports",
            ):
                (staged / directory).mkdir(parents=True)
            (staged / ".lock").touch()
            (staged / "history/journal.jsonl").touch()
            checksum = source_hash(source, staged / name if copy else None)
            if ingest:
                from openedit.media import probe

                media = staged / name if copy else source
                info = probe(media, checksum)
                if source_hash(media) != checksum:
                    raise OpenEditError(
                        "E_SOURCE_CHANGED", "Source changed during probe.", Exit.SOURCE
                    )
                probe_hash = digest(info)
                atomic_write(staged / "cache" / f"probe-{probe_hash}.json", canonical(info))
            try:
                source_ref = os.path.relpath(source, destination)
            except ValueError:
                source_ref = str(source)  # Windows paths on different drives
            recipe = parse_recipe(
                {
                    "schema": "openedit.recipe/1",
                    "canvas": {
                        "width": 1080,
                        "height": 1920,
                        "fps": {"num": 30, "den": 1},
                        "fit": "cover",
                    },
                    "export_profile": "short_vertical",
                    "marks": [],
                    "steps": [],
                    **(recipe_fields or {}),
                    "source": {
                        "path": name if copy else source_ref,
                        "sha256": checksum,
                        "probe_hash": probe_hash,
                    },
                }
            )
            session = cls(staged)
            with session.lock(write=True):
                session._commit(History(), recipe)
            try:
                staged.rename(destination)
            except OSError as exc:
                if destination.exists():
                    raise invalid("Session destination already exists.") from exc
                raise
            sync_directory(parent)
        return cls(destination)

    @contextmanager
    def lock(self, *, write: bool) -> Iterator[None]:
        path = protected(self.root, ".lock")
        mode = portalocker.LOCK_EX if write else portalocker.LOCK_SH
        try:
            with path.open("r+b") as stream:
                portalocker.lock(stream, mode | portalocker.LOCK_NB)
                try:
                    yield
                finally:
                    portalocker.unlock(stream)
        except portalocker.exceptions.AlreadyLocked as exc:
            raise OpenEditError(
                "E_LOCK_HELD",
                "Session is in use by another process.",
                Exit.STATE,
                hint="Retry after the other session command completes.",
            ) from exc
        except FileNotFoundError as exc:
            if not path.exists():
                raise corrupt("Session lock file is missing.") from exc
            raise

    def _revision(self, revision: int) -> Path:
        return protected(self.root, "history", "revisions", f"{revision:06d}.json")

    def _journal(self) -> Path:
        return protected(self.root, "history", "journal.jsonl")

    def _load_revision(self, number: int, expected: str) -> Recipe:
        try:
            recipe = parse_recipe(decode(read_bytes(self._revision(number), MAX_RECIPE_BYTES)))
        except FileNotFoundError as exc:
            raise corrupt("A committed revision file is missing.") from exc
        except OpenEditError as exc:
            if exc.code == "E_PATH_FORBIDDEN":
                raise
            raise corrupt("A committed revision could not be validated.") from exc
        if digest(recipe_json(recipe)) != expected:
            raise corrupt("A committed revision hash does not match the journal.")
        return recipe

    def _replay(self, history: History, event: Event) -> None:
        if event.seq != len(history.events) + 1 or event.parent != history.head:
            raise corrupt("Journal sequence or parent is invalid.")
        if (event.event == "export") != (event.export is not None):
            raise corrupt("Invalid export journal record.")
        if event.export and (
            event.head != history.head or event.export.revision not in history.revisions
        ):
            raise corrupt("Export references an unknown revision.")
        if event.event == "commit":
            if event.head != event.seq or event.name is not None:
                raise corrupt("Journal commit identity is invalid.")
            recipe = self._load_revision(event.head, event.sha256)
            if history.recipe and recipe.source != history.recipe.source:
                raise corrupt("Journal contains a source identity change.")
            proposed = _ids(recipe)
            try:
                _check_ids(history, proposed)
            except OpenEditError as exc:
                raise corrupt("Journal contains a reassigned recipe identifier.") from exc
            history.used_ids.update(proposed)
            history.revisions[event.head] = event.sha256
            if history.head is not None:
                history.undo.append(history.head)
            history.redo.clear()
        else:
            if history.head is None or history.revisions.get(event.head) != event.sha256:
                raise corrupt("Journal references an unknown revision.")
            if event.event in {"undo", "redo"}:
                source, destination = (
                    (history.undo, history.redo)
                    if event.event == "undo"
                    else (history.redo, history.undo)
                )
                if not source or event.head != source.pop() or event.name is not None:
                    raise corrupt("Journal history movement is invalid.")
                destination.append(history.head)
            elif event.event == "checkpoint":
                if not event.name or event.head != history.head:
                    raise corrupt("Journal checkpoint is invalid.")
                history.checkpoints[event.name] = event.head
            elif event.event == "revert":
                if not event.name or history.checkpoints.get(event.name) != event.head:
                    raise corrupt("Journal revert references the wrong checkpoint.")
                if event.head != history.head:
                    history.undo.append(history.head)
                    history.redo.clear()
            if event.head == history.head and history.recipe is not None:
                recipe = history.recipe
            else:
                recipe = self._load_revision(event.head, event.sha256)
        history.events.append(event)
        history.head = event.head
        history.recipe = recipe
        history.active_ids = _ids(recipe)

    def _load(self) -> History:
        history = History()
        try:
            raw = read_bytes(self._journal(), MAX_JOURNAL_BYTES)
        except FileNotFoundError as exc:
            raise corrupt("Session journal is missing.") from exc
        lines = raw.split(b"\n")
        last = lines.pop()
        if last:
            if not _is_incomplete(last):
                raise corrupt("Final journal record is malformed or lacks a commit marker.")
            history.truncated_at = len(raw) - len(last)
        for line in lines:
            try:
                event = Event.model_validate(decode(line))
            except (OpenEditError, ValidationError) as exc:
                raise corrupt("Invalid journal record.") from exc
            self._replay(history, event)
        history.current()
        return history

    def _materialization(self, head: Head) -> dict[str, Any]:
        return {
            "journal_seq": head.sequence,
            **head.status(),
            "source": head.recipe.source.model_dump(mode="json"),
            "canvas": head.recipe.canvas.model_dump(mode="json"),
        }

    def _materialize(self, head: Head, *, edit: bool = True) -> None:
        if edit:
            data = json.dumps(
                recipe_json(head.recipe), indent=2, ensure_ascii=True, allow_nan=False
            )
            pretty = (data + "\n").encode("utf-8")
            materialized = (
                pretty if len(pretty) <= MAX_RECIPE_BYTES else canonical(recipe_json(head.recipe))
            )
            atomic_write(protected(self.root, "edit.json"), materialized)
        atomic_write(protected(self.root, "session.json"), canonical(self._materialization(head)))

    def _edit_candidate(self) -> Recipe:
        return parse_recipe(decode(read_bytes(protected(self.root, "edit.json"), MAX_RECIPE_BYTES)))

    def _verify_pending_export(self, folder: str, record: ExportRecord) -> None:
        def artifact(name: str) -> Path:
            return protected(self.root, "exports", folder, name)

        try:
            data = read_bytes(artifact("manifest.json"), 48 * 1024**2)
            if hashlib.sha256(data).hexdigest() != record.manifest_hash:
                raise corrupt("Pending export manifest hash mismatch.")
            manifest = decode(data)
            if not isinstance(manifest, dict):
                raise corrupt("Pending export manifest is invalid.")
            expected = {
                "final.mp4": manifest.get("output_sha256"),
                "edit.json": manifest.get("recipe_hash"),
            }
            # Older manifests authenticated the video and recipe only.
            if "lock_sha256" in manifest:
                expected["edit.lock.json"] = manifest["lock_sha256"]
            if any(source_hash(artifact(name)) != checksum for name, checksum in expected.items()):
                raise corrupt("Pending export artifact hash mismatch.")
        except FileNotFoundError as exc:
            raise corrupt("Pending export artifact is missing.") from exc

    def _synchronize(self, history: History, *, repair: bool) -> tuple[Head, bool]:
        head = history.current()
        required = history.truncated_at is not None
        record = history.events[-1].export
        if record:
            ready = protected(self.root, "exports", ".ready-" + record.id)
            if ready.exists():
                required = True
                if repair:
                    self._verify_pending_export(ready.name, record)
                    final = protected(self.root, "exports", record.id)
                    ready.rename(final)
                    sync_directory(final.parent)
        marker_file = protected(self.root, "session.json")
        edit_file = protected(self.root, "edit.json")
        marker: Any = None
        try:
            marker = decode(read_bytes(marker_file, MAX_RECIPE_BYTES))
        except (FileNotFoundError, OpenEditError):
            # The marker is disposable. The journal establishes all valid heads.
            pass
        if marker != self._materialization(head):
            required = True

        remake_edit = not edit_file.exists()
        if not remake_edit:
            try:
                edit_hash: str | None = digest(recipe_json(self._edit_candidate()))
            except OpenEditError:
                edit_hash = None
            if edit_hash != head.hash:
                if isinstance(marker, dict):
                    sequence = marker.get("journal_seq")
                    if type(sequence) is int and 0 < sequence < head.sequence:
                        previous = history.events[sequence - 1]
                        remake_edit = (
                            marker.get("head_revision") == previous.head
                            and edit_hash == previous.sha256
                        )
                head.drift = not remake_edit
        required |= remake_edit
        if repair and required:
            if history.truncated_at is not None:
                with self._journal().open("r+b") as journal:
                    journal.truncate(history.truncated_at)
                    journal.flush()
                    os.fsync(journal.fileno())
            self._materialize(head, edit=remake_edit)
        return head, required

    def read(self) -> Head:
        with self.lock(write=False):
            head, stale = self._synchronize(self._load(), repair=False)
        return self.recover() if stale else head

    def recover(self) -> Head:
        with self.lock(write=True):
            return self._synchronize(self._load(), repair=True)[0]

    def _assets(self, recipe: Recipe) -> None:

        for step in recipe.steps:
            if isinstance(step, Captions):
                read_asset(self.root, step.params.transcript)
                if step.params.font:
                    read_asset(self.root, step.params.font)

    def publish_export(self, staged: Path, record: ExportRecord) -> None:
        with self.lock(write=True):
            history = self._load()
            head, _ = self._synchronize(history, repair=True)
            if record.revision not in history.revisions:
                raise invalid("The exported revision is missing.")
            ready = protected(self.root, "exports", ".ready-" + record.id)
            staged.rename(ready)
            sync_directory(ready.parent)
            event = Event(
                seq=head.sequence + 1,
                event="export",
                head=head.head,
                parent=head.head,
                sha256=head.hash,
                export=record,
            )
            _append(self._journal(), event)
            self._replay(history, event)
            ready.rename(protected(self.root, "exports", record.id))
            sync_directory(ready.parent)
            self._materialize(history.current(), edit=False)

    def register_asset(
        self, path: Path, kind: Kind, provenance: str, *, expected_head: int | None = None
    ) -> str:
        with self.lock(write=True):
            head, _ = self._synchronize(self._load(), repair=True)
            if expected_head is not None and (head.head != expected_head or head.drift):
                raise invalid("The revision changed while importing the asset.")
            return register(self.root, path, kind, provenance)

    def validate(self) -> Head:
        head = self.read()
        if head.drift:
            raise _drift()
        self._assets(head.recipe)
        return head

    def _read_stage(self, path: Path) -> StagedEdit:
        try:
            staged = StagedEdit.model_validate(decode(read_bytes(path, MAX_RECIPE_BYTES + 1024)))
            if not staged.recipe.steps or staged.recipe.steps[-1].id != staged.id:
                raise corrupt("The staged edit has an invalid operation identity.")
            return staged
        except FileNotFoundError as exc:
            raise invalid("There is no staged edit.") from exc
        except ValidationError as exc:
            raise corrupt("The staged edit failed validation.") from exc

    def _check_stage_base(self, staged: StagedEdit, head: Head) -> None:
        if (staged.base_revision, staged.base_hash) != (head.head, head.hash):
            raise invalid("The staged edit uses an older revision. Discard it and restage.")
        candidate = recipe_json(staged.recipe)
        candidate["steps"].pop()
        if digest(candidate) != head.hash:
            raise corrupt("The staged edit changed the base recipe.")

    def stage(self, operation: str | None, params: dict[str, Any]) -> tuple[StagedEdit, Head]:
        with self.lock(write=True):
            history = self._load()
            head, _ = self._synchronize(history, repair=True)
            if head.drift:
                raise _drift()
            path = protected(self.root, "staged.json")
            if operation is None:
                prior = self._read_stage(path)
                self._check_stage_base(prior, head)
                operation = prior.recipe.steps[-1].op
            elif path.exists():
                raise invalid("Discard the staged edit before staging another.")
            candidate = recipe_json(head.recipe)
            attempt_id = f"step-{uuid4().hex}"
            candidate["steps"].append(
                {
                    "id": attempt_id,
                    "op": operation,
                    "op_version": 1,
                    "enabled": True,
                    "params": params,
                }
            )
            recipe = parse_recipe(candidate)
            self._validate_candidate(history, recipe)
            staged = StagedEdit(
                id=attempt_id, base_revision=head.head, base_hash=head.hash, recipe=recipe
            )
            atomic_write(path, canonical(staged.model_dump(mode="json", by_alias=True)))
            return staged, head

    def preview_candidate(self) -> tuple[StagedEdit, Head]:
        with self.lock(write=True):
            history = self._load()
            head, _ = self._synchronize(history, repair=True)
            if head.drift:
                raise _drift()
            staged = self._read_stage(protected(self.root, "staged.json"))
            self._check_stage_base(staged, head)
            self._validate_candidate(history, staged.recipe)
            return staged, head

    def keep(self) -> Head:
        with self.lock(write=True):
            history = self._load()
            head, _ = self._synchronize(history, repair=True)
            if head.drift:
                raise _drift()
            path = protected(self.root, "staged.json")
            staged = self._read_stage(path)
            if (staged.base_revision, staged.base_hash) == (head.head, head.hash):
                self._check_stage_base(staged, head)
                head = self._commit(history, staged.recipe)
            elif digest(recipe_json(staged.recipe)) != head.hash:
                raise invalid("The staged edit uses an older revision. Discard it and restage.")
            path.unlink()
            sync_directory(self.root)
            return head

    def discard(self) -> Head:
        with self.lock(write=True):
            head, _ = self._synchronize(self._load(), repair=True)
            protected(self.root, "staged.json").unlink(missing_ok=True)
            sync_directory(self.root)
            return head

    def _validate_candidate(self, history: History, recipe: Recipe) -> bytes:
        if history.recipe is not None and recipe.source != history.recipe.source:
            raise OpenEditError(
                "E_PATH_FORBIDDEN", "Recipe adoption cannot change the source.", Exit.VALIDATION
            )
        if recipe.source.probe_hash:
            from fractions import Fraction

            from openedit.media import metadata
            from openedit.render.captions import compile_captions
            from openedit.render.effects import effects
            from openedit.timeline import compile_timeline

            duration = Fraction(metadata(self.root, recipe.source)["duration"])
            timeline = compile_timeline(recipe, duration)
            effects(recipe, timeline)
            compile_captions(self.root, recipe, timeline, duration)
        _check_ids(history, _ids(recipe))
        self._assets(recipe)
        data = canonical(recipe_json(recipe))
        if len(data) + 1 > MAX_RECIPE_BYTES:
            raise OpenEditError("E_RESOURCE_LIMIT", "Recipe size limit reached.", Exit.VALIDATION)
        return data

    def _commit(self, history: History, recipe: Recipe) -> Head:
        data = self._validate_candidate(history, recipe)
        seq = len(history.events) + 1
        event = Event(
            seq=seq,
            event="commit",
            head=seq,
            parent=history.head,
            sha256=digest(recipe_json(recipe)),
        )
        atomic_write(self._revision(seq), data + b"\n")
        _append(self._journal(), event)
        self._replay(history, event)
        head = history.current()
        self._materialize(head)
        return head

    def commit(self, value: Any, *, expected_head: int) -> Head:
        recipe = parse_recipe(value)
        with self.lock(write=True):
            history = self._load()
            if self._synchronize(history, repair=True)[0].drift:
                raise _drift()
            if history.head != expected_head:
                raise invalid("The committed head changed before this edit could be saved.")
            return self._commit(history, recipe)

    def adopt(self) -> Head:
        with self.lock(write=True):
            history = self._load()
            head, _ = self._synchronize(history, repair=True)
            return self._commit(history, self._edit_candidate()) if head.drift else head

    def _transition(
        self,
        kind: Literal["undo", "redo", "checkpoint", "revert"],
        name: str | None = None,
    ) -> Head:
        if kind in {"checkpoint", "revert"} and (
            not name or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", name)
        ):
            raise invalid("Checkpoint name must be a valid identifier.")
        with self.lock(write=True):
            history = self._load()
            head, _ = self._synchronize(history, repair=True)
            if head.drift:
                raise _drift()
            target = head.head
            if kind in {"undo", "redo"}:
                stack = history.undo if kind == "undo" else history.redo
                if not stack:
                    raise invalid(f"No revision to {kind}.")
                target = stack[-1]
            elif kind == "revert":
                if not name or name not in history.checkpoints:
                    raise invalid("Unknown checkpoint.")
                target = history.checkpoints[name]
            event = Event(
                seq=head.sequence + 1,
                event=kind,
                head=target,
                parent=head.head,
                name=name,
                sha256=history.revisions[target],
            )
            _append(self._journal(), event)
            self._replay(history, event)
            head = history.current()
            self._materialize(head)
            return head

    def undo(self) -> Head:
        return self._transition("undo")

    def redo(self) -> Head:
        return self._transition("redo")

    def checkpoint(self, name: str) -> Head:
        return self._transition("checkpoint", name)

    def revert(self, name: str) -> Head:
        return self._transition("revert", name)
