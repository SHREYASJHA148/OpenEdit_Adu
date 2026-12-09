import os
import re
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from openedit.diagnostics.doctor import inspect
from openedit.errors import Exit, OpenEditError
from openedit.files import atomic_write, protected, source_hash, sync_directory
from openedit.media import metadata, probe, verified_source
from openedit.recipe import Cut, Flash, Speed, Trim, Zoom, canonical, digest, recipe_json
from openedit.render.captions import clean, prepare
from openedit.render.export import verify
from openedit.render.graph import arguments
from openedit.render.planner import plan
from openedit.render.runner import check_size, execute, output_budget
from openedit.session import Head, Session
from openedit.session.store import StagedEdit
from openedit.timeline import Timeline, compile_timeline, quantize


def _window(
    timeline: Timeline, staged: StagedEdit, explicit: str | None, full: bool
) -> tuple[int, int]:
    if explicit:
        try:
            parts = explicit.split(":")
            if len(parts) != 2 or any(
                not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,9}|/[1-9][0-9]{0,8})?", part)
                for part in parts
            ):
                raise ValueError
            start, end = map(Fraction, parts)
            if not 0 <= start < end <= timeline.frames / timeline.fps:
                raise ValueError
            frames = quantize(start, timeline.fps), quantize(end, timeline.fps)
            if frames[0] >= frames[1]:
                raise ValueError
            return frames
        except (ValueError, ZeroDivisionError) as exc:
            raise OpenEditError(
                "E_PARAM_RANGE", "Use a timeline window a:b within the video.", Exit.VALIDATION
            ) from exc
    if full:
        return 0, timeline.frames
    step = staged.recipe.steps[-1]
    spans = []
    if isinstance(step, (Zoom, Speed)):
        spans = timeline.source_frames(*(Fraction(str(v)) for v in step.params.range.src))
    elif isinstance(step, Trim):
        for interval in step.params.ranges:
            spans.extend(timeline.source_frames(*(Fraction(str(v)) for v in interval.src)))
    elif isinstance(step, Cut):
        point = Fraction(str(step.params.range.src[1]))
        next_time = next(
            (s.tl for s in timeline.segments if s.start >= point), timeline.segments[-1].stop
        )
        frame = quantize(next_time, timeline.fps)
        spans = [(frame, frame + 1)]
    elif isinstance(step, Flash):
        from openedit.render.effects import effects

        _, flashes = effects(staged.recipe, timeline)
        if flashes:
            f = flashes[-1]
            spans = [(f.frame, f.frame + f.frames)]
    pad = quantize(Fraction(1), timeline.fps)
    return (
        (
            max(0, min(lo for lo, _ in spans) - pad),
            min(timeline.frames, max(hi for _, hi in spans) + pad),
        )
        if spans
        else (0, timeline.frames)
    )


def _open_file(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(
            ["open" if sys.platform == "darwin" else "xdg-open", str(path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def preview(
    session: Session, *, window: str | None = None, full: bool = False, open_file: bool = False
) -> tuple[dict[str, Any], Head]:
    started = monotonic()
    staged, head = session.preview_candidate()
    original = verified_source(session.root, staged.recipe.source)
    info = metadata(session.root, staged.recipe.source)
    timeline = compile_timeline(staged.recipe, Fraction(info["duration"]))
    span = _window(timeline, staged, window, full)
    tools = inspect()
    p = plan(
        staged.recipe,
        info,
        digest({"tools": tools.versions, "configuration": tools.configuration}),
        window=span,
        proxy=True,
        asset_root=session.root,
    )
    root = protected(session.root, "previews")
    identifier = uuid4().hex
    destination = protected(root, identifier)
    with tempfile.TemporaryDirectory(prefix=".pending-", dir=root) as temp:
        folder = Path(temp) / "preview"
        folder.mkdir()
        video = folder / "preview.mp4"
        if p.captions:
            prepare(
                folder,
                session.root,
                p.captions,
                p.conform.width,
                p.conform.height,
                Fraction(p.conform.fps),
            )
        budget = output_budget(root)
        argv = arguments(tools.ffmpeg, original, p, video)
        argv[-1:-1] = ["-fs", str(budget)]
        execute(
            argv,
            timeout=120 + float(Fraction(p.duration)) * 30,
            cwd=folder,
        )
        check_size(video, budget)
        if p.captions:
            clean(folder)
        elapsed = monotonic() - started
        thumb_scale = "min(1,240/max(iw,ih))"
        thumb = (
            f"scale=w='max(2,trunc(iw*{thumb_scale}/2)*2)':h='max(2,trunc(ih*{thumb_scale}/2)*2)'"
        )
        count = min(6, p.frames)
        picks = [round(i * (p.frames - 1) / max(1, count - 1)) for i in range(count)]
        select = "+".join(f"eq(n,{index})" for index in picks)
        execute(
            [
                tools.ffmpeg,
                "-v",
                "error",
                "-nostdin",
                "-n",
                "-i",
                str(video),
                "-vf",
                f"select='{select}',{thumb},tile=3x2:nb_frames={count}",
                "-frames:v",
                "1",
                "-threads:v",
                "1",
                str(folder / "contact.png"),
            ],
            timeout=60,
        )
        checksum = source_hash(video)
        verify(probe(video, checksum, delivery=True), p)
        verified_source(session.root, staged.recipe.source)
        metrics: dict[str, Any] = {
            "attempt": identifier,
            "staged_id": staged.id,
            "head_revision": head.head,
            "recipe_hash": digest(recipe_json(staged.recipe)),
            "plan_hash": p.hash,
            "window_frames": span,
            "window_tl": [str(i / timeline.fps) for i in span],
            "frames": p.frames,
            "fps": p.conform.fps,
            "warnings": list(timeline.warnings) + list(p.captions.warnings if p.captions else ()),
            "operation_segments": timeline.operation_segments,
            "time_seconds": {"through_video": elapsed, "total": monotonic() - started},
        }
        atomic_write(folder / "metrics.json", canonical(metrics))
        video.with_suffix(".filtergraph").unlink(missing_ok=True)
        artifact_names = {
            "preview": "preview.mp4",
            "contact_sheet": "contact.png",
            "metrics": "metrics.json",
        }
        artifacts = [
            {
                "kind": kind,
                "path": f"previews/{identifier}/{name}",
                "sha256": source_hash(folder / name),
            }
            for kind, name in artifact_names.items()
        ]
        folder.rename(destination)
        sync_directory(root)
    if open_file:
        try:
            _open_file(destination / "preview.mp4")
        except OSError:
            metrics["warnings"].append("The default video player could not be started.")
    return {**metrics, "artifacts": artifacts}, head
