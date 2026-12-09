# OpenEdit — Implementation Plan

**Version:** 2.0  
**Status:** Proposed execution plan  
**Companion documents:** `01_PRD_OpenEdit_Improved.md`, `02_TRD_OpenEdit_Improved.md`

---

## 1. Execution strategy

Build OpenEdit in dependency order. Prove the risky media assumptions before committing to a renderer architecture. Implement the smallest end-to-end vertical slice early: initialize a session, validate a recipe, render one preview, export one file, verify it, and recover the session after a simulated crash.

Do not start with ASR, presets, segmentation, GPU work or a large abstraction framework. Those features depend on a correct recipe, timeline, render and session model.

### Non-negotiable build rules

1. Work from the PRD and TRD requirement IDs. Every feature must have tests and an acceptance condition.
2. Keep the first implementation deliberately small. Prefer direct typed functions over generic plugin systems.
3. No unvalidated recipe value reaches an FFmpeg command or filtergraph.
4. No operation may render from a previous preview or final export.
5. A feature is not complete because it works on one sample video; it must pass synthetic fixtures and failure-path tests.
6. Do not optimize before measuring. Record benchmark inputs, hardware and output.
7. Every stage ends with a runnable project state and a clear go/no-go decision.

## 2. Dependency-ordered roadmap

```text
S0 Feasibility spikes
        |
S1 Project skeleton + doctor
        |
S2 Recipe + revision/session safety
        |
S3 Ingest + timeline compiler
        |
S4 First end-to-end renderer
        |
S5 Editing operations + preview loop
        |
S6 Captions + export QA + release hardening
        |
Release A MVP
        |
S7 ASR/VAD/audio automation + presets (Release B)
        |
S8 Segmentation quality gate + depth effects (Release C)
```

Do not advance a dependent stage when its upstream gate fails. Reduce or defer a feature rather than hiding an unresolved assumption.

## 3. Stage 0 — Feasibility spikes and architecture decisions

**Objective:** resolve the highest-risk unknowns with throwaway experiments before building production abstractions.

### Tasks

- Record target development OS, target release OS, CPU, RAM, storage and FFmpeg/ffprobe version/build configuration.
- Generate a tiny fixture set with FFmpeg: frame counter, colour chart, tone/beep markers, silence gaps, known rotation, odd dimensions and VFR sample.
- Probe the required FFmpeg filters/codecs and document capability results.
- Test an FFmpeg-only zoom/flash implementation against a Python frame-node alternative. Compare frame accuracy, visual quality, throughput and complexity.
- Measure raw-frame pipe throughput at 720p and 1080×1920. Record sustained throughput, CPU, memory, dropped frames and process shutdown behavior.
- Test constant speed at the proposed factor limits with audio. Verify pitch behavior, duration and sync. If no supported approach passes, narrow the speed range or defer speed.
- Test VFR-to-CFR conversion and rotation normalization with frame counters.
- Test colour conversion using a known colour chart. Establish HDR policy; default to explicit rejection unless a verified tone-map path passes.
- Test caption rendering with Latin, Devanagari, Tamil, CJK and RTL samples on the candidate libass/font stack. Record fallback and shaping defects.
- Check licences for proposed libraries, FFmpeg builds, fonts, models and sample media.

### Deliverables

- `docs/FEASIBILITY_RESULTS.md` with machine configuration, commands, results and unresolved limits.
- `docs/ADR/` with decisions for renderer path, speed/audio policy, colour policy, fonts and supported platforms.
- A generated fixture pack and expected timing/frame results.

### Exit gate

- One renderer route is selected for Release A.
- A/V sync and timeline policies are testable.
- Required FFmpeg capabilities are known.
- Unsupported formats are explicitly rejected.
- No unresolved blocker is hidden behind an assumed third-party behavior.

**If this stage fails:** remove the failing operation from Release A or choose the simpler verified path. Do not build the rest of the application around an unproven frame-pipe architecture.

## 4. Stage 1 — Repository, environment and CLI foundation

**Objective:** create a minimal, testable Python application with a dependable developer workflow.

### Tasks

- Create package structure matching TRD §3, but add modules only when needed.
- Select one CLI framework and one settings/config approach.
- Add dependency lockfile and reproducible development setup.
- Add `pytest`, formatting, linting, type checks and CI for the first supported OS.
- Implement `doctor` to locate FFmpeg/ffprobe, parse versions and probe required filters/codecs.
- Define the JSON success/error envelope and exit-code constants before adding commands.
- Ensure stdout is reserved for JSON when `--json` is enabled; diagnostics go to stderr.
- Add structured logging with redaction.

### Tests

- Missing FFmpeg, missing ffprobe, unsupported build and malformed version output.
- JSON output is valid and stdout contains no progress noise.
- Stable exit codes for usage and environment failures.

### Exit gate

