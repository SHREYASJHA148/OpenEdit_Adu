import hashlib
import math
import platform
import tempfile
import threading
from collections.abc import Callable
from dataclasses import asdict
from fractions import Fraction
from importlib.metadata import version
from pathlib import Path
from typing import Any
from uuid import uuid4

from openedit.diagnostics.doctor import inspect
from openedit.errors import Exit, OpenEditError
from openedit.files import atomic_write, protected, source_hash
from openedit.media import metadata, probe, verified_source
from openedit.recipe import Canvas, Profile, canonical, digest, recipe_json
from openedit.render.captions import clean, prepare
from openedit.render.graph import arguments
from openedit.render.planner import Plan, plan
from openedit.render.qa import caption_safe_zone, scan
from openedit.render.runner import check_size, execute, output_budget
from openedit.session import Head, Session
from openedit.session.store import ExportRecord


def verify(info: dict[str, Any], p: Plan) -> None:
    v, a = info["video"], info["audio"]
    c = p.conform
    expected_duration = Fraction(p.duration)
    fps = Fraction(c.fps)
    try:
        actual_fps = Fraction(v["avg_frame_rate"])
    except (KeyError, ValueError, ZeroDivisionError):
        actual_fps = Fraction(0)
    checks = {
        "container": "mp4" in info["format"].split(","),
        "video_codec": v.get("codec_name") == "h264",
        "video_profile": v.get("profile", "").lower() == p.h264_profile,
        "pixel_format": v.get("pix_fmt") == "yuv420p",
        "canvas": info["display_size"] == [c.width, c.height] and info["rotation"] == 0,
        "frame_rate": actual_fps == fps,
        "frame_count": int(v.get("nb_frames", 0)) == p.frames,
        "colour": v.get("color_range") == "tv"
        and all(
            v.get(key) == "bt709" for key in ("color_space", "color_transfer", "color_primaries")
        ),
        "audio_codec": bool(a and a.get("codec_name") == "aac"),
        "audio_format": bool(a and a.get("channels") == 2 and a.get("sample_rate") == "48000"),
        "video_duration": abs(Fraction(info["duration"]) - expected_duration) <= 1 / fps,
        "audio_duration": bool(
            a
            and a.get("duration")
            and abs(Fraction(a["duration"]) - expected_duration) <= Fraction(1024, 48000)
        ),
        "av_start": bool(
            a
            and abs(Fraction(a.get("start_time", "0")) - Fraction(v.get("start_time", "0")))
            <= Fraction(1024, 48000)
        ),
    }
    failures = [name for name, ok in checks.items() if not ok]
    if failures:
        raise OpenEditError(
            "E_QA_FAILED",
            "Output streams differ from the render plan.",
            Exit.QA,
            details={"failed": failures, "video": v, "audio": a},
        )


