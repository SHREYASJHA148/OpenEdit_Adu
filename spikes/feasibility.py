"""Generate synthetic fixtures and verify the proposed native FFmpeg route."""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from array import array
from pathlib import Path

WIDTH, HEIGHT, FPS = 160, 96, 10
VIDEO = f"nullsrc=s={WIDTH}x{HEIGHT}:r={FPS}:d=2,geq=lum='24+8*N':cb=128:cr=128"
AUDIO = "aevalsrc=0.5*sin(2*PI*440*t)*(between(t\\,0.45\\,0.55)+between(t\\,1.45\\,1.55)):s=48000:d=2"


def call(argv: list[str], cwd: Path) -> bytes:
    result = subprocess.run(argv, cwd=cwd, capture_output=True, check=False, timeout=90)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace"))
    return result.stdout


def ff(cwd: Path, *args: str) -> bytes:
    return call(
        ["ffmpeg", "-v", "error", "-nostdin", "-n", "-filter_threads", "2",
         "-filter_complex_threads", "2", *args],
        cwd,
    )


def probe(cwd: Path, name: str) -> dict:
    return json.loads(call(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                            "-of", "json", name], cwd))


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def frames(cwd: Path, *args: str, width: int = WIDTH, height: int = HEIGHT) -> list[bytes]:
    raw = ff(cwd, *args, "-an", "-pix_fmt", "yuv444p", "-f", "rawvideo", "-")
    size = width * height * 3
    check(len(raw) % size == 0, "partial raw frame")
    return [raw[i:i+size] for i in range(0, len(raw), size)]


def markers(cwd: Path, *args: str) -> list[int]:
    return [frame[0] for frame in frames(cwd, *args)]


def structural(cwd: Path) -> dict:
    ff(cwd, "-f", "lavfi", "-i", VIDEO, "-f", "lavfi", "-i", AUDIO,
       "-c:v", "ffv1", "-c:a", "pcm_s16le", "counter.mkv")
    source = ["-i", "counter.mkv"]
    expected = [24 + i * 8 for i in range(20)]
    check(markers(cwd, *source) == expected, "fixture counter")
    cut = (
        "[0:v]split[a][b];[a]trim=start_frame=2:end_frame=6,setpts=PTS-STARTPTS[x];"
        "[b]trim=start_frame=9:end_frame=15,setpts=PTS-STARTPTS[y];"
        "[x][y]concat=n=2:v=1:a=0[v]"
    )
    actual = markers(cwd, *source, "-filter_complex", cut, "-map", "[v]")
    check(actual == expected[2:6] + expected[9:15], f"trim/cut: {actual}")
    ff(cwd, *source, "-vf", "select='not(eq(n,2)+eq(n,3)+eq(n,8))'",
       "-fps_mode", "vfr", "-an", "-c:v", "ffv1", "vfr.mkv")
    vfr = markers(cwd, "-i", "vfr.mkv", "-vf", "fps=10:start_time=0:round=near")
    check(vfr == [expected[i] for i in (0, 1, 1, 1, 4, 5, 6, 7, 7, *range(9,20))],
          f"VFR selection: {vfr}")
    ff(cwd, *source, "-c:v", "libx264", "-threads:v", "4", "-crf", "14",
       "-c:a", "aac", "-ar", "48000", "-ac", "2", "delivery.mp4")
    streams = probe(cwd, "delivery.mp4")["streams"]
    check([(s["codec_name"], s["codec_type"]) for s in streams]
          == [("h264", "video"), ("aac", "audio")], "delivery stream codecs")
    check(streams[0]["nb_frames"] == "20" and streams[1]["channels"] == 2,
          "delivery frame count and audio channels")
    ff(cwd, "-f", "lavfi", "-i", "nullsrc=s=65x49:r=10:d=0.2,format=yuv444p",
       "-c:v", "ffv1", "odd-silent.mkv")
    odd = probe(cwd, "odd-silent.mkv")["streams"]
    check(len(odd) == 1 and (odd[0]["width"], odd[0]["height"]) == (65, 49),
          "odd and silent fixture")
    mono = probe(cwd, "counter.mkv")["streams"][1]
    check(mono["channels"] == 1, "mono fixture")
    return {"trim_cut_luma": actual, "vfr_luma": vfr, "delivery_frames": 20}