A clean environment can install the project, run tests, invoke `openedit doctor --json`, and receive a useful capability report.

## 5. Stage 2 — Recipe schema and session persistence

**Objective:** make edits safe and reversible before implementing media effects.

### Tasks

- Implement Pydantic/domain models for the recipe, source, canvas, marks and operation envelope.
- Generate JSON Schema from the same authoritative models; do not hand-maintain a second schema.
- Implement canonical JSON serialization and SHA-256 recipe hashing.
- Implement session initialization and source fingerprinting.
- Implement immutable revision snapshots, append-only journal and current-head materialization.
- Implement the commit protocol, exclusive write lock and shared read lock.
- Implement recovery from crashes at every commit boundary.
- Implement `show`, `validate`, `undo`, `redo`, checkpoint set/list and `revert`.
- Implement external `edit.json` drift detection and explicit `recipe adopt`.
- Implement path normalization and asset registration primitives. Do not support arbitrary recipe paths for SFX/fonts.

### Tests

- Unknown schema/op/op-version and unknown parameter rejection.
- Canonical hash stability across whitespace/key-order changes.
- Revision parent/hash correctness.
- Crash injection before and after each commit step.
- Undo/redo returns the identical recipe hash.
- Concurrent writer conflict; shared readers see a consistent snapshot.
- Symlink/path traversal and external edit adoption tests.

### Exit gate

The application can create, validate, commit, undo, redo and recover a recipe without invoking FFmpeg. This stage must be stable before media operations begin.

## 6. Stage 3 — Media ingest and timeline compiler

**Objective:** convert source media and edit operations into an unambiguous timeline.

### Tasks

- Implement ffprobe JSON parsing and normalized probe serialization.
- Verify source SHA-256 before each render job.
- Implement source conform specification and hash.
- Apply rotation before scaling and crop/contain.
- Define rational canvas FPS and one frame quantization function.
- Implement trim intersection and cut subtraction over half-open source intervals.
- Implement non-overlapping constant-speed segmentation and timeline mapping.
- Implement source-time marks and orphan detection.
- Implement explicit mapping at all segment boundaries.
- Add `validate` warnings for effect ranges that cross a removed interval.
- Keep HDR unsupported unless Stage 0 produced a tested path.

### Tests

- Frame-counter fixtures validate exact kept/removed frames.
- Property-based timeline tests cover monotonicity, source/timeline round-trip on retained intervals, cut boundaries, speed factors and duration.
- VFR, rotation, odd-dimension, no-audio, mono/stereo and short-clip fixtures.
- Source hash mismatch must fail before render starts.

### Exit gate

For all supported source fixtures, the timeline compiler produces expected output frame counts and a correct, fully tested mapping. No renderer code may implement private timestamp rounding.

## 7. Stage 4 — First end-to-end rendering vertical slice

**Objective:** export one simple, unedited source correctly from an immutable revision.

### Tasks

- Implement the render plan data structure and canonical plan hash.
- Implement FFmpeg command construction using typed internal nodes and an argv list.
- Implement subprocess lifecycle, bounded stderr ring buffer, progress, timeout and cancellation.
- Implement source decode, conform and final encode for the default profile.
- Write to a temporary export directory; promote only after basic media checks pass.
- Record export manifest and lockfile.
- Implement source pre/post hash checks.
- Keep the output path independent of the source path.

### Tests

- Output opens and has expected dimensions, frame rate, duration and streams.
- Source hash is unchanged.
- No `shell=True` usage exists in render code.
- Interrupted process leaves no promoted partial export.
- Repeated export from the same source/recipe produces the same plan hash.

### Exit gate

A user can initialize a session and export an unedited clip. This is the first full vertical slice and should be merged before adding effects.

## 8. Stage 5 — Structural operations and preview loop

**Objective:** deliver the non-destructive editing workflow.

### Tasks

- Implement `trim` and `cut` in the structural timeline stage.
- Implement constant `speed` only if Stage 0 timing/audio tests passed; otherwise defer it and keep schema disabled.
- Implement `zoom` and `flash` using the Stage 0 selected renderer path.
- Implement per-stage stable order and operation conflict checks.
- Implement stage/preview/keep/discard/retry state transitions.
- Store each preview attempt independently with recipe hash and plan hash.
- Add window selection, pre-roll and frame-accurate seek behavior.
- Generate contact sheets and structured metrics.
- Implement step list/show/update/toggle/remove.
- Implement preview of head revision plus staged operation; never mutate committed recipe during preview.

### Tests

- Discard and preview do not alter the committed recipe hash.
- Keep creates exactly one new revision.
- Retry creates a new attempt and retains prior attempt diagnostics.
- Undo/redo of operations restores identical recipe hashes.
- Windowed preview frame count and effect location match full-render reference frames.
- Multiple zoom/flash behavior matches the declared composition rules.

