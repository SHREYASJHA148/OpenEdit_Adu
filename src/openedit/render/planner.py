from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from openedit.errors import Exit, OpenEditError
from openedit.recipe import Captions, Recipe, Speed, digest
from openedit.render.captions import CaptionTrack, compile_captions
from openedit.render.effects import FlashEffect, ZoomEffect, effects
from openedit.timeline import compile_timeline, quantize


@dataclass(frozen=True)
class Conform:
    width: int
    height: int
    fps: str
    fit: str
    matrix: str
    transfer: str
    primaries: str
    color_range: str
    video_index: int
    audio_index: int | None
    channels: int
    audio_offset_samples: int

    def __post_init__(self) -> None:
        valid = {"bt709", "bt470bg", "smpte170m"}
        indexes = (
            (self.video_index,)
            if self.audio_index is None
            else (self.video_index, self.audio_index)
        )
        if (
            any(
                not isinstance(value, str) or value not in valid
                for value in (self.matrix, self.transfer, self.primaries)
            )
            or self.color_range not in ("tv", "pc")
            or any(type(index) is not int or not 0 <= index <= 65535 for index in indexes)
        ):
            raise OpenEditError(
                "E_PARAM_RANGE", "Invalid stream or colour metadata.", Exit.VALIDATION
            )


@dataclass(frozen=True)
class Plan:
    source_sha256: str
    probe_hash: str
    toolchain_hash: str
    profile: str
    conform: Conform
    frames: int
    samples: int
    audio_kbps: int
    duration: str
    segments: tuple[tuple[str, ...], ...]
    source_duration: str = "0"
    muted_segments: tuple[int, ...] = ()
    zooms: tuple[ZoomEffect, ...] = ()
    flashes: tuple[FlashEffect, ...] = ()
    window: tuple[int, int] | None = None
    captions: CaptionTrack | None = None
    schema: str = "openedit.render/4"
    crf: int = 18
    threads: int = 4
    gop: int = 60
    encoder_preset: str = "medium"
    h264_profile: str = "high"

    @property
    def hash(self) -> str:
        return digest(asdict(self))


def plan(
    recipe: Recipe,
    info: dict[str, Any],
    toolchain_hash: str,
    *,
    window: tuple[int, int] | None = None,
    proxy: bool = False,
    asset_root: Path | None = None,
) -> Plan:
    duration = Fraction(info["duration"])
    t = compile_timeline(recipe, duration)
    if asset_root is None and any(isinstance(s, Captions) and s.enabled for s in recipe.steps):
        raise OpenEditError(
            "E_ASSET_UNKNOWN", "The caption track needs its session assets.", Exit.VALIDATION
        )
    captions = compile_captions(asset_root, recipe, t, duration) if asset_root is not None else None
    audio = info["audio"]
    video = info["video"]
    offset = (
        Fraction(audio.get("start_time", "0")) - Fraction(video.get("start_time", "0"))
        if audio
        else Fraction(0)
    )
    if abs(offset) > 4 * 3600:
        raise OpenEditError(
            "E_RESOURCE_LIMIT", "Audio offset exceeds the duration limit.", Exit.VALIDATION
        )
    color = info["colour"]
    width, height = recipe.canvas.width, recipe.canvas.height
    if proxy and max(width, height) > 960:
        scale = Fraction(960, max(width, height))
        width, height = (max(2, round(dim * scale / 2) * 2) for dim in (width, height))
    conf = Conform(
        width,
        height,
        str(t.fps),
        recipe.canvas.fit,
        color["matrix"],
        color["transfer"],
        color["primaries"],
        color["range"],
        video["index"],
        audio["index"] if audio else None,
        audio["channels"] if audio else 0,
        quantize(offset, Fraction(48000)),
    )
    muted = {
        segment
        for step in recipe.steps
        if step.enabled and isinstance(step, Speed) and step.params.audio == "mute"
        for segment in t.operation_segments[step.id]
    }
    zooms, flashes = effects(recipe, t)
    frames = t.frames
    if window:
        if not 0 <= window[0] < window[1] <= t.frames:
            raise OpenEditError("E_PARAM_RANGE", "Invalid preview window.", Exit.VALIDATION)
        frames = window[1] - window[0]
    output_duration = frames / t.fps
    return Plan(
        recipe.source.sha256,
        digest(info),
        toolchain_hash,
        recipe.export_profile,
        conf,
        frames,
        quantize(output_duration, Fraction(48000)),
        192 if recipe.export_profile == "short_vertical" else 160,
        str(output_duration),
        tuple(tuple(map(str, (s.start, s.end, s.speed, s.tl, s.stop))) for s in t.segments),
        source_duration=str(duration),
        muted_segments=tuple(sorted(muted)),
        captions=captions,
        zooms=zooms,
        flashes=flashes,
        window=window,
        crf=24 if proxy else 18,
        encoder_preset="veryfast" if proxy else "medium",
    )
