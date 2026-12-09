# ADR 0003 — Ingest, timeline boundaries and first export

## Source contract

Use the first video stream with moving pictures and the first audio stream in a local MP4/MOV or Matroska/WebM file. FFmpeg applies display rotation before the fit operation. The reference path accepts progressive, square-pixel 8-bit SDR YUV, quarter-turn rotations, and mono, stereo or absent audio. Supported colour identifiers are BT.709, BT.470BG and SMPTE 170M. Untagged sources up to 576 coded lines use SMPTE 170M. Larger untagged sources use BT.709. Untagged YUV uses limited range, with full range for YUVJ formats. Colour assumptions are recorded in the probe and plan.

New sessions bind the normalized probe hash to revision one. The probe cache can be regenerated from the verified source. Older sessions can inspect and export their original source with an on-demand probe. Format probing has a local file protocol allowlist, a container allowlist, a 30-second deadline and a 1 MiB output limit.

## Timing

Times are rational seconds relative to the first presented video frame. Source intervals are half-open. Trim lists form a union within a step and intersect across steps. Cuts subtract from this result. Disjoint speed ranges split the remaining intervals. Segment durations accumulate exactly before rounding to the nearest output frame boundary, with ties forward. A time exactly at a timeline join maps to the following segment. The final endpoint and removed source points are unmapped.

CFR ingest uses the FFmpeg fps filter with a zero origin and nearest timestamp rounding. Each edited segment owns its share of the cumulative output grid. Frame lookup samples the centre of each frame's share of the segment on the conformed source grid. Source-range queries return half-open output frame spans. Point effects and named marks inside removed intervals produce an orphan diagnostic. A zoom crossing a removed interval reports clipping.

## Export transaction

Stage 4 captures an immutable revision, verifies the original bytes, and renders an unedited video with libx264 and stereo 48 kHz AAC. A mono track is duplicated to both channels. Missing audio produces silence. The graph preserves the audio stream's offset from the video start, then trims or pads to the planned sample count. The committed canvas controls output size and frame rate. Active editing steps require the Stage 5 executor.

The export writes into a temporary sibling, checks the result against the plan, rechecks the source and records the captured revision in the journal. Once that record commits, recovery can finish the directory rename. Process interruption before the journal commit can leave an unpublished temporary directory. The manifest and toolchain lock record the source, recipe and plan hashes, codec settings, runtime versions and dependency-lock identity.

## Review

The architect review kept the timeline compiler pure and the executor native. The security review identified unbounded probe output, full-range conversion, excessive intermediate dimensions in cover mode, stale sources, and publication interrupted after journaling. The implementation caps probe output, specifies colour range at scaling, crops before cover scaling, verifies source hashes twice and recovers a journaled export. Regression tests exercise the corresponding input and publication boundaries. The arbiter kept preview, edited rendering, strict QA, full media compatibility and release performance targets on their scheduled gates.

