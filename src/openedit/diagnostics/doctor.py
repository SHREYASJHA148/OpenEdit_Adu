import os
import platform
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from openedit.errors import Exit, OpenEditError

REQUIRED = {
    "filters": frozenset(
        {
            "fps",
            "colorspace",
            "scale",
            "crop",
            "pad",
            "trim",
            "atrim",
            "setpts",
            "asetpts",
            "concat",
            "zoompan",
            "geq",
            "atempo",
            "ass",
            "blackdetect",
            "freezedetect",
            "tile",
            "setsar",
            "apad",
            "aresample",
            "aformat",
            "tpad",
            "anullsrc",
            "setparams",
            "split",
            "asplit",
            "settb",
            "select",
            "volume",
            "adelay",
            "pan",
            "bbox",
            "format",
            "color",
        }
    ),
    "encoders": frozenset({"libx264", "aac", "png"}),
}


@dataclass(frozen=True)
class Toolchain:
    ffmpeg: str
    ffprobe: str
    versions: dict[str, str]
    capabilities: dict[str, list[str]]
    configuration: str


def _missing(message: str, **details: object) -> OpenEditError:
    return OpenEditError(
        "E_CAPABILITY_MISSING",
        message,
        Exit.ENVIRONMENT,
        hint="Install an FFmpeg build with libx264 and libass, then put both tools on PATH.",
        details=details,
    )


def _run(binary: str, option: str) -> str:
    try:
        proc = subprocess.run(
            [binary, "-hide_banner", option],
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        raise _missing("A toolchain check could not run.", check=option) from err
    if proc.returncode:
        raise _missing("A toolchain check returned an error.", check=option)
    return proc.stdout.decode("utf-8", errors="replace")


def _version(binary: str, name: str) -> tuple[str, str]:
    output = _run(binary, "-version")
    version = re.search(rf"^{name} version (\S+)", output, re.MULTILINE)
    if version is None:
        raise _missing("A tool reported an unrecognized version.", tool=name)
    configuration = next(
        (
            line.partition(": ")[2]
            for line in output.splitlines()
            if line.startswith("configuration: ")
        ),
        "",
    )
    return version[1], configuration


def _capabilities(ffmpeg: str, category: str) -> set[str]:
    flags = r"[.TSC]{2,3}" if category == "filters" else r"[VAS][A-Z.]{5}"
    # FFmpeg 9 filter listings use two flag columns. Earlier releases use three.
    listing = _run(ffmpeg, f"-{category}").partition(
        "Filters:" if category == "filters" else "Encoders:"
    )[2]
    return set(
        re.findall(rf"^[ \t]+{flags}[ \t]+([a-zA-Z][\w-]*)[ \t]+(?![=])\S", listing, re.MULTILINE)
    )


def find_binary(name: str) -> str | None:
    """Use explicit executable paths and avoid implicit working-directory search."""
    executable = name + ".exe" if os.name == "nt" else name
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(entry)
        if not folder.is_absolute() or folder.as_posix().startswith("//"):
            continue
        path = folder / executable
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def inspect() -> Toolchain:
    ffmpeg, ffprobe = find_binary("ffmpeg"), find_binary("ffprobe")
    if not ffmpeg or not ffprobe:
        missing = [name for name, path in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)) if not path]
        raise _missing("Required tools are missing from PATH.", missing=missing)
    ffmpeg_version, configuration = _version(ffmpeg, "ffmpeg")
    ffprobe_version, _ = _version(ffprobe, "ffprobe")
    capabilities = {category: _capabilities(ffmpeg, category) for category in REQUIRED}
    missing_caps = {
        category: sorted(required - capabilities[category])
        for category, required in REQUIRED.items()
        if required - capabilities[category]
    }
    if missing_caps:
        raise _missing("FFmpeg lacks required capabilities.", missing=missing_caps)
    return Toolchain(
        ffmpeg,
        ffprobe,
        {"ffmpeg": ffmpeg_version, "ffprobe": ffprobe_version},
        {category: sorted(values) for category, values in capabilities.items()},
        configuration,
    )


def doctor() -> dict[str, object]:
    toolchain = inspect()
    return {
        "platform": platform.system(),
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "python_supported": sys.version_info >= (3, 11),
        "versions": toolchain.versions,
        "capabilities": toolchain.capabilities,
    }
