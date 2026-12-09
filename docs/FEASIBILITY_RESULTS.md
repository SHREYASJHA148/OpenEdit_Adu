# Stage 0 feasibility

Reference run on Windows 11 Home, Python 3.14.6, Intel Core i5-13420H (8 cores, 12 threads), 15.70 GiB usable RAM, NTFS workspace on the Windows host. FFmpeg and ffprobe both reported Gyan 9.0.1 Essentials, built with GCC 16.1.0, GPL version 3 enabled, libx264, libass, FreeType, FriBidi, HarfBuzz, Fontconfig and libzimg. FFmpeg and Windows fonts are external prerequisites. OpenEdit distributes none of those binaries or fonts. The fixture media and timed text are synthetic.

Reproduce with `python spikes/feasibility.py --benchmark --fixtures .stage0-fixtures`. The command checks expected results and writes the generated media, ASS/PNG pairs and observed JSON. Use a new output directory for each retained run.

| Experiment | Observed result |
| --- | --- |
| Ingest/export | FFV1/PCM source → 20-frame H.264/AAC MP4. Probe reported two audio channels. Odd 65×49 silent and mono 48 kHz sources probed correctly. |
| Exact structural selection | Keeping source frames 2–5 and 9–14 yielded luma counters 40, 48, 56, 64, 96, 104, 112, 120, 128, 136. |
| VFR conform | Removing input frames 2, 3 and 8 gave CFR repeats of 1, 1 and 7 respectively, at the same 20-frame duration. |
| Rotation | 90° display matrix transformed the white top-left quadrant to the bottom-left and swapped 160×96 to 96×160. |
| Colour | Full-range black and white mapped to luma 16 and 235. BT.601 matrix test mapped red to BT.709 YUV 62/102/240, within two code values. PQ/BT.2020 and 10-bit metadata was observable in ffprobe. |
| Speed | 0.5× returned 40 frames and beep centres at 0.9707/2.9762 s, estimated 425.6/436.2 Hz. 2× returned 10 frames and centres 0.2449/0.7472 s, estimated 424.6/426.9 Hz. Input was 440 Hz. Stream duration delta met the 1024-sample tolerance. |
| Effects | Composed zoom changed corner luma from 16 to 49 during frames 2–3 and returned to 16. Red/green flash overlap produced RGB (255,127,0) and (127,255,0) on the expected frames. |
| Subtitle capability | Complex shaping reported HarfBuzz. Latin, Devanagari, Tamil, Simplified Chinese and Arabic produced visible pixels with Arial, Nirmala UI and Microsoft YaHei and zero unresolved glyphs in the log. Ink and font diagnostics verify capability on this machine. Language coverage still requires visual regression in Stage 6. |

One 90-frame BGR24 null-sink run per size. Memory figures describe the Python frame buffer. Process RSS and full release throughput remain open measurements.

| Resolution | Native wall time | Python round-trip | Pipe throughput | Python CPU | Frame buffer | Dropped frames |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1280×720 | 1.409 s | 1.505 s | 59.8 fps | 1.109 s | 2,764,800 B | 0 |
| 1080×1920 | 1.401 s | 2.684 s | 33.5 fps | 1.766 s | 6,220,800 B | 0 |

Both producer and consumer exited successfully. This measures a passthrough with generated input and no delivery encode. Performance targets and RSS stay open for the release benchmark.

Architect review selected native filters and delivery encoding. Red-team review found that a synthesized FFV1 HDR fixture needed frame-level colour tags in addition to encoder options, and that font discovery alone cannot prove shaping quality. The fixture now asserts PQ/10-bit metadata independently of FFmpeg command success. The arbiter accepted the renderer route and kept font coverage, continuous speed-factor synchronization, NTSC rates and performance under production load as dependent-stage acceptance work.

