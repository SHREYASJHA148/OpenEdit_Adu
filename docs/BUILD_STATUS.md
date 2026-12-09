# OpenEdit build status

| Stage | Requirements and acceptance evidence | Status |
| --- | --- | --- |
| 0 | TRD §§6–11, implementation plan §3. Generated fixtures prove conform, frame selection, effects, speed and caption capability. | Pass |
| 1 | FR-005, FR-063. Locked install, real doctor checks, JSON and exit-code contract, lint and CI. | Pass (local) |
| 2 | FR-010–017, FR-064. Authoritative schema, session safety and crash recovery. Tested without FFmpeg. | Pass (local) |
| 3 | FR-002–004, FR-006, FR-030–032, FR-036. Probe, conform policy and timeline boundary tests. | Pass (local) |
| 4 | FR-001, FR-060, NFR-D1 and NFR-Q1. Verify an export from original source and a stable plan hash. | Pass (local) |
| 5 | FR-020–024, FR-030–034. Verify preview and the non-destructive state machine. | Pass (local) |
| 6 | FR-035, FR-061–062, FR-065–067. Captions, strict export QA, cache and release hardening. | Pass (local, matrix pending) |

Stages 3–4 reached the second model handoff. Stage 5 begins with editing operations and preview.





Stage 2 adversarial review covered schema coercion, out-of-bounds and malformed input, source rebind, registry checksums, journal corruption, revision hashes, interrupted materialization, stale candidates, and OS-backed locking. Boolean operation versions, overflowing JSON float literals, and linked internal files are covered by regression tests. Replay time grows with history size. Release benchmarks and native hosted CI remain open.