def export(
    session: Session,
    *,
    strict: bool = False,
    profile: Profile | None = None,
    black_seconds: float = 0.5,
    freeze_seconds: float = 2,
    progress: Callable[[int], None] | None = None,
    cancel: threading.Event | None = None,
) -> tuple[dict[str, Any], Head]:
    head = session.validate()
    for threshold in (black_seconds, freeze_seconds):
        if not math.isfinite(threshold) or not 0.05 <= threshold <= 60:
            raise OpenEditError(
                "E_PARAM_RANGE",
                "QA thresholds must be between 0.05 and 60 seconds.",
                Exit.VALIDATION,
            )
    recipe = head.recipe
    if profile:
        width, height = (1080, 1920) if profile == "short_vertical" else (1920, 1080)
        canvas = Canvas(width=width, height=height, fit=recipe.canvas.fit, fps=recipe.canvas.fps)
        recipe = recipe.model_copy(update={"canvas": canvas, "export_profile": profile})
    original = verified_source(session.root, head.recipe.source)
    info = metadata(session.root, head.recipe.source)
    tools = inspect()
    package_dir = Path(__file__).resolve().parents[1]
    lockfile = package_dir / "dependencies.lock"
    if not lockfile.exists():
        lockfile = package_dir.parent.parent / "uv.lock"  # editable checkout
    lock = {
        "dependency_lock_sha256": hashlib.sha256(lockfile.read_bytes()).hexdigest(),
        "tools": tools.versions,
        "configuration": tools.configuration,
        "python": platform.python_version(),
        "packages": {
            name: version(name)
            for name in ("openedit", "pydantic", "pydantic-core", "portalocker", "fonttools")
        },
        "renderer_version": 1,
        "recipe_schema": head.recipe.schema_id,
        "operation_versions": {s.op: s.op_version for s in head.recipe.steps if s.enabled},
    }
    p = plan(recipe, info, digest(lock), asset_root=session.root)
    identifier = uuid4().hex
    root = protected(session.root, "exports")
    with tempfile.TemporaryDirectory(prefix=".pending-", dir=root) as tmp:
        staged = Path(tmp) / "export"
        staged.mkdir()
        output = staged / "final.mp4"
        budget = output_budget(root)
        if p.captions:
            prepare(
                staged,
                session.root,
                p.captions,
                p.conform.width,
                p.conform.height,
                Fraction(p.conform.fps),
            )
        argv = arguments(tools.ffmpeg, original, p, output)
        argv[-1:-1] = ["-fs", str(budget)]
        execute(
            argv,
            timeout=120 + float(Fraction(p.duration)) * 30,
            progress=progress,
            cancel=cancel,
            cwd=staged,
        )
        output.with_suffix(".filtergraph").unlink(missing_ok=True)
        check_size(output, budget)
        checksum = source_hash(output)
        result_info = probe(output, checksum, delivery=True)
        failures = []
        try:
            verify(result_info, p)
        except OpenEditError as exc:
            failures.extend(exc.details["failed"])
        scan_result = scan(tools.ffmpeg, output, p, black_seconds, freeze_seconds, cancel=cancel)
        caption_result = caption_safe_zone(tools.ffmpeg, staged, p, cancel=cancel)
        verified_source(session.root, head.recipe.source)
        if p.captions:
            clean(staged)
        for failure, name in (
            (scan_result["unexpected_black"], "black_frames"),
            (scan_result["freeze"], "frozen_frames"),
            (caption_result["out_of_bounds"], "caption_safe_zone"),
            (caption_result["invisible"], "caption_visibility"),
            (caption_result["missing_glyphs"], "caption_glyphs"),
        ):
            if failure:
                failures.append(name)
        qa = {"failed": failures, "visual": scan_result, "captions": caption_result}
        if strict and failures:
            raise OpenEditError(
                "E_QA_FAILED", "The output did not pass release QA.", Exit.QA, details=qa
            )
        warnings = list(p.captions.warnings) if p.captions else []
        if caption_result["fallback"]:
            warnings.append("Libass used font fallback.")
        warnings.extend(f"QA failed: {name}." for name in failures)
        manifest = {
            "revision": head.head,
            "recipe_hash": head.hash,
            "plan_hash": p.hash,
            "source_sha256": p.source_sha256,
            "output_sha256": checksum,
            "conform_hash": digest(asdict(p.conform)),
            "qa": "failed" if failures else "passed",
            "qa_results": qa,
            "plan": asdict(p),
        }
        files = {
            "manifest.json": manifest,
            "edit.lock.json": {
                **lock,
                "plan_hash": p.hash,
                "source_sha256": p.source_sha256,
                "recipe_hash": head.hash,
                "settings": asdict(p),
            },
            "edit.json": recipe_json(head.recipe),
        }
        manifest["lock_sha256"] = digest(files["edit.lock.json"])
        for name, data in files.items():
            atomic_write(staged / name, canonical(data))
        artifacts = [
            {"kind": "video", "path": f"exports/{identifier}/final.mp4", "sha256": checksum}
        ]
        artifacts.extend(
            {
                "kind": {
                    "manifest.json": "manifest",
                    "edit.lock.json": "lock",
                    "edit.json": "recipe",
                }[name],
                "path": f"exports/{identifier}/{name}",
                "sha256": digest(data),
            }
            for name, data in files.items()
        )
        if cancel and cancel.is_set():
            raise KeyboardInterrupt
        session.publish_export(
            staged, ExportRecord(id=identifier, revision=head.head, manifest_hash=digest(manifest))
        )
    return {
        "export_id": identifier,
        "plan_hash": p.hash,
        "frames": p.frames,
        "warnings": warnings,
        "qa": "failed" if failures else "passed",
        "artifacts": artifacts,
    }, head
