import hashlib
import json

from openedit.cli import main
from openedit.session import Session


def test_session_lifecycle_without_ffmpeg(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source [日本語].mkv"
    source.write_bytes(b"stage 2 source")
    root = tmp_path / "session"
    monkeypatch.setenv("PATH", "")
    prefix = ["--session", str(root)]

    def run(*args, status=0):
        assert main([*prefix, *args, "--json"]) == status
        out, err = capsys.readouterr()
        assert err == ""
        result = json.loads(out)
        assert result["ok"] == (status == 0)
        return result

    Session.initialize(root, source, copy=True)  # Legacy unprobed workspace.
    initial = run("show")
    assert initial["state"]["head_revision"] == 1
    show = run("show")
    expected = hashlib.sha256(source.read_bytes()).hexdigest()
    assert show["data"]["recipe"]["source"]["sha256"] == expected
    assert (root / "source.mkv").read_bytes() == source.read_bytes()
    assert run("validate")["data"]["valid"]
    assert run("checkpoint", "set", "original")["data"]["checkpoints"] == {"original": 1}

    recipe = show["data"]["recipe"]
    recipe["canvas"]["width"] = 720
    (root / "edit.json").write_text(json.dumps(recipe), encoding="utf-8")
    assert run("validate", status=6)["error"]["code"] == "E_RECIPE_DRIFT"
    adopted = run("recipe", "adopt")
    assert adopted["state"]["head_revision"] == 3
    assert run("undo")["state"]["recipe_hash"] == initial["state"]["recipe_hash"]
    assert run("redo")["state"]["recipe_hash"] == adopted["state"]["recipe_hash"]
    assert run("revert", "--to", "original")["state"] == initial["state"]
    assert run("schema", "--op", "zoom")["data"]["schema"]["additionalProperties"] is False
    assert run("--help")["data"]["help"].startswith("usage:")


def test_verbose_event_keeps_json_pure(capsys):
    assert main(["schema", "--json", "--verbose"]) == 0
    out, err = capsys.readouterr()
    payload, event = json.loads(out), json.loads(err)
    assert event["request_id"] == payload["request_id"]
    assert event["event"] == "command_completed"