def conform(cwd: Path) -> dict:
    ff(cwd, "-f", "lavfi", "-i", "color=black:s=160x96:r=10:d=0.2",
       "-vf", "drawbox=x=0:y=0:w=80:h=48:c=white:t=fill", "-c:v", "libx264",
       "-crf", "0", "orientation.mp4")
    ff(cwd, "-display_rotation", "90", "-i", "orientation.mp4",
       "-map", "0:v:0", "-c", "copy", "rotated.mp4")
    stream = probe(cwd, "rotated.mp4")["streams"][0]
    check(stream["side_data_list"][0]["rotation"] == 90, "rotation metadata")
    rotated = frames(cwd, "-i", "rotated.mp4", width=HEIGHT, height=WIDTH)[0]
    corners = [rotated[y*HEIGHT+x] for x, y in ((4,4),(92,4),(4,156),(92,156))]
    check(corners == [16, 16, 235, 16], f"rotated corner positions: {corners}")
    chart = (
        "nullsrc=s=160x96:r=10:d=0.2,format=yuv444p,"
        "geq=lum='if(lt(X,80),0,255)':cb=128:cr=128"
    )
    converted = frames(cwd, "-f", "lavfi", "-i", chart, "-vf",
                       "colorspace=iall=bt709:irange=pc:all=bt709:range=tv:format=yuv444p")[0]
    check([converted[0], converted[159]] == [16,235], "full to limited range")
    red = "nullsrc=s=160x96:r=10:d=0.2,format=yuv444p,geq=lum=81:cb=90:cr=240"
    matrix = frames(cwd, "-f", "lavfi", "-i", red, "-vf",
                    "colorspace=iall=smpte170m:irange=tv:all=bt709:range=tv:fast=1:format=yuv444p")[0]
    red_yuv = [matrix[plane*WIDTH*HEIGHT] for plane in range(3)]
    check(all(abs(a-b) <= 2 for a,b in zip(red_yuv, [63,102,240], strict=True)),
          f"BT.601 to BT.709 matrix: {red_yuv}")
    ff(cwd, "-f", "lavfi", "-i", "color=red:s=160x96:r=10:d=0.2,format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc",
       "-c:v", "ffv1", "-color_primaries", "bt2020", "-color_trc", "smpte2084",
       "-colorspace", "bt2020nc", "pq-10bit.mkv")
    hdr = probe(cwd, "pq-10bit.mkv")["streams"][0]
    check(hdr["color_transfer"] == "smpte2084" and hdr["pix_fmt"] == "yuv420p10le",
          "HDR rejection fixture metadata")
    return {"rotated_corners": corners, "limited_luma": [16,235], "converted_red": red_yuv}