### Exit gate

A user can edit a clip using trim/cut and the supported visual operations, preview each change, keep/discard/retry, undo and redo. Every state transition is covered by tests.

## 9. Stage 6 — Captions, export QA and Release A hardening

**Objective:** produce a useful first release with safe captions and verified exports.

### Tasks

- Implement `transcript import <file> --timebase src|tl`; normalize cues into a session-owned, content-addressed source-time artifact.
- Implement `transcript show` and validation for malformed/overlapping cue ranges.
- Implement timeline retiming for captions and drop text in removed regions only with the explicit configured policy and a warning.
- Implement ASS generation with dedicated escaping and no user-controlled style override syntax.
- Register fonts as assets and report fallback behavior.
- Implement initial vertical and landscape profiles.
- Implement QA for stream presence, codec/profile, dimensions, frame count, duration, sync, black/frozen frames and caption safe-zone.
- Implement strict QA mode and clear diagnostics.
- Add cache status/GC, debug bundle and release docs.
- Run the full supported OS/FFmpeg compatibility matrix.
- Add end-to-end quick start and sample project.

### Tests

- Hostile subtitle strings cannot inject ASS overrides or FFmpeg options.
- Complex-script tests pass for every claimed supported language; unsupported shaping reports a warning/error.
- Captions remain aligned across trim/cut/speed fixtures.
- Strict export fails on each intentionally broken QA fixture.
- Cache GC preserves current revision, in-progress previews and export dependencies.

### Release A exit gate

- All Must requirements in PRD Release A are either implemented and tested or explicitly removed from the release scope.
- All synthetic fixture tests pass.
- Source integrity, recovery, security and export QA gates pass.
- `doctor`, quick start, schema and agent guide are complete.
- Performance results are published with the exact tested machine and fixture profile.

## 10. Stage 7 — Creator automation (Release B)

**Objective:** introduce ML and automation only after the manual recipe/render flow is stable.

### 7.1 Transcript and ASR

- Add explicit `models fetch` with a trusted pinned digest and licence record.
- Add optional faster-whisper backend and configurable model/language selection.
- Store word timestamps and confidence in source time as an immutable analysis artifact.
- Permit text correction without changing timings; timing changes require explicit edit commands.
- Mark transcript text untrusted in JSON and documentation.

**Gate:** test word timing on a labelled clip set and confirm model memory/runtime/licence acceptability.

### 7.2 VAD and dead-air proposals

- Combine VAD regions with ASR word timing and minimum pause/breath padding.
- Include previous/next words, detected pause duration and a confidence/explanation field.
- Never automatically commit a proposed cut.
- Require review/selection; accepted cuts become ordinary `cut` steps.

**Gate:** measure word truncation and false-cut rate on representative speech, music-bed and intentional-pause fixtures. If false cuts exceed the agreed threshold, keep the feature suggestion-only or defer it.

### 7.3 Audio and speed ramps

- Add two-pass loudness measurement/application. Document that it performs separate analysis and final encode passes but still produces only one final lossy output.
- Add registered SFX, explicit gain, limiter and optional ducking.
- Define ramp rate as playback multiplier over source time, integrate the rate curve to obtain timeline duration, and split to bounded segments only after mathematical tests.
- Validate ramp audio time-stretch and A/V drift before exposing the operation.

**Gate:** integrated loudness/true peak and sync fixtures pass. Ramps remain disabled until duration and sample mapping are correct.

### 7.4 Presets and marks

- Add user marks and optional beat grid with confidence.
- Add `talking_head` preset only after ASR/VAD/captions exist.
- Add `velocity` only after speed ramps, SFX and reliable marks/beat detection exist.
- Expand presets into explicit steps at apply time, recording preset name/version; never resolve a live preset during export.

**Gate:** preset preconditions reject missing data; applying a preset produces inspectable steps and can be undone as a group.

## 11. Stage 8 — Segmentation and depth effects (Release C)

**Objective:** ship subject-aware effects only when they meet measurable quality and licensing requirements.

### Tasks

- Define a small `Segmenter` interface after selecting candidate models.
- Benchmark on a labelled creator-footage fixture set: mask IoU, boundary F-score, temporal flicker, no-subject rate, latency and memory.
- Verify model redistribution and usage licence.
- Cache masks lazily at reduced resolution, in bounded chunks, keyed by source hash, conform hash, segmenter id/version/hash and chunk index.
- Store masks without pickle; validate shapes, dtypes and checksums on read.
- Add mask quality reports and explicit failure policy.
- Implement `silhouette_flash` first; evaluate `caption_behind_head` separately because face/head localization and text visibility add independent failure modes.

### Exit gate

A model must meet all pre-agreed quality/latency/licence thresholds on held-out footage. If no candidate passes, do not ship mask effects. A clean no-go decision is a valid outcome.

