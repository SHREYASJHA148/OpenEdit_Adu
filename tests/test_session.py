import hashlib
import json
import os
import subprocess
import sys

import pytest

from openedit.errors import OpenEditError
from openedit.recipe import digest, recipe_json
from openedit.session import Session, store


@pytest.fixture
def session(tmp_path):
    source = tmp_path / "source.mkv"
    source.write_bytes(b"synthetic source bytes")
    return Session.initialize(tmp_path / "project", source)


def changed(session, width=720):
    recipe = recipe_json(session.read().recipe)
    recipe["canvas"]["width"] = width
    return recipe


def edit(session, value):
    (session.root / "edit.json").write_text(json.dumps(value), encoding="utf-8")


def test_history_adoption_and_checkpoint(session):
    first = session.read()
    assert first.recipe.source.sha256 == hashlib.sha256(b"synthetic source bytes").hexdigest()
    edit(session, changed(session))
    with pytest.raises(OpenEditError) as failure:
        session.validate()
    assert failure.value.code == "E_RECIPE_DRIFT"
    assert session.read().hash == first.hash
    second = session.adopt()
    assert second.head > first.head and second.hash != first.hash
    session.checkpoint("wide")
    assert session.undo().hash == first.hash
    assert session.redo().hash == second.hash
    assert session.undo().hash == first.hash
    assert session.revert("wide").hash == second.hash
    assert session.undo().hash == first.hash
    latest = session.commit(changed(session, 640), expected_head=first.head)
    with pytest.raises(OpenEditError):
        session.redo()
    assert session.read().hash == latest.hash
    assert session.read().checkpoints == {"wide": second.head}


@pytest.mark.parametrize(
    "boundary,committed",
    [
        ("revision-before", False),
        ("revision-after", False),
        ("journal-before", False),
        ("journal-after", True),
        ("edit-before", True),
        ("edit-after", True),
        ("marker-before", True),
        ("marker-after", True),
    ],
)
def test_crash_boundaries(session, monkeypatch, boundary, committed):
    before = session.read()
    value = changed(session)
    atomic, append = store.atomic_write, store._append

    def crash(target, write, *args):
        if boundary == target + "-before":
            raise InterruptedError()
        write(*args)
        if boundary == target + "-after":
            raise InterruptedError()

    def atomic_injected(path, data):
        target = {"edit.json": "edit", "session.json": "marker"}.get(path.name, "revision")
        crash(target, atomic, path, data)

    with monkeypatch.context() as patch:
        patch.setattr(store, "atomic_write", atomic_injected)
        patch.setattr(store, "_append", lambda *args: crash("journal", append, *args))
        with pytest.raises(InterruptedError):
            session.commit(value, expected_head=before.head)
    head = Session(session.root).recover()
    assert (head.hash != before.hash) is committed
    assert session.validate().hash == head.hash
    assert digest(json.loads((session.root / "edit.json").read_text())) == head.hash
    session.commit(changed(session, 640), expected_head=head.head)


def test_recovery_of_partial_trailing_event_and_missing_materialization(session):
    (session.root / "edit.json").unlink()
    (session.root / "session.json").unlink()
    journal = session.root / "history/journal.jsonl"
    before = journal.read_bytes()
    with journal.open("ab") as stream:
        stream.write(b'{"event":"comm')
    assert session.recover().head == 1
    assert journal.read_bytes() == before
    assert session.validate().head == 1


def test_complete_corruption_is_not_ignored(session):
    journal = session.root / "history/journal.jsonl"
    with journal.open("ab") as stream:
        stream.write(b'{"event":"invalid"}\n')
    with pytest.raises(OpenEditError) as failure:
        session.recover()
    assert failure.value.code == "E_STATE_CORRUPT"


def test_revision_hash_corruption_refused(session):
    path = session.root / "history/revisions/000001.json"
    value = json.loads(path.read_bytes())
    value["canvas"]["width"] = 720
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(OpenEditError) as failure:
        session.read()
    assert failure.value.code == "E_STATE_CORRUPT"


def test_external_recipe_cannot_rebind_source(session):
    value = changed(session)
    value["source"]["path"] = "../../outside.mp4"
    edit(session, value)
    with pytest.raises(OpenEditError) as failure:
        session.adopt()
    assert failure.value.code == "E_PATH_FORBIDDEN"
    assert session.read().head == 1