def speed(cwd: Path) -> dict:
    results = {}
    for factor in (0.5, 2.0):
        duration = 2/factor
        output = f"speed-{factor}.mp4"
        graph = (f"[0:v]settb=AVTB,setpts=PTS/{factor},"
                 "fps=10:start_time=0:round=down,tpad=stop_mode=clone:stop_duration=1,"
                 f"trim=end_frame={round(duration*FPS)}[v];"
                 f"[0:a]atempo={factor},apad,atrim=end_sample={round(duration*48000)}[a]")
        ff(cwd, "-i", "counter.mkv", "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
           "-c:v", "libx264", "-crf", "10", "-threads:v", "4", "-c:a", "aac", output)
        v, a = probe(cwd, output)["streams"]
        check(int(v["nb_frames"]) == round(duration*FPS), "speed frame count")
        check(abs(float(v["duration"])-float(a["duration"])) <= 1024/48000, "A/V end drift")
        pixels = markers(cwd, "-i", output)
        expected = [24+8*min(19, math.ceil((i+1)*factor)-1) for i in range(len(pixels))]
        check(all(abs(x-y) <= 1 for x,y in zip(expected,pixels,strict=True)),
              f"speed frame sequence {factor}: {pixels}")
        samples = array("h", ff(cwd, "-i", output, "-vn", "-f", "s16le", "-"))
        centers = []
        for source_center in (0.5,1.5):
            center = source_center/factor
            window = samples[round((center-0.18)*48000):round((center+0.18)*48000)]
            loud = [i for i, x in enumerate(window) if abs(x) > 4000]
            check(bool(loud), "retimed beep missing")
            start, end = loud[0], loud[-1]
            observed = center-0.18 + (start+end)/96000
            crossings = sum(window[i-1] < 0 <= window[i] for i in range(start+1,end))
            frequency = crossings * 48000 / (end-start)
            check(abs(observed-center) < 0.045 and abs(frequency-440) < 35,
                  f"atempo alignment/pitch: {observed}, {frequency}")
            centers.append([round(observed, 4), round(frequency, 1)])
        results[str(factor)] = {"frames": int(v["nb_frames"]), "beeps_seconds_hz": centers}
    return results


