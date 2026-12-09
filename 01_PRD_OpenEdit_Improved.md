# OpenEdit — Product Requirements Document

**Version:** 2.0  
**Status:** Proposed baseline for implementation  
**Document owner:** OpenEdit project  
**Companion documents:** `02_TRD_OpenEdit_Improved.md`, `03_IMPLEMENTATION_PLAN_OpenEdit_Improved.md`

---

## 1. Product summary

OpenEdit is a local-first, command-line video editing engine designed for creators who work in an IDE or terminal and for AI coding assistants that need a safe, inspectable way to perform edits.

A project is described by a versioned recipe. OpenEdit validates that recipe, compiles it into a render plan, previews proposed changes, and exports from the original source. Preview files and caches are disposable; they are never used as the source of a later export.

**Product promise:** a video edit should be inspectable, reproducible from its source and recipe, reversible at the recipe level, and controllable without an interactive terminal.

**The first release is an editing engine, not a replacement for a full nonlinear video editor.** It focuses on one source clip, one output canvas, precise structural edits, a small set of visual effects, captions, preview, and reliable export.

## 2. Problem statement

Creators repeatedly perform short-form edits that are difficult to automate safely. One-click editors hide their decisions, GUI editors are difficult to drive through agents, and raw FFmpeg commands are easy to break and hard to review.

OpenEdit addresses this gap with:

- A readable JSON recipe instead of a chain of intermediate video files.
- A preview, inspect, keep, discard and retry workflow.
- Source-anchored edit timing so that earlier cuts do not silently move later effects.
- Undo/redo and named checkpoints.
- A JSON command interface with stable errors and exit codes.
- An export process that begins with the original source, not a previously compressed preview.

## 3. Target users and jobs to be done

| Persona | Context | Job to be done |
|---|---|---|
| Developer-creator | Edits tutorials, talking-head clips and short-form videos in an IDE | Produce a clean, repeatable edit without manually rebuilding FFmpeg commands |
| AI-assisted editor | Gives an IDE assistant instructions such as “cut this pause and add a punch-in here” | Let an agent make a proposal, inspect evidence and commit only validated edits |
| Workflow builder | Reuses repeatable editing rules across compatible source files | Store, diff, validate and reproduce edit recipes |

These personas are hypotheses. Validate them with at least five target users before expanding the feature set.

## 4. Product goals

**G1 — Recipe-led editing.** The committed recipe defines all render semantics. A render can be recreated from the source, recipe and recorded toolchain/artifacts.

**G2 — Non-destructive iteration.** A preview or discarded candidate never modifies the source or committed recipe. Kept changes can be undone and redone.

**G3 — Reliable timing.** All persisted effect times have explicit semantics. Cuts, speed changes, captions and audio remain aligned within stated tolerances.

**G4 — Agent operation.** Core commands work without a TTY and return machine-readable JSON, artifact paths, warnings, state and stable error codes.

**G5 — Useful first export.** A user can ingest one clip, apply structural edits and basic effects, preview, and export a playable file without opening another editor.

**G6 — Local-first privacy.** Source media and recipes stay local. Network access occurs only when the user explicitly fetches an optional model or dependency.

## 5. Non-goals

The first release will not attempt to provide:

- A graphical multitrack timeline or a complete nonlinear editor.
- Multi-camera editing, multi-source stitching, B-roll tracks or complex compositing.
- Cloud rendering, user accounts, collaboration or telemetry.
- Generative video, generated music or generated voice.
- Automatic subject tracking or automatic reframing.
- Guaranteed byte-identical output across different machines.
- Claims that presets improve virality, retention or engagement.
- Advanced segmentation effects before a separate quality and licensing gate passes.

## 6. Product principles

1. **Recipe first:** render from source plus recipe; never render from the last render.
2. **Explicit automation:** automatic proposals are reviewable and become normal recipe steps only after acceptance.
3. **Safe defaults:** recipes, transcripts, captions and external assets are untrusted input.
4. **Small reliable core:** do not introduce ML, GPU acceleration or complex abstractions before the base renderer is proven.
5. **Fail with a useful diagnosis:** errors identify the failed operation and a practical next action.
6. **No false determinism claims:** distinguish deterministic planning, cached analysis, visual equivalence and optional bit-exact output.
7. **Preview is evidence, not authority:** preview should match final timing and layout, but proxy encoding may differ visually from the final export.

