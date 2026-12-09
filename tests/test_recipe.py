import json

import pytest

from openedit.errors import OpenEditError
from openedit.recipe import Recipe, decode, digest, parse_recipe


def sample() -> dict:
    return {
        "schema": "openedit.recipe/1",
        "source": {"path": "../demo.mkv", "sha256": "a" * 64},
        "canvas": {"width": 1080, "height": 1920, "fps": {"num": 30, "den": 1}, "fit": "cover"},
        "export_profile": "short_vertical",
        "marks": [{"id": "intro", "time": {"src": 0}, "label": "Intro"}],
        "steps": [
            {
                "id": "zoom-001",
                "op": "zoom",
                "op_version": 1,
                "enabled": True,
                "params": {
                    "range": {"src": [1, 2]},
                    "from": 1,
                    "to": 1.1,
                    "ease": "linear",
                    "anchor": {"x": 0.5, "y": 0.5},
                },
            }
        ],
    }


@pytest.mark.parametrize(
    "key,value",
    [
        ("op", "arbitrary_filter"),
        ("op_version", 2),
        ("op_version", True),
        ("enabled", "true"),
        ("params", {"ffmpeg_filter": "movie=outside"}),
    ],
)
def test_unknown_or_invalid_operation_rejected(key, value):
    recipe = sample()
    recipe["steps"][0][key] = value
    with pytest.raises(OpenEditError, match="schema"):
        parse_recipe(recipe)


@pytest.mark.parametrize(
    "field,value",
    [
        ("from", "1.2"),
        ("to", float("nan")),
        ("range", {"src": [2, 1]}),
        ("range", {"tl": [1, 2]}),
        ("range", [1, 2]),
        ("ease", "surprise"),
        ("anchor", {"x": 2, "y": 0}),
        ("graph", "scale=1:1"),
    ],
)
def test_hostile_parameters(field, value):
    recipe = sample()
    recipe["steps"][0]["params"][field] = value
    with pytest.raises(OpenEditError, match="schema"):
        parse_recipe(recipe)


def test_hash_normalizes_keys_whitespace_and_numbers():
    first = parse_recipe(sample())
    raw = json.dumps(sample(), sort_keys=True, indent=4).replace('"from": 1,', '"from": 1.0,')
    second = parse_recipe(decode(raw.encode("utf-8")))
    assert digest(first.model_dump(mode="json")) == digest(second.model_dump(mode="json"))


def test_schema_from_models():
    schema = Recipe.model_json_schema(by_alias=True)
    assert schema["additionalProperties"] is False
    assert schema["properties"]["schema"]["const"] == "openedit.recipe/1"
    assert set(schema["properties"]["steps"]["items"]["discriminator"]["mapping"]) == {
        "trim",
        "cut",
        "speed",
        "zoom",
        "flash",
        "captions",
    }


@pytest.mark.parametrize(
    "raw", [b'{"a":1,"a":2}', b'{"a":Infinity}', b'{"a":1e309}', b"\xff", b"[" * 3000]
)
def test_unsafe_json_rejected(raw):
    with pytest.raises(OpenEditError, match="JSON"):
        decode(raw)


def test_duplicate_ids_and_unknown_mark():
    recipe = sample()
    recipe["steps"].append(recipe["steps"][0])
    with pytest.raises(OpenEditError, match="schema"):
        parse_recipe(recipe)
    recipe["steps"] = [
        {
            "id": "flash",
            "op": "flash",
            "op_version": 1,
            "enabled": True,
            "params": {
                "at": {"mark": "missing"},
                "frames": 3,
                "color": "#FFFFFF",
                "peak": 1,
                "decay": "linear",
            },
        }
    ]
    with pytest.raises(OpenEditError, match="schema"):
        parse_recipe(recipe)