def test_shared_readers_exclude_writers_across_processes(session):
    code = (
        "from pathlib import Path; from openedit.session import Session; "
        "from openedit.errors import OpenEditError; import sys;\n"
        "try:\n with Session(Path(sys.argv[1])).lock(write=sys.argv[2]=='w'): pass\n"
        "except OpenEditError as e:\n print(e.code); sys.exit(e.status)"
    )
    with session.lock(write=False):
        reader = subprocess.run(
            [sys.executable, "-c", code, str(session.root), "r"], capture_output=True, timeout=15
        )
        writer = subprocess.run(
            [sys.executable, "-c", code, str(session.root), "w"], capture_output=True, timeout=15
        )
    assert reader.returncode == 0, reader.stderr
    assert writer.returncode == 6 and writer.stdout.strip() == b"E_LOCK_HELD"


def test_symlink_internal_path_refused(session, tmp_path):
    if os.name == "nt":
        from _winapi import CreateJunction

        other_dir = tmp_path / "external-dir"
        other_dir.mkdir()
        original = session.root / "history"
        original.rename(session.root / "history-original")
        CreateJunction(str(other_dir), str(original))
        with pytest.raises(OpenEditError) as failure:
            session.recover()
        assert failure.value.code == "E_PATH_FORBIDDEN"
        assert list(other_dir.iterdir()) == []
        return
    other = tmp_path / "external"
    other.write_bytes(b"external contents")
    (session.root / "edit.json").unlink()
    try:
        (session.root / "edit.json").symlink_to(other)
    except OSError:
        pytest.skip("host does not permit symlink creation")
    with pytest.raises(OpenEditError) as failure:
        session.recover()
    assert failure.value.code == "E_PATH_FORBIDDEN"
    assert other.read_bytes() == b"external contents"


def test_ungraceful_process_exit_releases_lock_and_recovers_committed_head(session):
    code = """
import os
import sys
from pathlib import Path
from openedit.recipe import recipe_json
from openedit.session import Session, store

session = Session(Path(sys.argv[1]))
head = session.read()
recipe = recipe_json(head.recipe)
recipe["canvas"]["width"] = 720
write = store._append

def exit_after_journal(path, event):
    write(path, event)
    os._exit(91)

store._append = exit_after_journal
session.commit(recipe, expected_head=head.head)
"""
    child = subprocess.run(
        [sys.executable, "-c", code, str(session.root)], capture_output=True, timeout=15
    )
    assert child.returncode == 91, child.stderr
    assert session.recover().recipe.canvas.width == 720
    assert session.validate().head == 2


def test_stale_candidate_cannot_replace_a_newer_head(session):
    original = session.read()
    stale = changed(session, 800)
    first = session.commit(changed(session, 720), expected_head=original.head)
    with pytest.raises(OpenEditError, match="committed head changed"):
        session.commit(stale, expected_head=original.head)
    assert session.validate().hash == first.hash


def test_internal_hardlink_is_refused(session, tmp_path):
    outside = tmp_path / "outside"
    outside.write_bytes(b"immutable external data")
    edit_path = session.root / "edit.json"
    edit_path.unlink()
    edit_path.hardlink_to(outside)
    with pytest.raises(OpenEditError) as failure:
        session.recover()
    assert failure.value.code == "E_PATH_FORBIDDEN"
    assert outside.read_bytes() == b"immutable external data"


def test_stage_and_discard_preserve_committed_recipe(session):
    original = session.read()
    staged, base = session.stage("cut", {"range": {"src": [0, 1]}})
    assert base.head == staged.base_revision == original.head
    assert base.hash == staged.base_hash == original.hash
    assert session.read().hash == original.hash
    assert staged.recipe.steps[-1].id == staged.id

    with pytest.raises(OpenEditError, match="Discard the staged edit"):
        session.stage("cut", {"range": {"src": [1, 2]}})

    assert session.discard().hash == original.hash
    assert session.read().head == original.head
    assert not (session.root / "staged.json").exists()


def test_retry_and_keep_make_one_reversible_commit(session):
    original = session.read()
    first, _ = session.stage("cut", {"range": {"src": [0, 1]}})
    retry, _ = session.stage(None, {"range": {"src": [1, 2]}})
    assert first.id != retry.id
    kept = session.keep()
    assert kept.head == original.head + 1
    assert kept.recipe.steps[-1].id == retry.id
    assert session.undo().hash == original.hash
    assert session.redo().hash == kept.hash
