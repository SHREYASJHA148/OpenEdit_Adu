"""Measure the release preview and single-encode export on a 60-second fixture."""

import argparse
import json
import math
import platform
import statistics
import subprocess
import sys
from pathlib import Path
from time import perf_counter


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if not 1 <= args.runs <= 30:
        parser.error("Use 1–30 runs.")
    root = args.directory.resolve()
    root.mkdir()
    source = root / "fixture.mp4"
    session = root / "session"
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
            "testsrc2=size=1920x1080:rate=30:duration=60",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-threads:v",
            "4",
            "-crf",
            "25",
            str(source),
        ],
        check=True,
    )

    def run(*items: str) -> dict:
        cp = subprocess.run(
            [sys.executable, "-m", "openedit", "--session", str(session), *items, "--json"],
            check=False,
            capture_output=True,
            text=True,
        )
        data = json.loads(cp.stdout)
        if cp.returncode:
            raise SystemExit(json.dumps(data["error"]))
        return data["data"]

    run("init", str(source), "--profile", "landscape_web")
    run(
        "step",
        "stage",
        "--op",
        "zoom",
        "--params",
        json.dumps(
            {
                "range": {"src": [20, 22]},
                "from": 1,
                "to": 1.2,
                "ease": "linear",
                "anchor": {"x": 0.5, "y": 0.5},
            }
        ),
    )
    timings = []
    for _ in range(args.runs):
        start = perf_counter()
        run("preview")
        timings.append(perf_counter() - start)
    run("keep")
    start = perf_counter()
    final = run("export", "--strict")
    export = perf_counter() - start
    payload = {
        "os": platform.platform(),
        "python": platform.python_version(),
        "fixture": "1920x1080, 30 fps, 60s H.264 testsrc2, silent input",
        "edit": "2s zoom; 4s preview at 960x540; landscape export with silent AAC",
        "preview_seconds": timings,
        "p50": statistics.median(timings),
        "p95_nearest_rank": sorted(timings)[math.ceil(0.95 * len(timings)) - 1],
        "export_seconds": export,
        "export_frames": final["frames"],
        "export_fps": final["frames"] / export,
    }
    (root / "benchmark.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
