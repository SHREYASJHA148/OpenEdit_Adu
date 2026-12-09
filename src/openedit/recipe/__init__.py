import hashlib
import json
import math
import re
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator

from openedit.errors import Exit, OpenEditError

MAX_RECIPE_BYTES = 2 * 1024 * 1024
MAX_SOURCE_SECONDS = 4 * 3600
MAX_STEPS = 512

Id = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Seconds = Annotated[float, Field(ge=0, le=MAX_SOURCE_SECONDS, allow_inf_nan=False)]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
ZoomScale = Annotated[float, Field(ge=1, le=4, allow_inf_nan=False)]
Profile = Literal["short_vertical", "landscape_web"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Source(Model):
    path: Annotated[str, Field(min_length=1, max_length=4096)]
    sha256: Digest
    probe_hash: Digest | None = None

    @model_validator(mode="after")
    def validate_path(self) -> Self:
        if any(ord(c) < 32 for c in self.path):
            raise ValueError("Source path contains a control character")
        return self


class Fps(Model):
    num: Annotated[int, Field(ge=1, le=120_000)]
    den: Annotated[int, Field(ge=1, le=1001)]

    @model_validator(mode="after")
    def validate_rate(self) -> Self:
        if not self.den <= self.num <= 120 * self.den:
            raise ValueError("FPS must be between 1 and 120")
        return self


class Canvas(Model):
    width: Annotated[int, Field(ge=2, le=4096, multiple_of=2)]
    height: Annotated[int, Field(ge=2, le=4096, multiple_of=2)]
    fps: Fps
    fit: Literal["cover", "contain"]


class SourceTime(Model):
    src: Seconds


class MarkRef(Model):
    mark: Id


class SourceRange(Model):
    src: Annotated[list[Seconds], Field(min_length=2, max_length=2)]

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if self.src[0] >= self.src[1]:
            raise ValueError("Source interval must have positive length")
        return self


class Mark(Model):
    id: Id
    time: SourceTime
    label: Annotated[str, Field(max_length=256)] = ""


def _version_integer(value: Any) -> int:
    if type(value) is not int:
        raise ValueError("Operation version must be an integer")
    return value


class StepFields(Model):
    id: Id
    op_version: Annotated[Literal[1], BeforeValidator(_version_integer)]
    enabled: bool


class TrimParams(Model):
    ranges: Annotated[list[SourceRange], Field(min_length=1, max_length=512)]


class Trim(StepFields):
    op: Literal["trim"]
    params: TrimParams


class CutParams(Model):
    range: SourceRange
    force: bool = False


class Cut(StepFields):
    op: Literal["cut"]
    params: CutParams


class SpeedParams(Model):
    range: SourceRange
    factor: Annotated[float, Field(ge=0.5, le=2, allow_inf_nan=False)]
    audio: Literal["preserve", "mute"]
    frames: Literal["duplicate"]


class Speed(StepFields):
    op: Literal["speed"]
    params: SpeedParams


class Anchor(Model):
    x: Unit
    y: Unit


class ZoomParams(Model):
    range: SourceRange
    from_: ZoomScale = Field(alias="from")
    to: ZoomScale
    ease: Literal["linear", "in_out_cubic", "out_expo"]
    anchor: Anchor


class Zoom(StepFields):
    op: Literal["zoom"]
    params: ZoomParams


class FlashParams(Model):
    at: SourceTime | MarkRef
    frames: Annotated[int, Field(ge=1, le=120)]
    color: Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
    peak: Unit
    decay: Literal["linear"]


class Flash(StepFields):
    op: Literal["flash"]
    params: FlashParams


class CaptionParams(Model):
    transcript: Annotated[str, Field(pattern=r"^transcript-[0-9a-f]{64}$")]
    font: Annotated[str, Field(pattern=r"^font-[0-9a-f]{64}$")] | None = None
    position: Anchor
    safe_margin: Annotated[float, Field(ge=0.02, le=0.25, allow_inf_nan=False)] = 0.05
    drop_unmapped: bool = False


class Captions(StepFields):
    op: Literal["captions"]
    params: CaptionParams


_OPERATIONS = (Trim, Cut, Speed, Zoom, Flash, Captions)
OPERATION_PARAMS: dict[str, type[BaseModel]] = {
    "trim": TrimParams,
    "cut": CutParams,
    "speed": SpeedParams,
    "zoom": ZoomParams,
    "flash": FlashParams,
    "captions": CaptionParams,
}
Step = Annotated[Trim | Cut | Speed | Zoom | Flash | Captions, Field(discriminator="op")]


class Recipe(Model):
    schema_id: Literal["openedit.recipe/1"] = Field(alias="schema")
    source: Source
    canvas: Canvas
    export_profile: Profile
    marks: Annotated[list[Mark], Field(max_length=MAX_STEPS)]
    steps: Annotated[list[Step], Field(max_length=MAX_STEPS)]

    @model_validator(mode="after")
    def validate_references(self) -> Self:
        step_ids = {step.id for step in self.steps}
        marks = {mark.id for mark in self.marks}
        if len(step_ids) != len(self.steps) or len(marks) != len(self.marks) or step_ids & marks:
            raise ValueError("Step and mark identifiers must be unique")
        for step in self.steps:
            if isinstance(step, Flash) and isinstance(step.params.at, MarkRef):
                if step.params.at.mark not in marks:
                    raise ValueError("Flash references an unknown mark")
        return self


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError("Non-finite JSON constant")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def decode(content: bytes) -> Any:
    try:
        return json.loads(
            content.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except (ValueError, RecursionError) as exc:
        raise OpenEditError("E_SCHEMA", "Invalid JSON.", Exit.VALIDATION) from exc


def _normalize(value: Any) -> Any:
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    return value


def canonical(value: Any) -> bytes:
    return json.dumps(
        _normalize(value), sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def parse_recipe(value: Any) -> Recipe:
    try:
        return Recipe.model_validate(value)
    except ValidationError as exc:
        # Unknown keys can contain arbitrary text. Only known, bounded field names are emitted.
        details = [
            {
                "field": ".".join(
                    str(part)
                    if isinstance(part, int) or re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", part)
                    else "?"
                    for part in item["loc"]
                ),
                "type": item["type"],
            }
            for item in exc.errors(include_url=False, include_context=False, include_input=False)[
                :20
            ]
        ]
        raise OpenEditError(
            "E_SCHEMA",
            "Recipe does not match its schema.",
            Exit.VALIDATION,
            details={"issues": details},
        ) from exc


def recipe_json(recipe: Recipe) -> dict[str, Any]:
    return recipe.model_dump(mode="json", by_alias=True)
