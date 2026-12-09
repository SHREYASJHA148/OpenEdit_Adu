import re
import threading
from fractions import Fraction
from pathlib import Path

from openedit.render.captions import write_ass
from openedit.render.planner import Plan
from openedit.render.runner import execute

BLACK = re.compile(r"black_start:(\d+(?:\.\d+)?)\s+black_end:(\d+(?:\.\d+)?)")
FREEZE = re.compile(r"freeze_(start|end):\s*(\d+(?:\.\d+)?)")
BOX = re.compile(r"x1:(\d+)\s+x2:(\d+)\s+y1:(\d+)\s+y2:(\d+)")


def scan(
    exe: str,
    output: Path,
    plan: Plan,
    black_seconds: float,
    freeze_seconds: float,
    *,
    cancel: threading.Event | None = None,
) -> dict[str, object]:
    black: list[tuple[Fraction, Fraction]] = []
    freeze: list[tuple[Fraction, Fraction]] = []
    frozen_at: Fraction | None = None
    duration = Fraction(plan.duration)

    def record(line: str) -> None:
        nonlocal frozen_at
        if match := BLACK.search(line):
            black.append((Fraction(match[1]), Fraction(match[2])))
        if match := FREEZE.search(line):
            time = Fraction(match[2])
            if match[1] == "start":
                frozen_at = time
            elif frozen_at is not None:
                freeze.append((frozen_at, time))
                frozen_at = None

    # Scan a proxy to keep the verification pass inexpensive.
    scale = "scale=320:320:force_original_aspect_ratio=decrease:force_divisible_by=2"
    filters = f"{scale},blackdetect=d={black_seconds},freezedetect=n=-60dB:d={freeze_seconds}"
    execute(
        [
            exe,
            "-v",
            "info",
            "-nostdin",
            "-protocol_whitelist",
            "file",
            "-i",
            str(output),
            "-an",
            "-vf",
            filters,
            "-f",
            "null",
            "-",
        ],
        timeout=120 + float(duration) * 8,
        log_line=record,
        cancel=cancel,
    )
    if frozen_at is not None:
        freeze.append((frozen_at, duration))

    fps = Fraction(plan.conform.fps)
    expected_black = sorted(
        (f.frame / fps, (f.frame + f.frames) / fps)
        for f in plan.flashes
        if f.peak > 0 and max(f.channels) > 0
    )
    unexpected = []
    threshold = Fraction(str(black_seconds))
    for start, end in black:
        position = start
        for lo, hi in expected_black:
            if hi <= position or lo >= end:
                continue
            if lo - position >= threshold:
                unexpected.append((position, lo))
            position = max(position, hi)
        if end - position >= threshold:
            unexpected.append((position, end))

    def ranges(spans: list[tuple[Fraction, Fraction]]) -> list[list[float]]:
        return [[float(a), float(b)] for a, b in spans]

    return {
        "unexpected_black": ranges(unexpected),
        "freeze": ranges(freeze),
        "thresholds": {"black_seconds": black_seconds, "freeze_seconds": freeze_seconds},
    }


def caption_safe_zone(
    exe: str, folder: Path, plan: Plan, *, cancel: threading.Event | None = None
) -> dict[str, object]:
    track = plan.captions
    if not track or not track.cues:
        return {
            "checked": 0,
            "out_of_bounds": 0,
            "invisible": 0,
            "missing_glyphs": False,
            "fallback": False,
        }
    width, height = plan.conform.width, plan.conform.height
    write_ass(folder, track, width, height, Fraction(10), measure=True)
    xmargin, ymargin = round(width * track.margin), round(height * track.margin)
    boxes = bad = 0
    missing_glyphs = fallback = False

    def record(line: str) -> None:
        nonlocal boxes, bad, missing_glyphs, fallback
        if match := BOX.search(line):
            x1, x2, y1, y2 = map(int, match.groups())
            boxes += 1
            bad += int(
                x1 < xmargin or y1 < ymargin or x2 >= width - xmargin or y2 >= height - ymargin
            )
        text = line.lower()
        missing_glyphs |= "failed to find any fallback" in text
        fallback |= "selecting one more font" in text

    try:
        execute(
            [
                exe,
                "-v",
                "verbose",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                f"color=c=black:s={width}x{height}:r=10",
                "-vf",
                "ass=filename=caption-measure.ass:fontsdir=fonts:shaping=complex,bbox=min_val=32",
                "-an",
                "-frames:v",
                str(len(track.cues)),
                "-f",
                "null",
                "-",
            ],
            timeout=120 + len(track.cues),
            log_line=record,
            cancel=cancel,
            cwd=folder,
        )
    finally:
        (folder / "caption-measure.ass").unlink(missing_ok=True)
    return {
        "checked": len(track.cues),
        "out_of_bounds": bad,
        "invisible": max(0, len(track.cues) - boxes),
        "missing_glyphs": missing_glyphs,
        "fallback": fallback,
    }
