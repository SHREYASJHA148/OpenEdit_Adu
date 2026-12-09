# OpenEdit Release A verification

The Windows implementation and packaged command line have local acceptance evidence. The adversarial review and dependency audit are recorded in the [security review](SECURITY_REVIEW.md). Hosted Linux and macOS matrix runs remain open before release publication.

| Requirements | Evidence |
| --- | --- |
| FR-001–006 | Ingest fixtures, doctor tests and source integrity checks in export tests |
| FR-010–017 and FR-064 | Recipe/schema tests, session history, locking and recovery tests |
| FR-020–024 | Stage, discard, retry and keep tests, full and windowed preview fixture, contact sheet and metrics checks |
| FR-030–034 | Structural frame-counter tests at 1×, 1.5× and 2×, 0.5× duration and muted audio, overlapping zoom and flash pixel tests |
| FR-035 and FR-065 | SRT/VTT parser, cut retiming, plain-text escaping, safe-zone QA, registered font capability and untrusted-text metadata |
| FR-036 | Marks in recipe schema, orphan diagnostics and source-time flash resolution |
| FR-060–063 | Packaged quick start, strict black/freeze and caption checks, repeat plan hash and JSON envelope tests |
| FR-066–067 | Cache reference preservation and redacted diagnostic ZIP tests |

Word-level cut guards apply when a word transcript exists. Release A imports cue-level text only. The optional interactive REPL, ASR, unsupported script shaping, speed ramps and mask effects are outside this release scope. See the [release ADR](ADR/0004-release-editing-and-qa.md).

## Reference performance

Windows 11 build 26300, Intel Core i5-13420H with 8 cores and 12 threads, 15.7 GiB reported physical memory, Python 3.14.6, and FFmpeg/ffprobe 9.0.1 Gyan Essentials. The 60-second fixture was synthetic 1920×1080 H.264 at 30 fps. A 2-second zoom produced a 4-second preview at 960×540. A strict landscape export produced 1,800 frames and silent stereo AAC.

| Metric | Result |
| --- | ---: |
| Preview p50 | 5.12 s |
| Preview p95, nearest rank over five runs | 5.14 s |
| Strict full export | 37.95 s |
| End-to-end delivery throughput | 47.43 frames/s |

Preview timings include CLI startup, source fingerprinting, conform, encoding, contact sheet and basic checks. Export includes the separate decode QA pass. Five preview samples characterize this fixture and machine. Reproduce the measurements with `uv run python spikes/benchmark_release.py benchmark`.
