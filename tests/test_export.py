import json
import shutil
import sys
import threading
from fractions import Fraction
from importlib import import_module

import pytest
from media_fixtures import ff

from openedit.cli import main
from openedit.errors import OpenEditError
from openedit.files import source_hash
from openedit.media import metadata
from openedit.render.export import export
from openedit.render.runner import execute
from openedit.session import Session

CANVAS = {"width": 160, "height": 96, "fps": {"num": 10, "den": 1}, "fit": "contain"}


def create(root, source):
    return Session.initialize(root, source, recipe_fields={"canvas": CANVAS}, ingest=True)


def test_cli_repeated_export(media, tmp_path, capsys):
    root = tmp_path / "session"
    source = media / "counter.mkv"
    original_hash = source_hash(source)
    args = ["--session", str(root)]
    assert main([*args, "init", str(source), "--canvas", json.dumps(CANVAS), "--json"]) == 0
    capsys.readouterr()
    previous = None
    for _ in range(2):
        assert main([*args, "export", "--verbose", "--json"]) == 0
        out, err = capsys.readouterr()
        payload = json.loads(out)
        data = payload["data"]
        assert any(json.loads(line)["event"] == "progress" for line in err.splitlines())
        paths = {a["kind"]: root / a["path"] for a in payload["artifacts"]}
        assert all(source_hash(root / a["path"]) == a["sha256"] for a in payload["artifacts"])
        manifest = json.loads(paths["manifest"].read_bytes())
        lock = json.loads(paths["lock"].read_bytes())
        assert manifest["source_sha256"] == original_hash == source_hash(source)
        assert manifest["plan_hash"] == lock["plan_hash"] == data["plan_hash"]
        if previous:
            assert data["plan_hash"] == previous
        previous = data["plan_hash"]
        raw = ff(
            "-i", paths["video"], "-an", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-", cwd=root
        )
        assert len(raw) == 20 * 160 * 96 * 3 // 2
        assert (
            max(
                abs(x - y)
                for x, y in zip(raw[:: 160 * 96 * 3 // 2], range(24, 177, 8), strict=True)
            )
            < 4
        )
        events = [
            json.loads(line) for line in (root / "history/journal.jsonl").read_bytes().splitlines()
        ]
        assert events[-1]["export"]["id"] == data["export_id"]


@pytest.mark.parametrize("name", ["vfr.mkv", "odd.mkv"])
def test_silent_sources(media, tmp_path, name):
    session = create(tmp_path / "s", media / name)
    data, _ = export(session)
    final = session.root / data["artifacts"][0]["path"]
    pcm = ff("-i", final, "-vn", "-f", "s16le", "-", cwd=tmp_path)
    assert pcm and not any(pcm)
    if name == "vfr.mkv":
        raw = ff("-i", final, "-an", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-", cwd=tmp_path)
        ids = list(raw[:: 160 * 96 * 3 // 2])
        assert ids[1] == ids[2] == ids[3] and len(ids) == 20
    else:
        assert data["frames"] == 1


def test_rotated_quadrant_and_fractional_rate(tmp_path):
    ff(
        "-f",
        "lavfi",
        "-i",
        "color=black:s=160x96:r=10:d=1",
        "-vf",
        "drawbox=x=0:y=0:w=80:h=48:c=white:t=fill",
        "-c:v",
        "libx264",
        "base.mp4",
        cwd=tmp_path,
    )
    ff("-i", "base.mp4", "-c", "copy", "-metadata:s:v:0", "rotate=90", "rotated.mp4", cwd=tmp_path)
    # Recent FFmpeg builds require the explicit input display-matrix option.
    from openedit.media import probe

    rotated = tmp_path / "rotated.mp4"
    if probe(rotated, source_hash(rotated))["rotation"] == 0:
        ff("-display_rotation", "90", "-i", "base.mp4", "-c", "copy", "matrix.mp4", cwd=tmp_path)
        rotated = tmp_path / "matrix.mp4"
    canvas = {
        **CANVAS,
        "width": 96,
        "height": 160,
        "fps": {"num": 30000, "den": 1001},
        "fit": "cover",
    }
    session = Session.initialize(
        tmp_path / "s", rotated, recipe_fields={"canvas": canvas}, ingest=True
    )
    head = session.read()
    assert metadata(session.root, head.recipe.source)["display_size"] == [96, 160]
    data, _ = export(session)
    final = session.root / data["artifacts"][0]["path"]
    raw = ff(
        "-i", final, "-frames:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-", cwd=tmp_path
    )
    assert [raw[y * 96 + x] > 200 for x, y in ((4, 4), (90, 4), (4, 154), (90, 154))] == [
        False,
        False,
        True,
        False,
    ]
    assert Fraction(probe(final, source_hash(final))["video"]["avg_frame_rate"]) == Fraction(
        30000, 1001
    )


def test_changed_source_and_cancelled_export(media, tmp_path, monkeypatch):
    original = tmp_path / "source.mkv"
    shutil.copyfile(media / "counter.mkv", original)
    session = create(tmp_path / "session", original)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(KeyboardInterrupt):
        export(session, cancel=cancel)
    assert list((session.root / "exports").iterdir()) == []
    module = import_module("openedit.render.export")
    real_execute = module.execute

    def change_after_encode(*args, **kwargs):
        real_execute(*args, **kwargs)
        with original.open("ab") as f:
            f.write(b"modified")

    monkeypatch.setattr(module, "execute", change_after_encode)
    with pytest.raises(OpenEditError) as e:
        export(session)
    assert e.value.code == "E_SOURCE_CHANGED"
    monkeypatch.setattr(module, "execute", lambda *a, **k: pytest.fail("encode started"))
    with pytest.raises(OpenEditError) as e:
        export(session)
    assert e.value.code == "E_SOURCE_CHANGED"
    assert list((session.root / "exports").iterdir()) == []


def test_runner_timeout_and_bounded_diagnostics():
    with pytest.raises(OpenEditError, match="timed out"):
        execute([sys.executable, "-c", "import time; time.sleep(8)"], timeout=0.2)
    with pytest.raises(OpenEditError) as e:
        execute(
            [sys.executable, "-c", "import sys; sys.stderr.write('x'*200000); sys.exit(5)"],
            timeout=8,
        )
    assert len(e.value.details["diagnostic"]) <= 2048 and e.value.details["exit_code"] == 5


@pytest.mark.parametrize("damage", [None, "final.mp4", "edit.json", "edit.lock.json"])
def test_export_recovers_after_journal_before_promotion(media, tmp_path, monkeypatch, damage):
    from openedit.session import store

    session = create(tmp_path / "s", media / "odd.mkv")
    original_append = store._append

    def interrupt(path, event):
        original_append(path, event)
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(store, "_append", interrupt)
        with pytest.raises(InterruptedError):
            export(session)
    assert all(p.name.startswith(".") for p in (session.root / "exports").iterdir())
    if damage:
        pending = next((session.root / "exports").glob(".ready-*"))
        (pending / damage).write_bytes(b"damaged")
        with pytest.raises(OpenEditError, match="artifact hash mismatch") as e:
            session.recover()
        assert e.value.code == "E_STATE_CORRUPT"
        assert not list((session.root / "exports").glob("[!.]*/final.mp4"))
        return
    assert session.recover().head == 1
    assert len(list((session.root / "exports").glob("*/final.mp4"))) == 1
    assert not list((session.root / "exports").glob(".ready-*"))


def test_runner_fails_if_log_parser_fails():
    def reject(line):
        raise ValueError("log parser failure")

    with pytest.raises(OpenEditError, match="Could not process render diagnostics"):
        execute(
            [sys.executable, "-c", "import sys; print('diagnostic', file=sys.stderr)"],
            timeout=10,
            log_line=reject,
        )


def test_cancellation_between_scan_and_publication(media, tmp_path, monkeypatch):
    module = import_module("openedit.render.export")
    cancel = threading.Event()
    session = create(tmp_path / "s", media / "odd.mkv")
    scan = module.scan

    def cancel_after_scan(*args, **keywords):
        result = scan(*args, **keywords)
        cancel.set()
        return result

    monkeypatch.setattr(module, "scan", cancel_after_scan)
    with pytest.raises(KeyboardInterrupt):
        export(session, cancel=cancel)
    assert not list((session.root / "exports").iterdir())


def test_range_conversion_pixels(tmp_path):
    from openedit.media import probe

    ff(
        "-f",
        "lavfi",
        "-i",
        "nullsrc=s=160x96:r=10:d=0.2,format=yuv444p,"
        "geq=lum='if(lt(X,80),0,255)':cb=128:cr=128,"
        "setparams=range=full:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
        "-c:v",
        "ffv1",
        "-color_range",
        "pc",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "chart.mkv",
        cwd=tmp_path,
    )
    source = tmp_path / "chart.mkv"
    assert probe(source, source_hash(source))["colour"]["range"] == "pc"
    session = create(tmp_path / "s", source)
    data, _ = export(session)
    raw = ff(
        "-i",
        session.root / data["artifacts"][0]["path"],
        "-frames:v",
        "1",
        "-pix_fmt",
        "yuv420p",
        "-f",
        "rawvideo",
        "-",
        cwd=tmp_path,
    )
    assert abs(raw[8] - 16) <= 2 and abs(raw[150] - 235) <= 2


@pytest.mark.parametrize("speed", [None, 1.5, 2])
def test_structural_export_keeps_expected_frames(media, tmp_path, speed):
    root = tmp_path / "session"
    source = media / "counter.mkv"
    args = ["--session", str(root)]
    assert main([*args, "init", str(source), "--canvas", json.dumps(CANVAS)]) == 0
    materialized = root / "edit.json"
    recipe = json.loads(materialized.read_bytes())
    recipe["steps"] = [
        {
            "id": "keep",
            "op": "trim",
            "op_version": 1,
            "enabled": True,
            "params": {"ranges": [{"src": [0.2, 1.5]}]},
        },
        {
            "id": "remove",
            "op": "cut",
            "op_version": 1,
            "enabled": True,
            "params": {"range": {"src": [0.6, 0.9]}},
        },
    ]
    if speed:
        recipe["steps"].append(
            {
                "id": "fast",
                "op": "speed",
                "op_version": 1,
                "enabled": True,
                "params": {
                    "range": {"src": [0.9, 1.5]},
                    "factor": speed,
                    "audio": "preserve",
                    "frames": "duplicate",
                },
            }
        )
    materialized.write_text(json.dumps(recipe), encoding="utf-8")
    assert main([*args, "recipe", "adopt"]) == 0
    data, _ = export(Session(root))
    output = root / data["artifacts"][0]["path"]
    raw = ff("-i", output, "-an", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-", cwd=root)
    expected = [40, 48, 56, 64, 96, 104, 112, 120, 128, 136]
    if speed == 2:
        expected = [40, 48, 56, 64, 104, 120, 136]
    elif speed == 1.5:
        expected = [40, 48, 56, 64, 96, 112, 120, 136]
    assert all(
        abs(actual - target) < 4
        for actual, target in zip(raw[:: 160 * 96 * 3 // 2], expected, strict=True)
    )


def test_slow_muted_segment_stays_silent(media, tmp_path):
    root = tmp_path / "session"
    args = ["--session", str(root)]
    assert main([*args, "init", str(media / "counter.mkv"), "--canvas", json.dumps(CANVAS)]) == 0
    materialized = root / "edit.json"
    recipe = json.loads(materialized.read_bytes())
    recipe["steps"] = [
        {
            "id": "slow",
            "op": "speed",
            "op_version": 1,
            "enabled": True,
            "params": {
                "range": {"src": [0, 2]},
                "factor": 0.5,
                "audio": "mute",
                "frames": "duplicate",
            },
        }
    ]
    materialized.write_text(json.dumps(recipe), encoding="utf-8")
    assert main([*args, "recipe", "adopt"]) == 0
    data, _ = export(Session(root))
    assert data["frames"] == 40
    output = root / data["artifacts"][0]["path"]
    pcm = ff("-i", output, "-vn", "-f", "s16le", "-", cwd=root)
    assert len(pcm) >= 4 * 48000 * 4 and not any(pcm)


def test_preview_window_matches_effect_timing(media, tmp_path):
    from openedit.render.preview import preview

    session = create(tmp_path / "session", media / "counter.mkv")
    session.stage(
        "zoom",
        {
            "range": {"src": [0.2, 1.7]},
            "from": 1,
            "to": 1.6,
            "ease": "in_out_cubic",
            "anchor": {"x": 0.25, "y": 0.75},
        },
    )
    session.keep()
    session.stage(
        "flash", {"at": {"src": 0.8}, "frames": 3, "color": "#ffffff", "decay": "linear", "peak": 1}
    )
    original = session.read().hash
    result, _ = preview(session, window="0.6:1.2")
    assert session.read().hash == original
    assert result["frames"] == 6
    assert len(result["artifacts"]) == 3
    assert all((session.root / a["path"]).is_file() for a in result["artifacts"])
    session.keep()
    delivery, delivery_head = export(session)

    def lumas(artifact):
        raw = ff(
            "-i",
            session.root / artifact["path"],
            "-an",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "rawvideo",
            "-",
            cwd=session.root,
        )
        return raw[:: 160 * 96 * 3 // 2]

    proxy, full = lumas(result["artifacts"][0]), lumas(delivery["artifacts"][0])
    assert proxy[2] > 210 and full[8] > 210
    assert max(abs(a - b) for a, b in zip(proxy, full[6:12], strict=True)) < 12
    session.stage("cut", {"range": {"src": [0.1, 0.2]}})
    first, _ = preview(session, full=True)
    session.stage(None, {"range": {"src": [0.1, 0.3]}})
    second, _ = preview(session, full=True)
    assert first["frames"] == 19 and second["frames"] == 18
    assert first["staged_id"] != second["staged_id"]
    assert (session.root / first["artifacts"][2]["path"]).exists()
    assert session.read().hash == delivery_head.hash


def test_overlapping_zooms_and_flashes(tmp_path):
    gradient = tmp_path / "gradient.mkv"
    ff(
        "-f",
        "lavfi",
        "-i",
        "nullsrc=s=160x96:r=10:d=1,geq=lum='24+X':cb=128:cr=128",
        "-c:v",
        "ffv1",
        gradient,
        cwd=tmp_path,
    )
    session = create(tmp_path / "s", gradient)
    for scale, anchor in ((1.25, 0), (1.5, 1)):
        session.stage(
            "zoom",
            {
                "range": {"src": [0, 1]},
                "from": scale,
                "to": scale,
                "ease": "linear",
                "anchor": {"x": anchor, "y": 0},
            },
        )
        session.keep()
    for color in ("#ff0000", "#00ff00", "#7f0000"):
        session.stage(
            "flash", {"at": {"src": 0.4}, "frames": 2, "color": color, "decay": "linear", "peak": 1}
        )
        session.keep()
    data, _ = export(session)
    path = session.root / data["artifacts"][0]["path"]
    pixels = ff("-i", path, "-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "-", cwd=tmp_path)
    frames = [pixels[i : i + 3] for i in range(0, len(pixels), 160 * 96 * 3)]
    assert 48 <= frames[0][0] <= 72
    assert frames[4][0] >= 240 and frames[4][1] >= 240 and frames[4][2] < 85
    assert frames[5][0] > frames[0][0] and frames[5][1] > frames[0][1]
    assert frames[6] == frames[0]
