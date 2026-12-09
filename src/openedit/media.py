import json
import re
import subprocess
import threading
from fractions import Fraction
from pathlib import Path
from typing import Any

from openedit.diagnostics.doctor import find_binary
from openedit.errors import Exit, OpenEditError
from openedit.files import local_file, protected, read_bytes, source_hash
from openedit.recipe import MAX_SOURCE_SECONDS, Source, digest

INPUT_OPTIONS = [
    "-protocol_whitelist",
    "file",
    "-format_whitelist",
    "mov,matroska,webm",
    "-max_alloc",
    "268435456",
]
ENTRIES = (
    "format=format_name,size,duration:"
    "stream=index,codec_type,codec_name,width,height,coded_width,coded_height,pix_fmt,"
    "sample_aspect_ratio,r_frame_rate,avg_frame_rate,start_time,time_base,start_pts,"
    "duration_ts,duration,nb_frames,color_range,color_space,color_transfer,color_primaries,"
    "channels,channel_layout,sample_rate,field_order:"
    "stream_tags=DURATION:stream_disposition=attached_pic:"
    "stream_side_data=rotation,displaymatrix"
)


def unsupported(message: str) -> OpenEditError:
    return OpenEditError("E_CAPABILITY_MISSING", message, Exit.ENVIRONMENT)


def _duration(stream: dict[str, Any], fallback: str | None) -> Fraction:
    if "duration_ts" in stream:
        return Fraction(stream["duration_ts"]) * Fraction(stream["time_base"])
    tag = stream.get("tags", {}).get("DURATION")
    if tag:
        # Container tags are user-provided text. Accept only the fixed-point time form.
        if not isinstance(tag, str) or not re.fullmatch(
            r"[0-9]{1,3}:[0-5][0-9]:[0-5][0-9](?:\.[0-9]{1,9})?", tag
        ):
            raise ValueError("Invalid duration tag")
        h, m, s = tag.split(":")
        return (
            Fraction(int(h) * 3600 + int(m) * 60)
            + Fraction(s)
            - Fraction(stream.get("start_time", "0"))
        )
    value = stream.get("duration", fallback)
    if value is None:
        raise ValueError("Missing stream duration")
    return Fraction(value)