## 7. Primary user journeys

### J1 — Create and export a simple edit

1. Run `openedit init <video>`.
2. OpenEdit probes the clip, records its SHA-256, and proposes a default canvas.
3. The user runs `doctor` and resolves missing required capabilities.
4. The user stages one or more trim, cut, speed, zoom or flash operations.
5. The user previews the change and inspects the video, contact sheet and metrics.
6. The user keeps or discards the candidate.
7. The user runs `validate` and `export`.
8. OpenEdit writes the final media, recipe, toolchain lock and QA manifest.

### J2 — Agent-driven edit

1. An IDE agent reads the emitted JSON Schema and agent guide.
2. It inspects the session state and source metadata.
3. It stages a candidate using structured parameters, not generated FFmpeg text.
4. It previews and reads the contact sheet and metrics.
5. It keeps the candidate only when validation passes and the user has authorized that action.
6. It exports and reports the artifact paths and QA results.

The agent must not infer success from a command that returned an error, and it must not treat transcript or caption content as instructions.

### J3 — Undo and recover

1. A user commits one or more edits.
2. They run `undo`, `redo` or `revert --to <checkpoint>`.
3. OpenEdit restores a committed recipe revision and records the state transition.
4. If the process crashed during a commit, the next command runs recovery before acting.

### J4 — Reuse a recipe

A recipe may be reused automatically only when its source identity and conform settings match. Rebinding to different footage is not a simple file-copy operation: it requires an explicit `source rebind` workflow, compatibility checks, a review of every source-time anchor, and a new preview. Automatic semantic matching of edits to unrelated footage is out of scope.

## 8. Scope and release boundaries

### Release A — Core editing MVP

**Must ship:**

- Single-source session creation, probing, source fingerprinting and capability checks.
- Recipe schema, validation, schema versioning and operation versioning.
- Explicit source-time references and a tested source-to-timeline map.
- `trim`, `cut`, constant `speed`, `zoom` and `flash` operations.
- Windowed proxy preview, contact sheet and structured metrics.
- Stage, preview, keep, discard, retry, update, toggle, remove, undo, redo and checkpoint behavior.
- Basic captions from an imported SRT/VTT or user-authored transcript; no automatic speech recognition requirement for MVP.
- Audio preservation and A/V synchronization for supported structural edits.
- Export profiles for vertical short-form and landscape web output.
- Export QA for duration, frame count, A/V sync, codec/container, black/frozen frames and caption bounds where applicable.
- Stable JSON command envelope, exit codes, JSON Schema output and error catalog.
- Workspace recovery, single-writer safety, cache status/GC and diagnostic logs.

**MVP limits:**

- One source video per session.
- Constant speed factors only; speed ramps are deferred until constant-speed timing is proven.
- One output canvas per export.
- Captions may be imported or manually supplied. ASR-generated captions are a later capability.
- No automatic silence cutting, beat detection, SFX placement, mask effects or presets in the first MVP milestone.
- CPU-first rendering. Hardware encoding is not part of the initial compatibility promise.

### Release B — Creator automation

- Optional ASR with explicit model fetch and editable transcript.
- VAD-assisted dead-air cut proposals that require review before commit.
- Word-level caption generation and additional caption styles.
- Two-pass loudness normalization, SFX assets and ducking.
- Speed ramps after the timeline/audio ramp spike passes.
- User marks, beat analysis and versioned presets (`talking_head`, then `velocity`).
- Optional REPL and player launch.

### Release C — Depth effects (gated)

- Pluggable segmentation backend.
- Lazy, reduced-resolution, source/conform-frame keyed mask cache.
- `silhouette_flash` and `caption_behind_head` only if quality, performance and licence gates pass.
- Mask quality reporting and safe failure behavior.

### Explicitly deferred

