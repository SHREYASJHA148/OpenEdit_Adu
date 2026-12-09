from dataclasses import dataclass
from fractions import Fraction
from math import prod

from openedit.errors import Exit, OpenEditError
from openedit.recipe import Flash, MarkRef, Recipe, Zoom
from openedit.timeline import Timeline, quantize


@dataclass(frozen=True)
class ZoomEffect:
    spans: tuple[tuple[int, int, float, float], ...]
    start: float
    end: float
    ease: str
    x: float
    y: float


@dataclass(frozen=True)
class FlashEffect:
    frame: int
    frames: int
    channels: tuple[int, ...]
    peak: float


def effects(
    recipe: Recipe, timeline: Timeline
) -> tuple[tuple[ZoomEffect, ...], tuple[FlashEffect, ...]]:
    zooms, flashes = [], []
    marks = {m.id: m.time.src for m in recipe.marks}
    for step in recipe.steps:
        if not step.enabled:
            continue
        if isinstance(step, Zoom):
            p = step.params
            start, end = (Fraction(str(value)) for value in p.range.src)
            spans = []
            for segment in timeline.segments:
                first, last = max(start, segment.start), min(end, segment.end)
                if first >= last:
                    continue
                tl_first = segment.tl + (first - segment.start) / segment.speed
                tl_last = segment.tl + (last - segment.start) / segment.speed
                lo, hi = quantize(tl_first, timeline.fps), quantize(tl_last, timeline.fps)
                if hi > lo:
                    # Progress is source-anchored and continuous across a speed change.
                    slope = segment.speed / timeline.fps / (end - start)
                    origin = (
                        segment.start + (lo / timeline.fps - segment.tl) * segment.speed - start
                    ) / (end - start)
                    spans.append((lo, hi, float(origin), float(slope)))
            zooms.append(ZoomEffect(tuple(spans), p.from_, p.to, p.ease, p.anchor.x, p.anchor.y))
        elif isinstance(step, Flash):
            flash = step.params
            point = marks[flash.at.mark] if isinstance(flash.at, MarkRef) else flash.at.src
            tl = timeline.src_to_tl(Fraction(str(point)))
            if tl is not None:
                frame = min(timeline.frames - 1, quantize(tl, timeline.fps))
                flashes.append(
                    FlashEffect(
                        frame, flash.frames, tuple(bytes.fromhex(flash.color[1:])), flash.peak
                    )
                )
    if sum(len(z.spans) for z in zooms) + len(flashes) > 256:
        raise OpenEditError("E_RESOURCE_LIMIT", "Effect graph exceeds 256 spans.", Exit.VALIDATION)
    boundaries = {lo for zoom in zooms for lo, _, _, _ in zoom.spans}
    for frame in boundaries:
        active = [
            max(z.start, z.end) for z in zooms if any(lo <= frame < hi for lo, hi, _, _ in z.spans)
        ]
        if prod(active) > 4:
            raise OpenEditError(
                "E_OP_CONFLICT", "Overlapping zooms may exceed 4x.", Exit.VALIDATION
            )
    return tuple(zooms), tuple(flashes)


def _scale(zoom: ZoomEffect) -> str:
    result = "1"
    for lo, hi, origin, slope in reversed(zoom.spans):
        progress = f"clip({origin}+{slope}*(on-{lo}),0,1)"
        if zoom.ease == "in_out_cubic":
            value = "if(lt(ld(9),0.5),4*ld(9)^3,1-(-2*ld(9)+2)^3/2)"
        elif zoom.ease == "out_expo":
            value = "if(gte(ld(9),1),1,1-2^(-10*ld(9)))"
        else:
            value = "ld(9)"
        scale = f"st(9,{progress});{zoom.start}+({zoom.end}-{zoom.start})*{value}"
        result = f"if(between(on,{lo},{hi - 1}),({scale}),{result})"
    return result


def zoom_filter(zooms: tuple[ZoomEffect, ...], w: int, h: int, fps: str) -> str:
    scales = [_scale(z) for z in zooms]
    total = "*".join(f"({scale})" for scale in scales)
    axes = []
    for axis, size in (("x", w), ("y", h)):
        expr = ["st(0,1)", "st(1,0)"]
        for z, scale in zip(zooms, scales, strict=True):
            anchor = z.x if axis == "x" else z.y
            expr += [
                f"st(2,{scale})",
                f"st(1,ld(1)+{anchor}*(1-1/ld(2))/ld(0))",
                "st(0,ld(0)*ld(2))",
            ]
        expr.append(f"ld(1)*{size}")
        axes.append(f"{axis}='{';'.join(expr)}'")
    return f"zoompan=z='{total}':{':'.join(axes)}:d=1:s={w}x{h}:fps={fps}"


def flash_filter(flashes: tuple[FlashEffect, ...]) -> str:
    expressions = []
    for index, channel in enumerate("rgb"):
        values = ["0"]
        for flash in flashes:
            value = flash.channels[index] * flash.peak / 255
            values.append(
                f"if(between(N,{flash.frame},{flash.frame + flash.frames - 1}),"
                f"{value}*(1-(N-{flash.frame})/{flash.frames}),0)"
            )
        weight = values[0]
        for value_expr in values[1:]:
            weight = f"max({weight},{value_expr})"
        expressions.append(f"{channel}='{channel}(X,Y)+(255-{channel}(X,Y))*{weight}'")
    return (
        "scale=in_color_matrix=bt709:in_range=tv:out_range=pc,format=gbrp,geq="
        + ":".join(expressions)
        + ",scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    )
