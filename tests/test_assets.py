import json
from pathlib import Path

import pytest

from openedit.assets import read_asset
from openedit.errors import OpenEditError
from openedit.recipe import recipe_json
from openedit.session import Session


def test_registry_checksums_and_recipe_assets(tmp_path: Path):
    source = tmp_path / "source"
    source.write_bytes(b"synthetic")
    session = Session.initialize(tmp_path / "session", source)
    transcript = tmp_path / "captions.json"
    transcript.write_text('{"cues":[]}', encoding="utf-8")
    asset_id = session.register_asset(transcript, "transcript", "authored fixture")
    metadata = json.loads((session.root / "assets" / f"{asset_id}.json").read_bytes())
    assert metadata["provenance"] == "authored fixture"
    payload = recipe_json(session.read().recipe)
    payload["steps"] = [
        {
            "id": "caption",
            "op": "captions",
            "op_version": 1,
            "enabled": True,
            "params": {"transcript": asset_id, "position": {"x": 0.5, "y": 0.9}},
        }
    ]
    session.commit(payload, expected_head=1)
    assert session.validate().head == 2
    (session.root / "assets" / asset_id).write_text('{"cues":["modified"]}', encoding="utf-8")
    with pytest.raises(OpenEditError) as failure:
        session.validate()
    assert failure.value.code == "E_ASSET_UNKNOWN"
    with pytest.raises(OpenEditError):
        read_asset(session.root, "../" + asset_id)