def effects(cwd: Path) -> dict:
    # Two 1.25x zooms around opposing anchors. The affine composition moves the
    # left crop origin by 32 px and the top by about 27 px at combined scale 1.5625.
    grad = "nullsrc=s=160x96:r=10:d=0.6,format=yuv444p,geq=lum='16+X+Y/2':cb=128:cr=128"
    z = "if(between(on,2,3),1.5625,1)"
    x = "if(between(on,2,3),25.6,0)"
    y = "if(between(on,2,3),17.28,0)"
    zoom = markers(cwd, "-f", "lavfi", "-i", grad, "-vf",
                   f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s=160x96:fps=10")
    check(len(zoom) == 6 and zoom[:2] == [16,16] and zoom[-2:] == [16,16]
          and all(abs(v-50)<=2 for v in zoom[2:4]), f"zoom location: {zoom}")
    # Per-channel light maxima are combined once, prior to compositing over the plate.
    flash = (
        "format=gbrp,geq="
        "r='r(X,Y)+(255-r(X,Y))*max(0,1-abs(N-2)/2)':"
        "g='g(X,Y)+(255-g(X,Y))*max(0,1-abs(N-3)/2)':b='b(X,Y)'"
    )
    rgb = ff(cwd, "-f", "lavfi", "-i", "color=black:s=160x96:r=10:d=0.6",
             "-vf", flash, "-pix_fmt", "rgb24", "-f", "rawvideo", "-")
    observed = [list(rgb[i:i+3]) for i in range(0,len(rgb),WIDTH*HEIGHT*3)]
    expected = [[0,0,0],[127,0,0],[255,127,0],[127,255,0],[0,127,0],[0,0,0]]
    check(observed == expected, f"flash overlap and decay: {observed}")
    return {"zoom_luma": zoom, "flash_rgb": observed}


def captions(cwd: Path) -> dict:
    scripts = {
        "Latin": ("Arial", "Café — OpenEdit"),
        "Devanagari": ("Nirmala UI", "नमस्ते दुनिया"),
        "Tamil": ("Nirmala UI", "வணக்கம் உலகம்"),
        "CJK": ("Microsoft YaHei", "你好，世界"),
        "Arabic": ("Arial", "مرحبا بالعالم"),
    }
    if os.name != "nt":
        scripts = {script: ("DejaVu Sans", text) for script, (_, text) in scripts.items()}
    results = {}
    for script, (font, phrase) in scripts.items():
        name = f"{script}.ass"
        (cwd/name).write_text(
            "[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
            "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Default,{font},24,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,"
            "0,0,0,0,100,100,0,0,1,0,0,2,10,10,10,1\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            f"Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,{phrase}\n",
            encoding="utf-8",
        )
        result = subprocess.run(
            ["ffmpeg", "-v", "verbose", "-nostdin", "-n", "-filter_threads", "2",
             "-f", "lavfi", "-i", "color=black:s=320x180:r=10:d=0.1",
             "-vf", f"ass={name}:shaping=complex", "-frames:v", "1", f"{script}.png"],
            cwd=cwd, capture_output=True, timeout=30, check=False,
        )
        log = result.stderr.decode("utf-8", "replace")
        check(result.returncode == 0, log)
        f = frames(cwd, "-i", f"{script}.png", width=320, height=180)[0][:320*180]
        pixels = sum(x > 100 for x in f)
        missing = log.count("failed to find any fallback")
        results[script] = {"ink_pixels": pixels, "unresolved_glyphs": missing,
                           "complex_shaper": "HarfBuzz-ng" in log,
                           "font_selection": [line.split("fontselect: ",1)[1]
                             for line in log.splitlines() if "fontselect: " in line]}
        if script == "Latin":
            check(pixels > 100 and missing == 0, "Latin caption rendering")
    return results


def pipe(cwd: Path) -> dict:
    results = {}
    # Raw BGR runs without a frame transform or final encoding. This is a bandwidth upper bound.
    for width, height in ((1280,720),(1080,1920)):
        count = 90
        args = ["-f","lavfi","-i",f"testsrc2=s={width}x{height}:r=30",
                "-frames:v",str(count),"-pix_fmt","bgr24"]
        start = time.perf_counter()
        ff(cwd, *args, "-f", "null", "-")
        native = time.perf_counter()-start
        start = time.perf_counter()
        cpu_start = time.process_time()
        with subprocess.Popen(
            ["ffmpeg","-v","error","-nostdin","-filter_threads","2",*args,
             "-f","rawvideo","-"], cwd=cwd, stdout=subprocess.PIPE,
        ) as producer:
            assert producer.stdout is not None
            with subprocess.Popen(
                ["ffmpeg","-v","error","-nostdin","-f","rawvideo","-pixel_format","bgr24",
                 "-video_size",f"{width}x{height}","-framerate","30","-i","pipe:0",
                 "-f","null","-"], cwd=cwd, stdin=subprocess.PIPE,
            ) as consumer:
                assert consumer.stdin is not None
                buffer = bytearray(width*height*3)
                view = memoryview(buffer)
                total = 0
                while received := producer.stdout.readinto(buffer):
                    consumer.stdin.write(view[:received])
                    total += received
                consumer.stdin.close()
                check(consumer.wait(timeout=10)==0 and producer.wait(timeout=10)==0,
                      "pipe process exit")
        elapsed = time.perf_counter()-start
        check(total == count*width*height*3, "pipe lost bytes/frames")
        results[f"{width}x{height}"] = {
            "frames": count, "native_seconds": round(native,3), "pipe_seconds": round(elapsed,3),
            "pipe_fps": round(count/elapsed,1), "python_cpu_seconds": round(time.process_time()-cpu_start,3),
            "python_frame_buffer_bytes": len(buffer), "lost_frames": 0,
        }
    return results


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fixtures", type=Path, help="Copy fixtures and observed results to a new directory.")
    p.add_argument("--benchmark", action="store_true")
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="openedit-feasibility-") as scratch:
        root = Path(scratch)
        result = {f.__name__: f(root) for f in (structural, conform, speed, effects, captions)}
        if args.benchmark:
            result["pipe"] = pipe(root)
        report = json.dumps(result, ensure_ascii=True, indent=2)
        if args.fixtures:
            (root/"observations.json").write_text(report, encoding="utf-8")
            shutil.copytree(root, args.fixtures)
        print(report)


if __name__ == "__main__":
    main()
