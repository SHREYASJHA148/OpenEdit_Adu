import argparse
import json
import sys
from collections.abc import Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any, NoReturn
from uuid import uuid4

from openedit.diagnostics.doctor import doctor
from openedit.errors import Exit, OpenEditError
from openedit.media import metadata
from openedit.recipe import MAX_RECIPE_BYTES, OPERATION_PARAMS, Recipe, decode, recipe_json
from openedit.session import Head, Session
from openedit.timeline import compile_timeline


class HelpRequested(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise OpenEditError(
            "E_USAGE", "Invalid arguments.", Exit.USAGE, hint="Run openedit --help for usage."
        )

    def print_help(self, file: Any = None) -> None:
        raise HelpRequested(self.format_help())


def _parser() -> Parser:
    parser = Parser(
        prog="openedit", description="Local-first video editing engine", allow_abbrev=False
    )
    parser.add_argument("--json", action="store_true", help="Emit a machine-readable envelope.")
    parser.add_argument("--verbose", action="store_true", help="Emit a JSON event on stderr.")
    parser.add_argument(
        "--session",
        type=Path,
        default=Path(".openedit"),
        help="Workspace directory (default .openedit).",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Check local FFmpeg and ffprobe capabilities.")
    schema = commands.add_parser("schema", help="Emit recipe or operation parameter JSON Schema.")
    schema.add_argument("--op", choices=sorted(OPERATION_PARAMS))
    initialize = commands.add_parser("init", help="Create a session and fingerprint its source.")
    initialize.add_argument("source", type=Path)
    initialize.add_argument("--copy", action="store_true", help="Store a verified source copy.")
    initialize.add_argument("--canvas", help="Provide a JSON canvas object.")
    initialize.add_argument(
        "--profile", choices=["short_vertical", "landscape_web"], default="short_vertical"
    )
    analyze = commands.add_parser("analyze", help="Inspect source analysis.")
    analyze.add_subparsers(dest="action", required=True).add_parser("probe")
    commands.add_parser("show", help="Inspect the committed recipe and workspace state.")
    step = commands.add_parser("step", help="Create an edit candidate.")
    step_actions = step.add_subparsers(dest="action", required=True)
    stage = step_actions.add_parser("stage")
    step_actions.add_parser("list")
    for action in ("show", "toggle", "remove", "update"):
        sub = step_actions.add_parser(action)
        sub.add_argument("id")
        if action == "update":
            sub.add_argument("--params", required=True)
    preview = commands.add_parser("preview", help="Render the staged edit.")
    selection = preview.add_mutually_exclusive_group()
    selection.add_argument("--window-tl")
    selection.add_argument("--full", action="store_true")
    preview.add_argument("--open", action="store_true")
    stage.add_argument("--op", choices=sorted(OPERATION_PARAMS), required=True)
    stage.add_argument("--params", required=True)
    commands.add_parser("discard", help="Remove the staged edit.")
    commands.add_parser("keep", help="Commit the staged edit.")
    retry = commands.add_parser("retry", help="Stage the same operation with new parameters.")
    retry.add_argument("--params", required=True)
    export_cmd = commands.add_parser("export", help="Render an MP4 and run release QA.")
    export_cmd.add_argument("--strict", action="store_true")
    export_cmd.add_argument("--profile", choices=["short_vertical", "landscape_web"])
    export_cmd.add_argument("--black-seconds", type=float, default=0.5)
    export_cmd.add_argument("--freeze-seconds", type=float, default=2)
    transcript = commands.add_parser("transcript", help="Import or inspect timed text.")
    transcripts = transcript.add_subparsers(dest="action", required=True)
    ingest = transcripts.add_parser("import")
    ingest.add_argument("file", type=Path)
    ingest.add_argument("--timebase", choices=["src", "tl"], required=True)
    ingest.add_argument("--drop-unmapped", action="store_true")
    transcripts.add_parser("show").add_argument("id")
    font = commands.add_parser("font", help="Register a local caption font.")
    font_register = font.add_subparsers(dest="action", required=True).add_parser("register")
    font_register.add_argument("file", type=Path)
    font_register.add_argument("--provenance", default="user-provided")
    cache = commands.add_parser("cache", help="Inspect or collect managed cache entries.")
    cache_actions = cache.add_subparsers(dest="action", required=True)
    cache_actions.add_parser("status")
    cache_actions.add_parser("gc")
    debug = commands.add_parser("debug", help="Write a redacted diagnostic bundle.")
    debug.add_subparsers(dest="action", required=True).add_parser("bundle")
    commands.add_parser("validate", help="Validate the recipe, materialization and assets.")
    commands.add_parser("recover", help="Repair materialization from committed history.")
    commands.add_parser("undo", help="Restore the previous head.")
    commands.add_parser("redo", help="Restore the next head from undo history.")
    checkpoint = commands.add_parser("checkpoint", help="Manage named checkpoints.")
    checkpoints = checkpoint.add_subparsers(dest="action", required=True)
    checkpoints.add_parser("set").add_argument("name")
    checkpoints.add_parser("list")
    revert = commands.add_parser("revert", help="Restore a named checkpoint.")
    revert.add_argument("--to", required=True)
    recipe = commands.add_parser("recipe", help="Manage the materialized recipe.")
    recipe.add_subparsers(dest="action", required=True).add_parser("adopt")
    return parser


def _canvas(args: argparse.Namespace) -> dict[str, Any]:
    fields: dict[str, Any] = {"export_profile": args.profile}
    if args.canvas is not None:
        raw = args.canvas.encode("utf-8")
        if len(raw) > MAX_RECIPE_BYTES:
            raise OpenEditError(
                "E_RESOURCE_LIMIT", "Canvas exceeds its size limit.", Exit.VALIDATION
            )
        fields["canvas"] = decode(raw)
    elif args.profile == "landscape_web":
        fields["canvas"] = {
            "width": 1920,
            "height": 1080,
            "fps": {"num": 30, "den": 1},
            "fit": "contain",
        }
    return fields


def _step_params(value: str) -> dict[str, Any]:
    raw = value.encode("utf-8")
    if len(raw) > MAX_RECIPE_BYTES:
        raise OpenEditError(
            "E_RESOURCE_LIMIT", "Step params exceed their size limit.", Exit.VALIDATION
        )
    params = decode(raw)
    if not isinstance(params, dict):
        raise OpenEditError("E_USAGE", "Step params must be an object.", Exit.USAGE)
    return params


def _run(args: argparse.Namespace) -> tuple[dict[str, Any], Head | None]:
    command = args.command
    if command == "doctor":
        return doctor(), None
    if command == "schema":
        model = Recipe if args.op is None else OPERATION_PARAMS[args.op]
        return {"schema": model.model_json_schema(by_alias=True)}, None
    if command == "init":
        session = Session.initialize(
            args.session, args.source, copy=args.copy, recipe_fields=_canvas(args), ingest=True
        )
        return {"session": str(session.root), "probe_status": "ready"}, session.read()
    session = Session(args.session)
    if command == "discard":
        return {}, session.discard()
    if command == "keep":
        return {}, session.keep()
    if command == "preview":
        from openedit.render.preview import preview

        return preview(session, window=args.window_tl, full=args.full, open_file=args.open)
    if command == "step" and args.action != "stage":
        head = session.validate()
        value = recipe_json(head.recipe)
        steps = value["steps"]
        if args.action == "list":
            return {"steps": steps}, head
        selected = next((item for item in steps if item["id"] == args.id), None)
        if selected is None:
            raise OpenEditError("E_USAGE", "No step has that ID.", Exit.USAGE)
        if args.action == "show":
            return {"step": selected}, head
        if args.action == "remove":
            steps.remove(selected)
        elif args.action == "toggle":
            selected["enabled"] = not selected["enabled"]
        else:
            selected["params"] = _step_params(args.params)
        return {}, session.commit(value, expected_head=head.head)
    if command in {"step", "retry"}:
        params = _step_params(args.params)
        staged, head = session.stage(getattr(args, "op", None), params)
        return {"staged_id": staged.id, "base_revision": staged.base_revision}, head
    if command == "transcript":
        from openedit.transcript import import_transcript, inspect_transcript

        if args.action == "import":
            asset, warnings = import_transcript(
                session, args.file, args.timebase, args.drop_unmapped
            )
            return {"id": asset, "untrusted_text": True, "warnings": warnings}, session.read()
        return inspect_transcript(session.root, args.id), session.read()
    if command == "font":
        from openedit.files import local_file
        from openedit.render.captions import family_name

        path = local_file(args.file)
        family = family_name(path)
        asset = session.register_asset(path, "font", args.provenance)
        return {"id": asset, "family": family}, session.read()
    if command == "export":
        from openedit.render.export import export

        return export(
            session,
            strict=args.strict,
            profile=args.profile,
            black_seconds=args.black_seconds,
            freeze_seconds=args.freeze_seconds,
            progress=(lambda n: print(_json({"event": "progress", "frame": n}), file=sys.stderr))
            if args.verbose
            else None,
        )
    if command in {"cache", "debug"}:
        from openedit.diagnostics.workspace import cache, debug_bundle

        return (
            cache(session, collect=args.action == "gc")
            if command == "cache"
            else debug_bundle(session)
        )
    if command == "validate":
        head = session.validate()
        if head.recipe.source.probe_hash:
            info = metadata(session.root, head.recipe.source)
            timeline = compile_timeline(head.recipe, Fraction(info["duration"]))
            return {
                "valid": True,
                "frames": timeline.frames,
                "operation_segments": timeline.operation_segments,
                "timeline": [
                    {
                        "src": [str(s.start), str(s.end)],
                        "tl": [str(s.tl), str(s.stop)],
                        "speed": str(s.speed),
                    }
                    for s in timeline.segments
                ],
                "warnings": list(timeline.warnings),
            }, head
        return {"valid": True}, head
    if command == "analyze":
        head = session.read()
        return {"probe": metadata(session.root, head.recipe.source, refresh=True)}, head
    if command == "recover":
        head = session.recover()
        return {"recipe_drift": head.drift}, head
    if command == "undo":
        return {}, session.undo()
    if command == "redo":
        return {}, session.redo()
    if command == "revert":
        return {}, session.revert(args.to)
    if command == "checkpoint":
        head = session.checkpoint(args.name) if args.action == "set" else session.read()
        return {"checkpoints": head.checkpoints}, head
    if command == "recipe":
        return {}, session.adopt()
    head = session.read()
    return {
        "probe": metadata(session.root, head.recipe.source)
        if head.recipe.source.probe_hash
        else None,
        "recipe": recipe_json(head.recipe),
        "recipe_drift": head.drift,
        "checkpoints": head.checkpoints,
    }, head


def _json(payload: dict[str, object]) -> str:
    # ASCII-escaped JSON is also valid UTF-8 on Windows consoles and redirected streams.
    return json.dumps(payload, ensure_ascii=True, allow_nan=False)


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    stop = raw.index("--") if "--" in raw else len(raw)
    as_json = "--json" in raw[:stop]
    verbose = "--verbose" in raw[:stop]
    args = [arg for arg in raw[:stop] if arg not in {"--json", "--verbose"}] + raw[stop:]
    parser = _parser()
    request_id = f"req-{uuid4().hex}"
    # Use only recognized command names in error logs when usage parsing fails.
    known = {
        "export",
        "preview",
        "step",
        "retry",
        "keep",
        "discard",
        "transcript",
        "font",
        "cache",
        "debug",
        "analyze",
        "doctor",
        "schema",
        "init",
        "show",
        "validate",
        "recover",
        "undo",
        "redo",
        "checkpoint",
        "revert",
        "recipe",
    }
    command = next((arg for arg in args if arg in known), "openedit")
    head = None
    error = None
    try:
        parsed = parser.parse_args(args)
        parsed.verbose = verbose
        command = parsed.command
        if getattr(parsed, "action", None):
            command += f" {parsed.action}"
        data, head = _run(parsed)
    except HelpRequested as exc:
        data = {"help": str(exc)}
    except KeyboardInterrupt:
        error = OpenEditError("E_INTERRUPTED", "Interrupted.", Exit.INTERRUPTED)
    except OpenEditError as exc:
        error = exc
    except OSError:
        error = OpenEditError(
            "E_STATE_INVALID",
            "A required local file could not be accessed.",
            Exit.STATE,
            hint="Check the session and file permissions.",
        )

    envelope: dict[str, object] = {
        "command": command,
        "request_id": request_id,
        "warnings": [],
        "state": head.status() if head else {},
    }
    if verbose:
        print(
            _json(
                {
                    "event": "command_completed",
                    "command": command,
                    "request_id": request_id,
                    "error_code": error.code if error else None,
                }
            ),
            file=sys.stderr,
        )
    if error is None:
        if head and "staged_id" in data:
            envelope["state"] = {
                **head.status(),
                "staged_attempt": data.get("attempt", data["staged_id"]),
            }
        if as_json:
            print(
                _json(
                    {
                        **envelope,
                        "ok": True,
                        "data": data,
                        "artifacts": data.pop("artifacts", []),
                        "warnings": data.pop("warnings", []),
                    }
                )
            )
        elif "help" in data:
            print(data["help"], end="")
        else:
            print(json.dumps(data, indent=2, ensure_ascii=True))
        return Exit.SUCCESS
    if as_json:
        print(
            _json(
                {
                    **envelope,
                    "ok": False,
                    "error": {
                        "code": error.code,
                        "message": str(error),
                        "hint": error.hint,
                        "details": error.details,
                    },
                }
            )
        )
    else:
        print(f"{error.code} {error}", file=sys.stderr)
        if error.hint:
            print(error.hint, file=sys.stderr)
    return error.status