## 12. Test and release strategy

### Continuous integration gates

- Unit tests for recipe, planner, timeline and utility logic on every change.
- Synthetic media tests for any edit/render behavior.
- Security tests for every new input path or text field.
- State crash/concurrency tests for session changes.
- Compatibility tests for every declared OS/FFmpeg build.
- Performance benchmarks on designated milestone builds; record rather than guess.

### Release checklist

- [ ] PRD Must requirements for this release mapped to tests.
- [ ] TRD decisions and ADRs updated to match actual implementation.
- [ ] No open Blocker/High defect.
- [ ] Schema examples validate with the shipped schema.
- [ ] Export manifest records source, recipe, plan and toolchain hashes.
- [ ] Source file is unchanged after test renders.
- [ ] Recovery test passes on a clean workspace copy.
- [ ] Hostile recipe, path and subtitle tests pass.
- [ ] Documentation includes supported formats, limitations and capability checks.
- [ ] Dependency/model/font/SFX licence inventory is complete.
- [ ] Benchmark report includes fixture, machine, p50/p95 and known bottlenecks.

## 13. Definition of done for an operation

An operation is not complete until all of the following are true:

1. It has a schema entry with explicit types, units, ranges and version.
2. It has clear source-time/timeline semantics and documented conflict behavior.
3. It is included in the render planner with stable ordering.
4. It can be staged, previewed, retried, kept, disabled, updated and undone.
5. It has at least one synthetic fixture with a deterministic expected result.
6. It has hostile-input and resource-limit tests where relevant.
7. Its preview and final export use the same operation semantics.
8. It emits actionable warnings/errors and contributes metrics where appropriate.
9. It has no unverified third-party assumption hidden in its implementation.

## 14. Risk register

| Risk | Probability / impact | Early signal | Mitigation |
|---|---|---|---|
| Hybrid pipe too slow | Medium / High | Low throughput, high memory or CPU saturation in S0 | Choose FFmpeg-native operation or narrow scope |
| Timeline boundary bugs | Medium / Critical | Frame counter off-by-one or orphan anchor mismatch | Rational mapping, half-open intervals, property tests |
| Speed audio mismatch | High / High | Beep drift or pitch change | Defer speed if S0 cannot prove it |
| FFmpeg build variance | Medium / High | Filter/codec missing on CI runner | `doctor`, pinned reference builds and compatibility matrix |
| External source mutation | Medium / High | Pre/post hash mismatch | Fail export; support `init --copy` |
| Subtitle injection/garbling | Medium / High | Hostile text breaks render or changes styling | Dedicated escaping, shaping fixtures and font registration |
| ASR/VAD false edits | High / Medium | False cut or word truncation | Proposal-only workflow and review gate |
| Segmentation fails quality gate | Medium / Medium | Poor edge/flicker metrics or unacceptable licence | Keep effects gated; no dependency on them for MVP |
| Scope creep | High / High | Advanced features begin before vertical slice works | Enforce stage exit gates and release boundaries |

## 15. Suggested repository milestones

Use milestone names rather than calendar estimates because team size and available hardware are not specified.

| Milestone | Completion evidence |
|---|---|
| M0 — Feasibility signed off | Feasibility report and ADRs approved |
| M1 — CLI foundation | Installable project, CI, working doctor and JSON contract |
| M2 — Session safety | Recipe revisions, journal, locks, crash recovery and undo/redo tests |
| M3 — Timeline compiler | Probe, conform policy, structural EDL and property tests |
| M4 — First export | Unedited source to verified export, manifest and lockfile |
| M5 — Preview/edit loop | Stage/preview/keep/discard/retry and core operations |
| M6 — MVP release | Captions, QA, docs, security and compatibility gates |
| M7 — Creator automation | ASR/VAD/audio/presets pass their own gates |
| M8 — Depth effects | Segmentation gate passes and first mask effect is stable |

## 16. Agent build instructions

When an AI coding assistant implements this plan:

- Read the PRD and TRD before changing code; use their requirement IDs as the source of truth.
- Implement only the current stage. Do not jump ahead to ML, masks or presets.
- Inspect the existing repository before creating files or replacing architecture.
- Make the smallest coherent change, run the relevant tests, inspect failures and fix root causes.
- Do not invent APIs or dependency behavior. Confirm it with a small executable spike and record the result.
- Do not use mock success paths in production code. Mocks are confined to tests.
- Do not add dependencies for functionality already provided by the standard library or an existing dependency unless there is a measurable reason.
- Do not silently suppress exceptions, skip failing fixtures or weaken tests to obtain a green run.
- Update docs, schemas, tests and ADRs whenever behavior changes.
- At the end of each stage, report: files changed, requirements completed, tests run, test results, unresolved risks and the exact next stage. Do not claim a stage is complete while its exit gate is failing.
