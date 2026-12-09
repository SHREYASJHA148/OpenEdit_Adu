import json
from pathlib import Path

import pytest
from media_fixtures import ff

from openedit.errors import OpenEditError
from openedit.render.export import export
from openedit.render.preview import preview
from openedit.session import Session
from openedit.transcript import import_transcript, inspect_transcript, parse

CANVAS = {"width": 320, "height": 192, "fps": {"num": 10, "den": 1}, "fit": "contain"}


def session_for(root: Path, source: Path) -> Session:
    return Session.initialize(root, source, recipe_fields={"canvas": CANVAS}, ingest=True)


def test_caption_render_and_strict_safe_zone(media, tmp_path):
    session = session_for(tmp_path / "s", media / "counter.mkv")
    subtitle = tmp_path / "text.srt"
    subtitle.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\n{\\pos(0,0)} Caf\u00e9\n", encoding="utf-8"
    )
    identifier, _ = import_transcript(session, subtitle, "src", False)
    assert inspect_transcript(session.root, identifier)["untrusted_text"] is True
    params = {"transcript": identifier, "position": {"x": 0.5, "y": 0.85}, "safe_margin": 0.05}
    session.stage("captions", params)
    trial, _ = preview(session, window="0.3:1.8")
    assert trial["frames"] == 15
    kept = session.keep()
    result, _ = export(session, strict=True)
    artifacts = {item["kind"]: session.root / item["path"] for item in result["artifacts"]}
    manifest = json.loads(artifacts["manifest"].read_bytes())
    assert manifest["qa_results"]["captions"]["checked"] == 1
    assert manifest["qa"] == "passed"
    assert kept.hash == manifest["recipe_hash"]
    raw = ff(
        "-i",
        artifacts["video"],
        "-an",
        "-pix_fmt",
        "yuv420p",
        "-f",
        "rawvideo",
        "-",
        cwd=session.root,
    )
    frame_size = 320 * 192 * 3 // 2
    assert max(raw[320 * 192 : frame_size]) <= 129
    assert max(raw[6 * frame_size : 6 * frame_size + 320 * 192]) > 205

    value = kept.recipe.model_dump(mode="json", by_alias=True)
    value["steps"][-1]["params"]["position"]["y"] = 0.055
    session.commit(value, expected_head=kept.head)
    with pytest.raises(OpenEditError) as exc:
        export(session, strict=True)
    assert exc.value.code == "E_QA_FAILED"
    assert "caption_safe_zone" in exc.value.details["failed"]


def test_timeline_import_splits_across_cut(media, tmp_path):
    session = session_for(tmp_path / "s", media / "counter.mkv")
    session.stage("cut", {"range": {"src": [0.6, 0.9]}})
    session.keep()
    vtt = tmp_path / "cues.vtt"
    vtt.write_text("WEBVTT\n\n00:00.400 --> 00:00.800\nA cue\n", encoding="utf-8")
    asset, _ = import_transcript(session, vtt, "tl", False)
    assert inspect_transcript(session.root, asset)["cues"] == [
        {"start": "2/5", "end": "3/5", "text": "A cue"},
        {"start": "9/10", "end": "11/10", "text": "A cue"},
    ]


def test_strict_black_and_freeze(tmp_path):
    source = tmp_path / "black.mp4"
    ff(
        "-f",
        "lavfi",
        "-i",
        "color=black:size=320x192:rate=10:duration=3",
        "-c:v",
        "libx264",
        source,
        cwd=tmp_path,
    )
    session = session_for(tmp_path / "s", source)
    with pytest.raises(OpenEditError) as exc:
        export(session, strict=True)
    assert set(exc.value.details["failed"]) >= {"black_frames", "frozen_frames"}
    assert not list((session.root / "exports").iterdir())
    report, _ = export(session)
    assert report["qa"] == "failed"


def test_malformed_and_overlapping_transcript(tmp_path):
    source = tmp_path / "bad.srt"
    source.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nA\n\n2\n00:00:00,500 --> 00:00:01,100\nB\n",
        encoding="utf-8",
    )
    with pytest.raises(OpenEditError, match="non-overlapping"):
        parse(source)
    source.write_text("1\n00:00:0e,000 --> 00:00:01,000\nA\n", encoding="utf-8")
    with pytest.raises(OpenEditError, match="fixed-point"):
        parse(source)


def test_cache_collection_and_bundle_keep_referenced_probe(media, tmp_path, monkeypatch):
    from zipfile import ZipFile

    from openedit.diagnostics.workspace import cache, debug_bundle

    session = session_for(tmp_path / "s", media / "counter.mkv")
    head = session.read()
    active = session.root / "cache" / f"probe-{head.recipe.source.probe_hash}.json"
    stale = session.root / "cache" / ("probe-" + "a" * 64 + ".json")
    stale.write_bytes(b"stale")
    session.stage("cut", {"range": {"src": [0.5, 0.6]}})
    session.keep()
    status, _ = cache(session)
    assert len(status["entries"]) == 2
    report, _ = cache(session, collect=True)
    assert report["removed_bytes"] == 5 and active.exists() and not stale.exists()
    monkeypatch.setenv("PATH", "")
    data, _ = debug_bundle(session)
    with ZipFile(session.root / data["artifacts"][0]["path"]) as archive:
        content = archive.read("diagnostics.json")
        assert b"counter.mkv" not in content
        assert json.loads(content)["environment"]["error_code"] == "E_CAPABILITY_MISSING"
