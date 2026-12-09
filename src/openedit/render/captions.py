import re
import sys
import unicodedata
from dataclasses import dataclass
from fractions import Fraction
from io import BytesIO
from pathlib import Path

from fontTools.ttLib import TTFont, TTLibError  # type: ignore[import-untyped]

from openedit.assets import MAX_ASSET_BYTES, read_asset
from openedit.errors import Exit, OpenEditError
from openedit.files import read_bytes
from openedit.recipe import Captions, Recipe
from openedit.timeline import Timeline
from openedit.transcript import invalid, load


@dataclass(frozen=True)
class CaptionTrack:
    cues: tuple[tuple[int, int, str], ...]
    font_id: str | None
    family: str
    position: tuple[float, float]
    margin: float
    warnings: tuple[str, ...]


def family_name(source: Path | bytes, text: str = "") -> str:
    try:
        data = read_bytes(source, MAX_ASSET_BYTES) if isinstance(source, Path) else source
        with TTFont(BytesIO(data), fontNumber=0) as font:
            family = font["name"].getBestFamilyName()
            coverage = font.getBestCmap() or {}
            if not isinstance(family, str) or not re.fullmatch(r"[\w .-]{1,100}", family):
                raise invalid("The font has an unsupported family name.")
            if any(ord(c) not in coverage for c in text if not c.isspace()):
                raise invalid("The registered font is missing required caption glyphs.")
            return family
    except (TTLibError, OSError, IndexError, KeyError, ValueError) as exc:
        raise invalid("The font could not be read.") from exc


def _escape(text: str) -> str:
    return text.translate(str.maketrans("\\{}", "/[]")).replace("\n", r"\N")


def compile_captions(
    root: Path, recipe: Recipe, t: Timeline, source_duration: Fraction
) -> CaptionTrack | None:
    tracks = [s for s in recipe.steps if s.enabled and isinstance(s, Captions)]
    if not tracks:
        return None
    if len(tracks) > 1:
        raise OpenEditError(
            "E_OP_CONFLICT", "Release A uses one active caption track.", Exit.VALIDATION
        )
    if t.fps > 100:
        raise invalid("Caption timing is supported at up to 100 fps.")
    p = tracks[0].params
    if not all(p.safe_margin < coord < 1 - p.safe_margin for coord in (p.position.x, p.position.y)):
        raise invalid("The caption anchor lies outside the safe zone.")
    retained: list[tuple[int, int, str]] = []
    dropped = 0
    warnings = []
    for start, end, text in load(root, p.transcript):
        if end > source_duration:
            raise invalid("A transcript cue exceeds the source duration.")
        spans = t.source_frames(start, end)
        if not spans:
            if not p.drop_unmapped:
                raise invalid(
                    "A caption has no retained output frames. Enable drop_unmapped to omit it."
                )
            dropped += 1
        for lo, hi in spans:
            if retained and retained[-1][1] == lo and retained[-1][2] == text:
                retained[-1] = (retained[-1][0], hi, text)
            else:
                retained.append((lo, hi, text))
    # Release A has visual shaping fixtures for Latin only. Refuse text from
    # scripts without a visual acceptance fixture instead of risking bad shaping.
    for _, _, text in retained:
        if any(
            unicodedata.category(c).startswith("L")
            and not unicodedata.name(c, "").startswith("LATIN ")
            for c in text
        ):
            raise OpenEditError(
                "E_CAPABILITY_MISSING",
                "This build verifies Latin-script captions.",
                Exit.ENVIRONMENT,
            )
    printable = "".join(_escape(text).replace(r"\N", "") for _, _, text in retained)
    family = (
        family_name(read_asset(root, p.font), printable)
        if p.font
        else ("Arial" if sys.platform in {"win32", "darwin"} else "DejaVu Sans")
    )
    if not p.font:
        warnings.append(f"System font {family} requested. Libass may use system fallback.")
    if dropped:
        warnings.append(f"Dropped {dropped} unmapped caption cues.")
    return CaptionTrack(
        tuple(retained),
        p.font,
        family,
        (p.position.x, p.position.y),
        p.safe_margin,
        tuple(warnings),
    )


def _ass_time(time: Fraction) -> str:
    cs = (time * 100).__floor__()
    secs, cs = divmod(cs, 100)
    mins, secs = divmod(secs, 60)
    hours, mins = divmod(mins, 60)
    return f"{hours}:{mins:02}:{secs:02}.{cs:02}"


def write_ass(
    folder: Path,
    track: CaptionTrack,
    width: int,
    height: int,
    fps: Fraction,
    *,
    measure: bool = False,
) -> Path:
    x, y = (round(v * size) for v, size in zip(track.position, (width, height), strict=True))
    size = max(8, round(min(width, height) * 0.055))
    margin = max(1, round(track.margin * width))
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\n"
        "WrapStyle: 0\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{track.family},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,"
        f"&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,{margin},{margin},0,1\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    for i, (lo, hi, text) in enumerate(track.cues):
        start, end = (Fraction(i, 10), Fraction(i + 1, 10)) if measure else (lo / fps, hi / fps)
        # ASS timestamps have centisecond precision. Centisecond flooring makes
        # a boundary active on its intended frame for frame intervals >= 10 ms.
        formatting = "{" + rf"\pos({x},{y})" + "}"
        lines.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,"
            f"{formatting}{_escape(text)}"
        )
    path = folder / ("caption-measure.ass" if measure else "captions.ass")
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return path


def prepare(
    folder: Path, root: Path, track: CaptionTrack, width: int, height: int, fps: Fraction
) -> None:
    fonts = folder / "fonts"
    fonts.mkdir()
    if track.font_id:
        (fonts / "registered.ttf").write_bytes(read_asset(root, track.font_id))
    write_ass(folder, track, width, height, fps)


def clean(folder: Path) -> None:
    (folder / "captions.ass").unlink()
    fonts = folder / "fonts"
    (fonts / "registered.ttf").unlink(missing_ok=True)
    fonts.rmdir()
