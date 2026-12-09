from fractions import Fraction
from pathlib import Path

from openedit.media import INPUT_OPTIONS
from openedit.render.effects import flash_filter, zoom_filter
from openedit.render.planner import Plan
from openedit.timeline import quantize


def arguments(executable: str, source: Path, plan: Plan, destination: Path) -> list[str]:
    c = plan.conform
    scale = f"scale={c.width}:{c.height}:in_range={c.color_range}:out_range={c.color_range}"
    if c.fit == "cover":
        aspect = f"{c.width}/{c.height}"
        crop = f"crop=w='max(1,min(iw,ih*{aspect}))':h='max(1,min(ih,iw/({aspect})))':exact=1"
        geometry = [crop, scale]
    else:
        geometry = [scale + ":force_original_aspect_ratio=decrease:force_divisible_by=2"]
    video = [
        "setpts=PTS-STARTPTS",
        f"fps={c.fps}:start_time=0:round=near",
        *geometry,
        "format=yuv444p",
        (
            f"colorspace=ispace={c.matrix}:itrc={c.transfer}:iprimaries={c.primaries}:"
            f"irange={c.color_range}:all=bt709:range=tv:format=yuv420p"
        ),
        f"pad={c.width}:{c.height}:(ow-iw)/2:(oh-ih)/2",
        "setsar=1",
        "tpad=stop_mode=clone:stop_duration=1",
    ]
    args = [
        executable,
        "-v",
        "error",
        "-xerror",
        "-nostdin",
        "-n",
        "-progress",
        "pipe:1",
        "-filter_threads",
        "2",
        *INPUT_OPTIONS,
        "-threads",
        "4",
        "-i",
        str(source),
    ]
    if c.audio_index is None:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    audio = ["asetpts=PTS-STARTPTS", "aresample=48000"]
    if c.channels == 1:
        audio.append("pan=stereo|c0=c0|c1=c0")
    if c.audio_offset_samples > 0:
        audio.append(f"adelay={c.audio_offset_samples}S:all=1")
    elif c.audio_offset_samples < 0:
        audio += [f"atrim=start_sample={-c.audio_offset_samples}", "asetpts=PTS-STARTPTS"]
    input_audio = f"0:{c.audio_index}" if c.audio_index is not None else "1:a:0"
    audio.append("apad")
    if not (
        plan.zooms or plan.flashes or plan.window or plan.muted_segments or plan.captions
    ) and plan.segments == (("0", plan.source_duration, "1", "0", plan.source_duration),):
        filters = [
            "-vf",
            ",".join([*video, f"trim=end_frame={plan.frames}"]),
            "-af",
            ",".join([*audio, f"atrim=end_sample={plan.samples}"]),
            "-map",
            f"0:{c.video_index}",
            "-map",
            input_audio,
        ]
    else:
        graph = structural_graph(plan, video, audio, input_audio)
        graph_args = ["-filter_complex", graph]
        if len(graph) > 12000:
            graph_file = destination.with_suffix(".filtergraph")
            graph_file.write_text(graph, encoding="ascii")
            graph_args = ["-/filter_complex", str(graph_file)]
        filters = [
            "-filter_complex_threads",
            "2",
            *graph_args,
            "-map",
            "[outv]",
            "-map",
            "[outa]",
        ]
    return [
        *args,
        *filters,
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-c:v",
        "libx264",
        "-crf",
        str(plan.crf),
        "-preset",
        plan.encoder_preset,
        "-profile:v",
        plan.h264_profile,
        "-g",
        str(plan.gop),
        "-threads:v",
        str(plan.threads),
        "-pix_fmt",
        "yuv420p",
        "-color_range",
        "tv",
        "-colorspace",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_primaries",
        "bt709",
        "-c:a",
        "aac",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-b:a",
        f"{plan.audio_kbps}k",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(destination),
    ]


