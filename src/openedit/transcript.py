import re
import tempfile
import unicodedata
from fractions import Fraction
from pathlib import Path

from openedit.assets import MAX_ASSET_BYTES, read_asset
from openedit.errors import Exit, OpenEditError
from openedit.files import local_file, read_bytes
from openedit.recipe import MAX_SOURCE_SECONDS, canonical, decode
from openedit.session import Session
from openedit.timeline import Timeline, compile_timeline

MAX_CUES = 10000
MAX_LINE = 1000
Cue = tuple[Fraction, Fraction, str]
CLOCK = re.compile(r"(?:(\d{2,3}):)?([0-5]\d):([0-5]\d)[,.](\d{3})")


def invalid(message: str) -> OpenEditError:
    return OpenEditError("E_CAPTION_INVALID", message, Exit.VALIDATION)


def _stamp(value: str) -> Fraction:
    match = CLOCK.fullmatch(value)
    if not match:
        raise invalid("Subtitle timestamps must be fixed-point SRT or VTT times.")
    hrs, mins, secs, ms = (int(v or 0) for v in match.groups())
    return Fraction(hrs * 3600 + mins * 60 + secs) + Fraction(ms, 1000)


def _text(value: str) -> str:
    text = unicodedata.normalize("NFC", value.strip())
    if not text or len(text) > MAX_LINE or text.count("\n") > 3:
        raise invalid("Each caption must contain 1–1000 characters across at most four lines.")
    if any(unicodedata.category(c) in {"Cc", "Cs", "Cf"} and c != "\n" for c in text):
        raise invalid("Caption text contains unsupported control characters.")
    return text


def _order(cues: list[Cue]) -> list[Cue]:
    if len(cues) > MAX_CUES:
        raise invalid("Transcript has too many cues.")
    ordered = sorted(cues)
    previous = Fraction(0)
    for start, end, _ in ordered:
        if start < previous or not start < end <= MAX_SOURCE_SECONDS:
            raise invalid("Caption cues must be positive, non-overlapping and in range.")
        previous = end
    return ordered


def parse(path: Path) -> list[Cue]:
    path = local_file(path)
    if path.suffix.lower() not in {".srt", ".vtt"}:
        raise invalid("Use an SRT or WebVTT file.")
    try:
        text = read_bytes(path, MAX_ASSET_BYTES).decode("utf-8-sig")
    except UnicodeError as exc:
        raise invalid("Subtitle files must be UTF-8.") from exc
    chunks = re.split(r"\n[ \t]*\n", text.replace("\r\n", "\n").replace("\r", "\n").strip())
    if path.suffix.lower() == ".vtt":
        if not re.fullmatch(r"WEBVTT(?:[ \t].*)?", chunks[0].split("\n")[0]):
            raise invalid("WebVTT requires a WEBVTT header.")
        chunks = chunks[1:]
    cues = []
    for chunk in chunks:
        lines = chunk.split("\n")
        if path.suffix.lower() == ".vtt" and re.match(r"NOTE(?:\s|$)", lines[0]):
            continue
        if "-->" not in lines[0]:
            lines = lines[1:]
        if not lines or "-->" not in lines[0] or len(lines) < 2:
            raise invalid("A subtitle cue is missing its timing or text.")
        start, end = lines[0].split("-->", 1)
        tokens = end.split()
        if not tokens:
            raise invalid("A subtitle cue is missing its end time.")
        cues.append((_stamp(start.strip()), _stamp(tokens[0]), _text("\n".join(lines[1:]))))
    if not cues:
        raise invalid("Transcript has no cues.")
    return _order(cues)


def _serialize(cues: list[Cue]) -> dict[str, object]:
    return {
        "schema": "openedit.transcript/1",
        "timebase": "src",
        "untrusted_text": True,
        "cues": [{"start": str(start), "end": str(end), "text": text} for start, end, text in cues],
    }


def load(root: Path, asset_id: str) -> list[Cue]:
    data = decode(read_asset(root, asset_id))
    if (
        not isinstance(data, dict)
        or data.get("schema") != "openedit.transcript/1"
        or data.get("timebase") != "src"
    ):
        raise invalid("Invalid registered transcript.")
    raw = data.get("cues")
    if not isinstance(raw, list) or len(raw) > MAX_CUES:
        raise invalid("Invalid registered transcript cues.")
    cues = []
    for cue in raw:
        if not isinstance(cue, dict) or not all(
            isinstance(cue.get(k), str) for k in ("start", "end", "text")
        ):
            raise invalid("Invalid registered transcript cue.")
        if any(
            not re.fullmatch(r"[0-9]{1,24}(?:/[1-9][0-9]{0,23})?", cue[k]) for k in ("start", "end")
        ):
            raise invalid("Invalid registered transcript timing.")
        cues.append((Fraction(cue["start"]), Fraction(cue["end"]), _text(cue["text"])))
    return _order(cues)


def inspect_transcript(root: Path, asset_id: str) -> dict[str, object]:
    return {"id": asset_id, **_serialize(load(root, asset_id))}


def _retained(start: Fraction, end: Fraction, timeline: Timeline) -> Fraction:
    return sum(
        (max(Fraction(0), min(end, s.end) - max(start, s.start)) for s in timeline.segments),
        Fraction(0),
    )


def import_transcript(
    session: Session, path: Path, timebase: str, drop: bool
) -> tuple[str, list[str]]:
    from openedit.media import metadata

    head = session.validate()
    duration = Fraction(metadata(session.root, head.recipe.source)["duration"])
    timeline = compile_timeline(head.recipe, duration)
    cues = []
    skipped = 0
    for start, end, text in parse(path):
        if timebase == "src":
            if end > duration:
                raise invalid("Source-time cue exceeds the source duration.")
            if not _retained(start, end, timeline):
                if not drop:
                    raise invalid("Cue is wholly removed by the current timeline.")
                skipped += 1
                continue
            cues.append((start, end, text))
        else:
            if end > timeline.segments[-1].stop:
                raise invalid("Timeline-time cue exceeds the timeline duration.")
            for segment in timeline.segments:
                lo, hi = max(start, segment.tl), min(end, segment.stop)
                if lo < hi:
                    cues.append(
                        (
                            segment.start + (lo - segment.tl) * segment.speed,
                            segment.start + (hi - segment.tl) * segment.speed,
                            text,
                        )
                    )
    with tempfile.TemporaryDirectory(prefix="openedit-transcript-") as tmp:
        normalized = Path(tmp) / "transcript.json"
        normalized.write_bytes(canonical(_serialize(_order(cues))))
        asset = session.register_asset(
            normalized, "transcript", f"{path.name} ({timebase})", expected_head=head.head
        )
    return asset, [f"Dropped {skipped} unmapped cues."] if skipped else []
