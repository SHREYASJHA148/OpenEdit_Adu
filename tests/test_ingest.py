from fractions import Fraction as F

import pytest
from media_fixtures import ff
from test_timeline import recipe

from openedit.errors import OpenEditError
from openedit.files import source_hash
from openedit.media import metadata, probe
from openedit.session import Session
from openedit.timeline import compile_timeline


def test_counter_ingest_and_selection(media, tmp_path):
    source = media / "counter.mkv"
    session = Session.initialize(tmp_path / "s", source, ingest=True)
    head = session.read()
    p = metadata(session.root, head.recipe.source)
    assert p["audio"]["sample_rate"] == "44100" and p["audio"]["channels"] == 1
    t = compile_timeline(
        recipe(
            ("trim", {"ranges": [{"src": [0.2, 1.5]}]}), ("cut", {"range": {"src": [0.6, 0.9]}})
        ),
        F(p["duration"]),
    )
    raw = ff("-i", source, "-an", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-", cwd=media)
    ids = [int(t.frame_source(i) * 10) for i in range(t.frames)]
    assert [raw[n * 160 * 96 * 3 // 2] for n in ids] == [
        40,
        48,
        56,
        64,
        96,
        104,
        112,
        120,
        128,
        136,
    ]
    cache = next((session.root / "cache").glob("probe-*.json"))
    cache.write_bytes(b"{}")
    assert metadata(session.root, head.recipe.source) == p


def test_vfr_and_odd(media):
    p = probe(media / "odd.mkv", source_hash(media / "odd.mkv"))
    assert p["audio"] is None and p["display_size"] == [65, 49] and F(p["duration"]) == F(1, 10)
    p = probe(media / "vfr.mkv", source_hash(media / "vfr.mkv"))
    t = compile_timeline(recipe(), F(p["duration"]))
    raw = ff(
        "-i",
        "vfr.mkv",
        "-vf",
        "fps=10:start_time=0:round=near",
        "-pix_fmt",
        "yuv420p",
        "-f",
        "rawvideo",
        "-",
        cwd=media,
    )
    assert raw[:: 160 * 96 * 3 // 2] == bytes([24, 32, 32, 32, *range(56, 177, 8)])
    assert t.frames == len(raw) // (160 * 96 * 3 // 2)


def test_reject_hdr_and_malformed(media, tmp_path):
    with pytest.raises(OpenEditError) as e:
        Session.initialize(tmp_path / "s", media / "hdr.mkv", ingest=True)
    assert e.value.code == "E_HDR_UNSUPPORTED" and not (tmp_path / "s").exists()
    bad = tmp_path / "bad.mov"
    bad.write_bytes(b"not a movie")
    with pytest.raises(OpenEditError):
        probe(bad, source_hash(bad))


def test_duration_tag_requires_fixed_point_clock():
    from openedit.media import _duration

    with pytest.raises(ValueError, match="duration tag"):
        _duration({"tags": {"DURATION": "00:00:1e2"}}, None)


def test_conform_rechecks_color_and_stream_metadata():
    from dataclasses import replace

    from openedit.render.planner import Conform

    conform = Conform(160, 96, "10", "contain", "bt709", "bt709", "bt709", "tv", 0, None, 0, 0)
    for change in ({"matrix": "invalid"}, {"video_index": True}, {"audio_index": -1}):
        with pytest.raises(OpenEditError) as failure:
            replace(conform, **change)
        assert failure.value.code == "E_PARAM_RANGE"
