from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from fractions import Fraction as F
from itertools import pairwise

from openedit.errors import Exit, OpenEditError
from openedit.recipe import Cut, Flash, MarkRef, Recipe, SourceRange, Speed, Trim, Zoom


def quantize(time: F, rate: F) -> int:
    """Nearest grid boundary, ties toward the following boundary."""
    return (time * rate + F(1, 2)).__floor__()


@dataclass(frozen=True)
class Segment:
    start: F
    end: F
    speed: F
    tl: F

    @property
    def stop(self) -> F:
        return self.tl + (self.end - self.start) / self.speed


@dataclass(frozen=True)
class Timeline:
    segments: tuple[Segment, ...]
    fps: F
    warnings: tuple[str, ...] = ()
    operation_segments: dict[str, tuple[int, ...]] = field(default_factory=dict)

    @property
    def frames(self) -> int:
        return quantize(self.segments[-1].stop, self.fps)

    def src_to_tl(self, t: F) -> F | None:
        for s in self.segments:
            if s.start <= t < s.end:
                return s.tl + (t - s.start) / s.speed
        return None

    def tl_to_src(self, t: F) -> F | None:
        for s in self.segments:
            if s.tl <= t < s.stop:
                return s.start + (t - s.tl) * s.speed
        return None

    def frame_source(self, index: int) -> F:
        if not 0 <= index < self.frames:
            raise IndexError(index)
        for s in self.segments:
            first = quantize(s.tl, self.fps)
            if index < quantize(s.stop, self.fps):
                # Sample at the centre of the frame's share of this retained segment.
                count = quantize(s.stop, self.fps) - first
                pos = s.start + (s.end - s.start) * F(2 * (index - first) + 1, 2 * count)
                return max(s.start, F((pos * self.fps).__floor__(), 1) / self.fps)
        raise AssertionError("unmapped frame")

    def source_frames(self, start: F, end: F) -> list[tuple[int, int]]:
        spans = []
        for s in self.segments:
            a, b = max(start, s.start), min(end, s.end)
            if a < b:
                first = quantize(s.tl + (a - s.start) / s.speed, self.fps)
                last = quantize(s.tl + (b - s.start) / s.speed, self.fps)
                if first < last:
                    spans.append((first, last))
        return spans


def compile_timeline(recipe: Recipe, duration: F) -> Timeline:
    fps = F(recipe.canvas.fps.num, recipe.canvas.fps.den)
    steps = [s for s in recipe.steps if s.enabled]
    retained = [(F(0), duration)]
    speeds = []
    cuts = []

    def bounds(r: SourceRange) -> tuple[F, F]:
        a, b = map(lambda v: F(str(v)), r.src)
        if b > duration:
            raise OpenEditError("E_PARAM_RANGE", "Range extends past the source.", Exit.VALIDATION)
        return a, b

    for step in steps:
        if isinstance(step, Trim):
            ranges = sorted(bounds(r) for r in step.params.ranges)
            union: list[tuple[F, F]] = []
            for a, b in ranges:
                if union and a <= union[-1][1]:
                    union[-1] = (union[-1][0], max(b, union[-1][1]))
                else:
                    union.append((a, b))
            intersections = []
            i = j = 0
            while i < len(retained) and j < len(union):
                a, b = retained[i]
                c, d = union[j]
                if max(a, c) < min(b, d):
                    intersections.append((max(a, c), min(b, d)))
                if b <= d:
                    i += 1
                else:
                    j += 1
            retained = intersections
        elif isinstance(step, Cut):
            a, b = bounds(step.params.range)
            cuts.append((a, b, step.id))
        elif isinstance(step, Speed):
            speeds.append((*bounds(step.params.range), F(str(step.params.factor))))
    speeds.sort()
    if any(right[0] < left[1] for left, right in pairwise(speeds)):
        raise OpenEditError("E_OP_CONFLICT", "Speed ranges overlap.", Exit.VALIDATION)
    for a, b, _ in cuts:
        retained = [
            (lo, hi) for c, d in retained for lo, hi in ((c, min(a, d)), (max(b, c), d)) if lo < hi
        ]
    segments: list[Segment] = []
    cursor = F(0)
    for a, b in retained:
        points = sorted({a, b, *(v for c, d, _ in speeds for v in (c, d) if a < v < b)})
        if len(segments) + len(points) - 1 > 4096:
            raise OpenEditError(
                "E_RESOURCE_LIMIT", "Timeline exceeds 4096 segments.", Exit.VALIDATION
            )
        for lo, hi in pairwise(points):
            factor = next((r for c, d, r in speeds if c <= lo < d), F(1))
            s = Segment(lo, hi, factor, cursor)
            segments.append(s)
            cursor = s.stop
    if not quantize(cursor, fps):
        raise OpenEditError("E_PARAM_RANGE", "The result contains zero frames.", Exit.VALIDATION)
    t = Timeline(tuple(segments), fps)
    marks = {m.id: F(str(m.time.src)) for m in recipe.marks}

    def check_point(point: F, step_id: str) -> None:
        if t.src_to_tl(point) is None:
            removed = next(
                (name for a, b, name in cuts if a <= point < b),
                next(
                    (
                        s.id
                        for s in steps
                        if isinstance(s, Trim)
                        and not any(a <= point < b for a, b in map(bounds, s.params.ranges))
                    ),
                    None,
                ),
            )
            raise OpenEditError(
                "E_TIME_ORPHANED",
                "Source anchor has no retained frame.",
                Exit.VALIDATION,
                details={"step_id": step_id, "removed_by": removed},
            )

    for name, point in marks.items():
        check_point(point, name)
    warnings = []
    for step in steps:
        if isinstance(step, Flash):
            anchor = step.params.at
            check_point(
                marks[anchor.mark] if isinstance(anchor, MarkRef) else F(str(anchor.src)), step.id
            )
        elif isinstance(step, Zoom):
            a, b = bounds(step.params.range)
            visible = sum((max(F(0), min(b, y) - max(a, x)) for x, y in retained), F(0))
            if not visible:
                check_point(a, step.id)
            if visible < b - a:
                warnings.append(f"Range clipped for {step.id}.")
    starts = [segment.start for segment in segments]
    ends = [segment.end for segment in segments]
    index: dict[str, tuple[int, ...]] = {}
    for step in steps:
        spans = []
        if isinstance(step, Trim):
            spans = [bounds(r) for r in step.params.ranges]
        elif isinstance(step, (Speed, Cut, Zoom)):
            spans = [bounds(step.params.range)]
        elif isinstance(step, Flash):
            anchor = step.params.at
            point = marks[anchor.mark] if isinstance(anchor, MarkRef) else F(str(anchor.src))
            index[step.id] = (bisect_right(ends, point),)
            continue
        else:
            # Caption cue spans resolve from the transcript asset in Stage 6.
            continue
        index[step.id] = tuple(
            sorted(
                {i for a, b in spans for i in range(bisect_right(ends, a), bisect_left(starts, b))}
            )
        )
    return Timeline(t.segments, fps, tuple(warnings), index)