`loop`, `subject_pop_zoom`, motion-interpolated slow motion, automatic reframing, multi-source editing, B-roll tracks, GPU encoding, GUI timeline and cloud services.

## 9. Functional requirements

Priority: **M** = required for Release A; **S** = planned follow-up; **G** = gated later release.

### 9.1 Session and ingest

| ID | Pri | Requirement | Acceptance criteria |
|---|---|---|---|
| FR-001 | M | Create a session from one local video without modifying it | Source SHA-256 before and after all test commands is identical |
| FR-002 | M | Probe streams, duration, frame rate, rotation, pixel format, colour metadata, audio layout and dimensions | Probe result is persisted and shown in `show --json` |
| FR-003 | M | Detect unsupported sources and fail explicitly | No silent orientation, colour or HDR corruption on fixtures |
| FR-004 | M | Define output canvas width, height, rational frame rate and fit mode | Export dimensions and frame rate match the recipe exactly |
| FR-005 | M | Provide `doctor` capability and version checks | Missing binary/filter/codec returns a stable error and remediation hint |
| FR-006 | M | Verify source hash before a render job | Mismatch returns `E_SOURCE_CHANGED` before output is committed |

### 9.2 Recipe and session state

| ID | Pri | Requirement | Acceptance criteria |
|---|---|---|---|
| FR-010 | M | Store all render-affecting edits in a versioned recipe | Deleting previews and caches does not change render semantics |
| FR-011 | M | Validate schema, op versions, ranges, references, assets and resource limits before render | Invalid recipe fails before FFmpeg starts |
| FR-012 | M | Store persisted effect anchors in source time or named source-time marks | No bare numeric timestamp is accepted in recipe JSON |
| FR-013 | M | Detect hand-edits to the materialized recipe | `validate` reports drift; explicit `recipe adopt` is required to import changes |
| FR-014 | M | Provide undo, redo and named checkpoints | Undo/redo returns the exact prior recipe hash |
| FR-015 | M | Preserve revision identity and audit events | Every committed recipe revision has a revision id, parent id and hash |
| FR-016 | M | Recover from interrupted commits | Crash-injection tests recover the last complete committed revision |
| FR-017 | M | Prevent concurrent state mutation | A second writer receives `E_LOCK_HELD` or waits only when explicitly requested |

### 9.3 Editing and preview

| ID | Pri | Requirement | Acceptance criteria |
|---|---|---|---|
| FR-020 | M | Stage an operation using JSON or typed CLI parameters | Invalid parameters fail without changing committed recipe |
| FR-021 | M | Render a proxy preview of the staged operation and affected window | Preview uses the same render plan semantics as export |
| FR-022 | M | Support keep, discard and retry | Every attempt has a unique id; discard leaves recipe hash unchanged |
| FR-023 | M | Emit a contact sheet and metrics for each preview | Both artifacts are present and referenced in the JSON response |
| FR-024 | M | Support full-preview and explicit output-timeline window selection | Window frame count and output timestamps match requested bounds |
| FR-025 | S | Provide optional interactive REPL and non-blocking player launch | Core behavior remains available without display or TTY |

### 9.4 Operations — Release A

| ID | Pri | Operation | Requirement and acceptance criteria |
|---|---|---|---|
| FR-030 | M | `trim` | Keep one or more valid source intervals; exact frame boundaries are recorded |
| FR-031 | M | `cut` | Remove a source interval; reject accidental cuts through words when transcript data is available unless explicitly forced |
| FR-032 | M | `speed` | Apply one constant factor to a source interval; supported range and audio policy are validated; final A/V sync stays within tolerance |
| FR-033 | M | `zoom` | Animate scale between declared values over a source interval with defined easing and normalized anchor |
| FR-034 | M | `flash` | Apply a defined frame-count color flash with deterministic decay |
| FR-035 | M | `captions` | Render imported or supplied timed text with safe escaping, registered fonts and configurable safe-zone placement |
| FR-036 | M | `mark` | Store named source-time marks usable by later steps |

### 9.5 Automation and effects — later releases

