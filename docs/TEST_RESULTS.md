# Test results

- Stage 0. `python spikes/feasibility.py --benchmark --fixtures .stage0-fixtures` exited 0 on the Windows reference build. The same run verified exact fixture pixels, orientation, A/V marker positions, caption raster output and raw pipe shutdown. See [feasibility results](FEASIBILITY_RESULTS.md).

- Stage 1. Locked Python 3.14 install, 7 CLI contract tests, Ruff lint, mypy and the executable doctor check passed locally. The repository contains Linux, macOS and Windows CI configuration. Hosted CI is pending a remote push.
- Stage 2. The locked suite passed 49 tests on Windows with Python 3.11.18 and 3.14.6. It includes eight injected persistence boundaries, an abrupt process exit after the journal flush, concurrent readers and writer conflict, external edits, checkout history, asset integrity, linked-path rejection, and a full session CLI test with PATH empty. Ruff lint, Ruff formatting and strict mypy passed. The source distribution and wheel built successfully.
- Packaged smoke test. Installed the built wheel in a fresh Python 3.14 virtual environment. The installed executable passed doctor, init --copy, and validate with the generated H.264/AAC fixture. Both the original and the session copy matched the original SHA-256.

## Stages 3–4

- Windows 11 reference host, FFmpeg/ffprobe 9.0.1. The locked suite passed all 65 tests on Python 3.14.6 (45.12 s) and 3.11.18 (45.39 s). Ruff formatting and lint passed. Strict mypy passed for 18 source files. Hosted CI remains pending.
- Stage 3 covered actual frame IDs across trim/cut, VFR repeats, zero-length rejection at the frame grid, rational mapping properties, overlapping speeds, orphaned points, clipped ranges, invalid media, HDR rejection, probe-cache repair and bounded duration parsing.
- Stage 4 covered output pixels and timing, silence synthesis, 90° rotation, 30000/1001 fps, tagged full-range to limited-range conversion, repeated plan hashes, source mutation before and during export, cancellation, timeout, bounded diagnostics and recovery after a journaled export.
- Packaged smoke test. The final wheel rendered the 2-second 160×96 10 fps FFV1/PCM counter fixture with the default vertical profile in 4.94 seconds. FFprobe reported 60 H.264 frames at 1080×1920, 30 fps, and 48 kHz stereo AAC. FFmpeg decoded both streams to completion. The timing is one end-to-end observation including CLI startup, probing, hashing and basic QA. Release throughput and p95 await the release benchmark.

## Stages 5–6

- All 78 tests passed on the Windows reference host with Python 3.14.6 (131.57 s) and 3.11.18 (132.27 s). Ruff and strict mypy passed. The source distribution and wheel built successfully.
- The packaged quick start ran through an installed wheel in a clean environment. It produced a 54-frame windowed preview, contact sheet and metrics, followed by an 81-frame strict export. Both exported streams decoded to completion. The caption safe-zone scan measured one visible cue with no boundary or glyph failure. A second strict export used a registered local Arial font and passed.
- Structural tests decoded expected source frame values after trim, cut, 1.5× and 2× playback. The 0.5× mute test verified four seconds of silent PCM. Effect tests compared windowed preview and full export, checked affine zoom composition and per-channel flash maxima, and retained earlier previews through retry.
- Release QA fixtures rejected black/frozen output and unsafe caption bounds in strict mode. Non-strict export wrote a failed manifest. Cache GC preserved the referenced probe and debug ZIP tests excluded source paths.
- The 60-second 1080p benchmark measured preview p50 5.12 s and nearest-rank p95 5.14 s over five samples. Strict landscape export took 37.95 s. Hardware and fixture details are in [Release A verification](RELEASE_A.md). Hosted Linux and macOS runs and the adversarial audit are still open.

## Adversarial audit verification

- All 85 tests passed on Windows on Python 3.14.6 (194.65 s) and 3.11.18 (196.06 s). Ruff formatting, Ruff lint and strict mypy passed.
- The rebuilt wheel passed the packaged quick start. The 81-frame edited export passed strict QA and decoded to completion. Its toolchain lock SHA-256 matched the authenticated manifest.
- `uv audit --locked` found zero known vulnerabilities or adverse project statuses in the checked Python packages for the Windows, Linux and macOS target resolutions. Native Linux and macOS runs remain open. See the [security review](SECURITY_REVIEW.md).