def structural_graph(plan: Plan, video: list[str], audio: list[str], input_audio: str) -> str:
    fps = Fraction(plan.conform.fps)
    sample_rate = Fraction(48000)
    spans = []
    for index, (src_start, src_end, factor, timeline_start, timeline_end) in enumerate(
        plan.segments
    ):
        first = quantize(Fraction(timeline_start), fps)
        last = quantize(Fraction(timeline_end), fps)
        if first < last:
            spans.append(
                (index, Fraction(src_start), Fraction(src_end), Fraction(factor), first, last)
            )

    count = len(spans)
    vlabels = "".join(f"[v{i}]" for i in range(count))
    alabels = "".join(f"[a{i}]" for i in range(count))
    video_split = f",split={count}" if count > 1 else ""
    audio_split = f",asplit={count}" if count > 1 else ""
    graph = [
        f"[0:{plan.conform.video_index}]{','.join(video)}{video_split}{vlabels}",
        f"[{input_audio}]{','.join(audio)}{audio_split}{alabels}",
    ]
    source_last_frame = max(0, quantize(Fraction(plan.source_duration), fps) - 1)
    for i, (index, start, end, speed, first, last) in enumerate(spans):
        source_frame = min((start * fps).__floor__(), source_last_frame)
        source_end = max(source_frame + 1, (end * fps).__ceil__())
        frames = last - first
        samples = quantize(last / fps, sample_rate) - quantize(first / fps, sample_rate)
        source_sample = quantize(start, sample_rate)
        source_sample_end = max(source_sample + 1, quantize(end, sample_rate))
        # A source frame takes effect at the first output frame whose centre
        # samples it. Equal timestamps let fps keep the last eligible source frame.
        origin = start * fps
        width = (end - start) * fps
        frame_pts = f"ceil((N+{source_frame}-({origin}))*{frames}/({width})-0.50000001)"
        retime = f"settb=expr=1/({fps}),setpts='{frame_pts}',fps={fps}:start_time=0:eof_action=pass"
        audio_retime = f",atempo={float(speed)}" if speed != 1 else ""
        if index in plan.muted_segments:
            audio_retime = ",volume=0"
        graph.extend(
            [
                f"[v{i}]trim=start_frame={source_frame}:end_frame={source_end},"
                f"{retime},tpad=stop_mode=clone:stop_duration=1,"
                f"trim=end_frame={frames}[vseg{i}]",
                f"[a{i}]atrim=start_sample={source_sample}:end_sample={source_sample_end},"
                f"asetpts=PTS-STARTPTS{audio_retime},apad,atrim=end_sample={samples}[aseg{i}]",
            ]
        )
    videos = "".join(f"[vseg{i}]" for i in range(count))
    audios = "".join(f"[aseg{i}]" for i in range(count))
    video_tail = []
    audio_tail = []
    if plan.zooms:
        video_tail.append(
            zoom_filter(plan.zooms, plan.conform.width, plan.conform.height, str(fps))
        )
    if plan.flashes:
        video_tail.append(flash_filter(plan.flashes))
    if plan.captions and plan.captions.cues:
        video_tail.append("ass=filename=captions.ass:fontsdir=fonts:shaping=complex")
    if plan.window:
        first, last = plan.window
        video_tail.extend([f"trim=start_frame={first}:end_frame={last}", "setpts=PTS-STARTPTS"])
        window_sample = quantize(first / fps, sample_rate)
        audio_tail.extend(
            [
                f"atrim=start_sample={window_sample}:end_sample={window_sample + plan.samples}",
                "asetpts=PTS-STARTPTS",
            ]
        )
    video_tail.append(
        "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
    )
    vf = "".join("," + item for item in video_tail)
    af = "".join("," + item for item in audio_tail)
    graph.extend(
        [
            f"{videos}concat=n={count}:v=1:a=0,settb=expr=1/({fps}),setpts=N{vf}[outv]",
            f"{audios}concat=n={count}:v=0:a=1{af}[outa]",
        ]
    )
    return ";".join(graph)