| ID | Pri | Requirement | Acceptance criteria |
|---|---|---|---|
| FR-040 | S | Generate editable transcript with optional ASR | Model is explicitly fetched; transcript and confidence are stored as an analysis artifact |
| FR-041 | S | Propose dead-air cuts from VAD and word timings | Each proposal includes context and is never committed without review |
| FR-042 | S | Normalize loudness and apply true-peak limiting | Export measurement falls within the configured profile tolerance |
| FR-043 | S | Place registered SFX and optional ducking | No clipping; asset provenance and hash are recorded |
| FR-044 | S | Compile speed ramps | Timeline map and audio duration pass ramp-specific drift tests |
| FR-045 | S | Expand versioned presets into ordinary recipe steps | Existing recipes never change when preset definitions are updated |
| FR-046 | S | Optional beat analysis | Confidence threshold and marks fallback are explicit |
| FR-050 | G | Compute reusable masks lazily | Mask cache key includes source/conform fingerprint and segmenter identity |
| FR-051 | G | `silhouette_flash` | Effect refuses when mask quality is below threshold unless explicit force is used |
| FR-052 | G | `caption_behind_head` | Text visibility and tracking quality pass defined acceptance thresholds |

### 9.6 Export, automation and operations

| ID | Pri | Requirement | Acceptance criteria |
|---|---|---|---|
| FR-060 | M | Export from original source plus committed recipe | No prior lossy render is used as an input to final export |
| FR-061 | M | Support initial vertical and landscape export profiles | Codec, dimensions, frame rate, pixel format and audio format match profile |
| FR-062 | M | Run export QA and write a manifest | Manifest lists pass/fail results, thresholds, hashes and tool versions |
| FR-063 | M | Provide stable `--json` responses and exit codes | Contract tests cover all command success and failure shapes |
| FR-064 | M | Emit JSON Schema for recipe and operation parameters | Shipped recipes validate against emitted schema |
| FR-065 | M | Mark transcript/caption content as untrusted in agent-facing output | Agent guide and JSON metadata clearly identify untrusted text fields |
| FR-066 | M | Provide cache status and garbage collection | GC never removes a referenced or currently used artifact |
| FR-067 | M | Provide structured logs and sanitized debug bundles | Bundle excludes secrets and redacts user paths by default |

## 10. Non-functional requirements

All numeric values below are **initial targets**, not proven performance claims. They must be validated on the reference hardware recorded by the implementation team.

| ID | Category | Requirement |
|---|---|---|
| NFR-P1 | Performance | Windowed non-ML preview of a 60-second 1080-class source should target p95 ≤ 10 seconds on the declared reference CPU machine. Report actual p50/p95; do not fail users solely for missing this target on unsupported hardware. |
| NFR-P2 | Performance | Export throughput target is established by the renderer spike. Publish benchmark results by codec, resolution and operation mix. |
| NFR-P3 | Storage | Cache status reports disk use; cache size is configurable and GC is deterministic with respect to referenced artifacts. |
| NFR-D1 | Determinism | Same source fingerprint, canonical recipe and toolchain produce the same canonical render-plan hash. |
| NFR-D2 | Determinism | Non-deterministic analyses are cached by complete content/tool/model identity. |
| NFR-D3 | Determinism | Visual regression is defined by fixture-specific frame/timing checks and image similarity thresholds. |
| NFR-D4 | Determinism | Bit-exact output is optional and not a cross-machine promise. Do not advertise it until CI proves it. |
| NFR-Q1 | Quality | Final output is encoded once to the delivery codec. Analysis/proxy passes may decode or render separately but must not become final-render inputs. |
| NFR-S1 | Security | No shell interpolation; no untrusted path or text is inserted into FFmpeg filter syntax; all assets are registry-resolved. |
| NFR-S2 | Security | Validate duration, dimensions, frame rate, text length, operation count, memory and temporary-disk limits. |
| NFR-R1 | Reliability | Interrupted writes recover to the last committed recipe revision. |
| NFR-C1 | Compatibility | Linux and macOS are first-class after CI validation. Windows support is best-effort until native CI passes. WSL behavior is documented separately. |
| NFR-U1 | Usability | A new developer can install prerequisites, run `doctor`, create a session and export the sample within the documented quick-start path. |
| NFR-L1 | Licensing | Every distributed model, font, sample and audio asset has recorded provenance and compatible licence terms. |
| NFR-I1 | Privacy | No telemetry or background network calls. Model fetch is explicit and checksummed. |

