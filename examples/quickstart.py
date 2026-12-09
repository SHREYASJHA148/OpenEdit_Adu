"""Generate a small project and exercise the installed OpenEdit CLI."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from time import perf_counter


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New directory for the sample project.")
    args = parser.parse_args()
    root = args.directory.resolve()
    root.mkdir()
    source = root / "source.mp4"
    session = root / "session"
    subtitle = root / "captions.vtt"

    def run(*arguments: str) -> dict:
        result = subprocess.run(
            [sys.executable, "-m", "openedit", "--session", str(session), *arguments, "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        payload = json.loads(result.stdout)
        if result.returncode:
            raise SystemExit(json.dumps(payload["error"]))
        return payload

    def stage(op: str, params: dict) -> None:
        run("step", "stage", "--op", op, "--params", json.dumps(params))

    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-n",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=480x270:rate=30:duration=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=660:sample_rate=48000:duration=3",
            "-c:v",
            "libx264",
            "-threads:v",
            "2",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
    )
    subtitle.write_text("WEBVTT\n\n00:00.700 --> 00:01.900\nOpenEdit sample\n", encoding="utf-8")
    run(
        "init",
        str(source),
        "--copy",
        "--canvas",
        json.dumps({"width": 480, "height": 270, "fps": {"num": 30, "den": 1}, "fit": "contain"}),
    )
    stage("cut", {"range": {"src": [0.3, 0.6]}})
    run("keep")
    stage(
        "zoom",
        {
            "range": {"src": [0.8, 1.6]},
            "from": 1,
            "to": 1.3,
            "ease": "in_out_cubic",
            "anchor": {"x": 0.5, "y": 0.5},
        },
    )
    run("keep")
    stage(
        "flash",
        {"at": {"src": 1.6}, "frames": 3, "color": "#ffffff", "peak": 0.6, "decay": "linear"},
    )
    run("keep")
    transcript = run("transcript", "import", str(subtitle), "--timebase", "src")["data"]["id"]
    stage("captions", {"transcript": transcript, "position": {"x": 0.5, "y": 0.85}})
    now = perf_counter()
    preview = run("preview", "--window-tl", "0.3:2.1")
    preview_seconds = perf_counter() - now
    run("keep")
    now = perf_counter()
    final = run("export", "--strict")
    print(
        json.dumps(
            {
                "session": str(session),
                "preview": preview["artifacts"],
                "export": final["artifacts"],
                "preview_seconds": preview_seconds,
                "export_seconds": perf_counter() - now,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
