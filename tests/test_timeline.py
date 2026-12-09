from fractions import Fraction as F

import pytest
from hypothesis import given
from hypothesis import strategies as st

from openedit.errors import OpenEditError
from openedit.recipe import parse_recipe
from openedit.timeline import compile_timeline, quantize


def recipe(*steps):
    return parse_recipe(
        {
            "schema": "openedit.recipe/1",
            "source": {"path": "s", "sha256": "a" * 64},
            "canvas": {"width": 160, "height": 96, "fps": {"num": 10, "den": 1}, "fit": "contain"},
            "export_profile": "landscape_web",
            "marks": [],
            "steps": [
                dict(id=f"s{i}", op_version=1, enabled=True, op=op, params=params)
                for i, (op, params) in enumerate(steps)
            ],
        }
    )


@given(st.integers(1, 8), st.integers(10, 18), st.sampled_from([0.5, 1, 1.5, 2]))
def test_round_trip(a, b, speed):
    t = compile_timeline(
        recipe(
            ("cut", {"range": {"src": [a / 10, b / 10]}}),
            (
                "speed",
                {
                    "range": {"src": [0, a / 10]},
                    "factor": speed,
                    "audio": "preserve",
                    "frames": "duplicate",
                },
            ),
        ),
        F(2),
    )
    assert t.src_to_tl(F(a, 10)) is None
    assert t.tl_to_src(t.src_to_tl(F(b, 10))) == F(b, 10)
    assert t.frames == quantize(F(a, 10) / F(str(speed)) + 2 - F(b, 10), F(10))
    for s in t.segments:
        p = (s.start + s.end) / 2
        assert t.tl_to_src(t.src_to_tl(p)) == p


def test_trim_intersection_and_counter():
    t = compile_timeline(
        recipe(
            ("trim", {"ranges": [{"src": [0.1, 1.6]}]}),
            ("trim", {"ranges": [{"src": [0.2, 1.5]}]}),
            ("cut", {"range": {"src": [0.6, 0.9]}}),
        ),
        F(2),
    )
    assert [t.frame_source(i) * 10 for i in range(t.frames)] == [2, 3, 4, 5, 9, 10, 11, 12, 13, 14]
    assert t.source_frames(F(1, 2), F(1)) == [(3, 4), (4, 5)]


def test_orphan_and_overlap():
    with pytest.raises(OpenEditError) as e:
        compile_timeline(
            recipe(
                ("cut", {"range": {"src": [0, 1]}}),
                (
                    "flash",
                    {
                        "at": {"src": 0.5},
                        "color": "#ffffff",
                        "peak": 1,
                        "decay": "linear",
                        "frames": 2,
                    },
                ),
            ),
            F(2),
        )
    assert e.value.code == "E_TIME_ORPHANED"
    speed = (
        "speed",
        {"range": {"src": [0, 1]}, "factor": 2, "audio": "preserve", "frames": "duplicate"},
    )
    with pytest.raises(OpenEditError) as e:
        compile_timeline(recipe(speed, speed), F(2))
    assert e.value.code == "E_OP_CONFLICT"


def test_clip_effect_and_index():
    r = recipe(
        ("cut", {"range": {"src": [0.6, 0.9]}}),
        (
            "zoom",
            {
                "range": {"src": [0.4, 1.2]},
                "from": 1,
                "to": 1.5,
                "ease": "linear",
                "anchor": {"x": 0.5, "y": 0.5},
            },
        ),
    )
    timeline = compile_timeline(r, F(2))
    assert timeline.operation_segments == {"s0": (), "s1": (0, 1)}
    assert timeline.warnings == ("Range clipped for s1.",)