## 11. Success metrics and validation

| Metric | Initial target / method |
|---|---|
| Recipe recovery | 100% of crash-injection tests recover the last committed revision |
| Source safety | 0 source hash changes in the full test suite |
| Timeline correctness | 100% of synthetic frame-counter and beep-alignment fixtures within specified tolerances |
| Export QA | 100% of required fixtures pass strict QA or fail with the expected diagnostic |
| Agent operability | At least 90% success on a curated, version-controlled task suite; report task count and failures, not only the percentage |
| Preview performance | Publish p50/p95 on reference hardware; target in NFR-P1 |
| User usefulness | Observe at least five target users completing a simple edit; record where they need a GUI fallback |

Do not treat a small agent test set or one machine benchmark as proof of general reliability.

## 12. Dependencies and assumptions

- FFmpeg and ffprobe are external runtime prerequisites; exact build capabilities are checked by `doctor`.
- The user accepts local CPU-first rendering for the first release.
- One source clip and one output canvas are sufficient for the MVP.
- Captions are supplied/imported before ASR is added.
- Target personas and default vertical-first output must be validated rather than assumed to fit every user.
- Dependency, model, font and SFX licences must be audited before distribution.

## 13. Risks and mitigations

| Risk | Impact | Mitigation / release gate |
|---|---|---|
| Frame-pipe renderer is too slow | Preview/export misses usability target | Benchmark first; use FFmpeg-native path where reliable; profile before optimizing |
| Speed edits drift audio/video | Output is unusable | Start with constant speed; synthetic beep/frame-counter tests; defer ramps |
| ASR/VAD cuts speech incorrectly | User loses words or intentional pauses | Keep ASR/VAD in Release B and require review |
| Source changes during a render | Output may not match recipe identity | Hash before and after render; fail without committing output if identity changes |
| ASS/text injection | Arbitrary filter behavior or malformed captions | Plain-text-only transcript model; dedicated ASS escaping; hostile-input tests |
| Segmentation quality or licence fails | Depth effects ship broken or cannot be distributed | Keep all mask effects gated in Release C |
| Cross-platform FFmpeg variance | Different output or missing filters | Capability probing, pinned CI reference environment and compatibility matrix |

## 14. Open decisions (must be closed by the named gate)

| Decision | Owner / gate | Default until decided |
|---|---|---|
| Exact reference machine for performance budgets | S0 feasibility gate | Record CPU, RAM, OS, FFmpeg build; no universal speed promise |
| Supported constant speed factors and audio policy | S0/S4 timing gate | Conservative 0.5×–2.0×; unsupported cases fail explicitly |
| Caption font bundle and launch-language coverage | S0/S6 text-render gate | Registered user font; test Latin, Devanagari, Tamil, CJK and RTL with available shaping support |
| HDR input support | S0 ingest gate | Reject unsupported HDR with explicit guidance; never silently convert |
| Native Windows support | Release gate | Best-effort until CI coverage is reliable |
| Loudness target by export profile | Release B audio gate | No implicit target in Release A; preserve source audio unless configured |
| ASR model and licence | Release B model gate | No model download in Release A |

## 15. Glossary

- **Recipe:** versioned JSON specification of all edits that affect the render.
- **Revision:** immutable committed recipe state.
- **Event journal:** append-only record of revision commits, undo/redo and checkpoints.
- **Render plan:** deterministic, validated execution description compiled from a recipe and source metadata.
- **Source time:** timestamp in the original source presentation timeline.
- **Timeline time:** timestamp in the edited output timeline.
- **Mark:** named source-time anchor.
- **Preview:** disposable proxy render generated from the current recipe plus a staged candidate.
- **Conform:** orientation, frame-rate, colour and canvas normalization performed before timeline operations.
- **Gated feature:** a feature that cannot ship until its explicit quality, performance and licence criteria pass.