def probe(path: Path, checksum: str, *, delivery: bool = False) -> dict[str, Any]:
    exe = find_binary("ffprobe")
    if not exe:
        raise unsupported("Install ffprobe and add it to PATH.")
    limit = 1024 * 1024
    args = [
        exe,
        "-v",
        "error",
        *INPUT_OPTIONS,
        "-show_entries",
        ENTRIES.replace("codec_name,width", "codec_name,profile,width") if delivery else ENTRIES,
        "-of",
        "json",
        "-i",
        str(local_file(path)),
    ]
    with subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as proc:
        assert proc.stdout is not None
        stream = proc.stdout
        output = bytearray()

        def read_metadata() -> None:
            output.extend(stream.read(limit + 1))
            if len(output) > limit:
                proc.kill()

        reader = threading.Thread(target=read_metadata)
        reader.start()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired as exc:
            raise unsupported("Media probing exceeded 30 seconds.") from exc
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            reader.join()
    if proc.returncode or len(output) > limit:
        raise unsupported("Could not probe a supported local MP4/MOV or Matroska/WebM file.")
    try:
        data = json.loads(output)
        video = next(
            s
            for s in data["streams"]
            if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")
        )
        audio = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
        duration = _duration(video, data["format"].get("duration") if audio is None else None)
        w, h = video["width"], video["height"]
        max_seconds = MAX_SOURCE_SECONDS * (2 if delivery else 1)
        if not 0 < duration <= max_seconds or not (
            0 < w <= 8192 and 0 < h <= 8192 and w * h <= 33554432
        ):
            raise OpenEditError("E_RESOURCE_LIMIT", "Source exceeds media limits.", Exit.VALIDATION)
        fps = Fraction(video["r_frame_rate"])
        if not 0 < fps <= 240:
            raise unsupported("Unsupported nominal frame rate.")
        fmt = video["pix_fmt"]
        if video.get("color_transfer") in ("smpte2084", "arib-std-b67") or (
            any(n in fmt for n in ("10", "12", "14", "16", "48", "64"))
        ):
            raise OpenEditError(
                "E_HDR_UNSUPPORTED", "HDR and high bit depth require conversion.", Exit.VALIDATION
            )
        if fmt not in {"yuv420p", "yuv422p", "yuv444p", "yuvj420p", "yuvj422p", "yuvj444p", "nv12"}:
            raise unsupported("Only 8-bit planar SDR YUV and NV12 are supported.")
        matrix = video.get("color_space") or ("smpte170m" if h <= 576 else "bt709")
        prim = video.get("color_primaries", matrix)
        trc = video.get("color_transfer", matrix)
        if any(v not in {"bt709", "bt470bg", "smpte170m"} for v in (matrix, prim, trc)):
            raise unsupported("Unsupported SDR colour metadata.")
        if video.get("field_order", "progressive") not in {"progressive", "unknown"}:
            raise unsupported("Interlaced sources require deinterlacing before ingest.")
        rotation = next(
            (s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s), 0
        )
        if rotation % 90 or video.get("sample_aspect_ratio", "1:1") not in {"1:1", "N/A"}:
            raise unsupported("Only quarter-turn rotation and square pixels are supported.")
        if audio and audio.get("channels") not in {1, 2}:
            raise unsupported("Only mono or stereo source audio is supported.")
        color_range = video.get("color_range", "pc" if fmt.startswith("yuvj") else "tv")
        if color_range not in {"tv", "pc"}:
            raise unsupported("Unsupported input colour range.")
        if audio and (
            "duration_ts" in audio or "duration" in audio or "DURATION" in audio.get("tags", {})
        ):
            audio["duration"] = str(_duration(audio, None))
        for s in [video, *([audio] if audio else [])]:
            s.pop("disposition", None)
            s.pop("tags", None)
        return {
            "version": 1,
            "sha256": checksum,
            "format": data["format"]["format_name"],
            "bytes": int(data["format"]["size"]),
            "duration": str(duration),
            "video": video,
            "audio": audio,
            "rotation": rotation,
            "display_size": [h, w] if rotation % 180 else [w, h],
            "colour": {
                "matrix": matrix,
                "primaries": prim,
                "transfer": trc,
                "range": color_range,
            },
        }
    except (KeyError, TypeError, ValueError, ZeroDivisionError, StopIteration) as exc:
        raise unsupported("Required media metadata is invalid or absent.") from exc


def verified_source(root: Path, source: Source) -> Path:
    source_path = root / source.path
    try:
        path = local_file(source_path)
    except OpenEditError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            raise OpenEditError(
                "E_SOURCE_CHANGED", "The recorded source is missing.", Exit.SOURCE
            ) from exc
        raise
    if source_hash(path) != source.sha256:
        raise OpenEditError("E_SOURCE_CHANGED", "Source fingerprint changed.", Exit.SOURCE)
    return path


def metadata(root: Path, source: Source, *, refresh: bool = False) -> dict[str, Any]:
    from openedit.files import atomic_write
    from openedit.recipe import canonical

    key = source.probe_hash
    path = protected(root, "cache", f"probe-{key}.json") if key else None
    if path and path.exists() and not refresh:
        try:
            value = json.loads(read_bytes(path, 1024 * 1024))
            if isinstance(value, dict) and digest(value) == key:
                return value
        except (ValueError, RecursionError):
            pass
    value = probe(verified_source(root, source), source.sha256)
    if key and digest(value) != key:
        raise OpenEditError(
            "E_SOURCE_CHANGED", "Probe differs from the committed probe.", Exit.SOURCE
        )
    if path:
        atomic_write(path, canonical(value))
    return value
