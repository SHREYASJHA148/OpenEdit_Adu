# OpenEdit — Technical Requirements Document

**Version:** 2.0  
**Status:** Proposed implementation baseline  
**Companion documents:** `01_PRD_OpenEdit_Improved.md`, `03_IMPLEMENTATION_PLAN_OpenEdit_Improved.md`

---

## 1. Technical objectives and invariants

The implementation must preserve these invariants:

1. **Render semantics come from a validated recipe.** A preview, cached proxy or prior export is never an input to another final render.
2. **The recipe is the render specification.** The revision journal stores committed recipe revisions and session transitions; `edit.json` is the materialized recipe for the current head revision.
3. **All persisted times are explicit.** Recipe anchors use source-time references or source-time marks. Timeline-time CLI inputs are converted to source anchors before persistence.
4. **Fixed render stage order.** Operation application order does not override the documented stage order. Within one stage, order is stable and explicit.
5. **One final lossy delivery encode.** Analysis and preview may decode or render separately. The final output must not be encoded from an earlier lossy preview/intermediate.
6. **No untrusted FFmpeg syntax.** Recipes may select documented operations and values only. The planner owns every filtergraph and process argument.
7. **Immutable cache objects.** Cache keys include all inputs that can affect the result; cache writes are atomic.
8. **Bounded local execution.** Validate resource limits, capture subprocess diagnostics, support cancellation and never run arbitrary recipe commands.
9. **Measured guarantees only.** Performance, colour fidelity, determinism and third-party behavior are verified by spikes and tests before being promised.

## 2. System architecture

```text
                 CLI / JSON API / optional REPL
                              |
                   Session & Revision Manager
             lock · revisions · journal · checkpoints
                              |
           +------------------+------------------+
           |                                     |
       Recipe Core                         Source/Analysis
 schema · op registry                    probe · transcript (later)
 validator · migrations                  VAD/ASR (later) · masks (gated)
           |                                     |
           +------------------+------------------+
                              |
                       Render Planner
              timeline map · fixed stages · plan hash
                              |
                       Render Executor
          +-------------------+-------------------+
          |                                       |
   FFmpeg decode/conform                 Audio processing path
          |                                       |
  optional Python frame node                    |
          +-------------------+-------------------+
                              |
                       Final FFmpeg encode
                              |
                  Export QA · manifest · lockfile
```

The executor may use an FFmpeg-only path when all operations can be expressed safely and correctly in FFmpeg. Otherwise it may use a frame-processing path. The S0 feasibility stage must select and benchmark the Release A path; the architecture must not assume that raw-frame piping is fast enough without measurement.

## 3. Package layout

```text
openedit/
├── cli/                  # command registration, JSON envelope, exit codes
├── session/              # workspace, lock, revisions, journal, recovery
├── recipe/               # models, JSON Schema, validation, migrations
├── timeline/             # TimeRef, edit decision list, source/timeline mapping
├── media/                # ffprobe parsing, conform spec, source verification, SRT/VTT import
├── render/
│   ├── planner.py        # recipe -> deterministic render plan
│   ├── graph.py          # typed FFmpeg graph construction
│   ├── runner.py         # subprocess lifecycle, progress, cancellation
│   ├── preview.py        # proxy/window rendering and contact sheets
│   ├── frame_node.py     # optional in-memory frame operations
│   ├── operations/       # trim/cut/speed/zoom/flash/captions
│   └── profiles.py       # output profiles
├── assets/               # asset registry and safe path resolution
├── cache/                # immutable content-addressed artifacts and GC
├── qa/                   # export validation and manifest generation
├── presets/              # later release: versioned preset expansion
├── analysis/             # later release: ASR, VAD, beat and segmentation APIs
└── diagnostics/           # doctor, structured logging, debug bundles
```

Keep modules cohesive. Do not create an abstraction or plugin interface until at least two real implementations need it, except for the segmentation interface required by the gated design.

## 4. Workspace and persistence

### 4.1 Workspace layout

```text
<workspace>/<session-id>/
├── session.json                 # session id, source identity, canvas, head revision
├── edit.json                    # materialized recipe at current head; render input
├── history/
│   ├── journal.jsonl            # append-only committed state transitions
│   └── revisions/
│       ├── 000001.json          # immutable full recipe snapshots
│       └── 000002.json
├── assets/                      # registered, hash-addressed user assets
├── cache/
│   ├── probe/<key>.json
│   ├── transcript/<key>.json    # later release
│   ├── analysis/<key>.json      # later release
│   └── masks/<key>/             # gated release; chunked compressed arrays
├── previews/<attempt-id>/
│   ├── preview.mp4
│   ├── contact.png
│   └── metrics.json
├── renders/                     # disposable proxy renders only
└── exports/<export-id>/
    ├── final.mp4
    ├── manifest.json
    └── edit.lock.json
```

### 4.2 Authority and recovery model

- A **revision snapshot** is the immutable committed recipe for a revision.
- The **journal** records revision commits, head changes, checkpoint updates and export records. It is append-only and sequence-numbered.
- `edit.json` is a human-readable materialization of the current committed revision. It is not an independent authority.
- Rendering uses a validated revision snapshot, never a mutable file that can change halfway through a render.
- On startup, recovery verifies the journal and revision hashes, resolves the current head, then regenerates `edit.json` and `session.json` if needed.
- A truncated final journal line may be discarded only when it is syntactically incomplete and no commit marker exists for it. Corruption in the middle of the journal is a hard recovery error; never silently skip it.
- Manual changes to `edit.json` are reported as drift. They are not auto-imported. `recipe adopt` validates the changed file and creates a new revision after explicit user action.

### 4.3 Commit protocol

Every state mutation runs under the exclusive session lock:

1. Read and verify the current head revision.
2. Build the candidate recipe in memory and validate it fully.
3. Write the new revision to a temporary file, flush and `fsync`, then atomically rename it into `history/revisions/`.
4. Append a journal commit record containing sequence, parent revision, new revision, event type and canonical recipe hash; flush and `fsync`.
5. Atomically materialize `edit.json` and update `session.json` to the new head.
6. Release the lock.

If the process crashes after step 4, recovery moves the materialized head forward to the committed revision. If it crashes before step 4, the unreferenced temporary/revision file is garbage and can be removed. Undo and redo append head-movement events; they do not rewrite old revisions.

### 4.4 Locking

- Use an OS-backed advisory lock, not a PID-file-only lock.
- Read-only commands acquire a shared lock while reading the journal/head snapshot.
- State mutations and GC acquire an exclusive lock.
- A render captures an immutable revision and releases the lock before doing expensive work. It renders that exact revision even if the user creates a newer revision concurrently.
- Export outputs are written to a temporary export directory and are promoted only after rendering and QA complete.

## 5. Recipe data model

### 5.1 Top-level schema

Schema id: `openedit.recipe/1`.

```json
{
  "schema": "openedit.recipe/1",
  "source": {
    "path": "../source.mp4",
    "sha256": "<64-hex-digest>",
    "probe_hash": "<sha256-of-canonical-probe>"
  },
  "canvas": {
    "width": 1080,
    "height": 1920,
    "fps": {"num": 30, "den": 1},
    "fit": "cover"
  },
  "export_profile": "short_vertical",
  "marks": [
    {"id": "drop", "time": {"src": 4.2}, "label": "music drop"}
  ],
  "steps": [
    {
      "id": "zoom-001",
      "op": "zoom",
      "op_version": 1,
      "enabled": true,
      "params": {
        "range": {"src": [4.2, 5.4]},
        "from": 1.0,
        "to": 1.12,
        "ease": "in_out_cubic",
        "anchor": {"x": 0.5, "y": 0.4}
      }
    }
  ]
}
```

The example is illustrative. The emitted JSON Schema is the normative contract.

### 5.2 Recipe rules

- IDs are unique within a session and are never reused.
- Unknown schema versions, operations, operation versions and parameter keys are rejected.
- `enabled:false` retains a step in the recipe but excludes it from the render plan.
- Every numeric field has an explicit range and finite-value check; NaN and infinity are rejected.
- Metadata fields such as reason, author and preset provenance do not affect rendering and are excluded from the render-plan hash unless explicitly declared render-affecting.
- Canonical JSON serialization uses stable key ordering, normalized number representation and UTF-8. Hashing never depends on whitespace or object insertion order.

### 5.3 Time references

Persisted recipes support only:

- `{"src": seconds}` — timestamp on the source presentation timeline.
- `{"mark": "mark-id"}` — resolves to a mark whose stored time is a source time.
- `{"src": [start, end]}` — half-open source interval `[start, end)`.

A bare number is invalid in persisted recipes. The CLI may accept `--at-tl` or `--range-tl` as a convenience, but it must resolve those values through the current timeline map and persist the equivalent source-time anchor. The CLI must report the resolved source time in JSON output.

**Why no persisted `tl` reference:** timeline time changes when earlier edits are added, removed or modified. Persisting only source anchors makes the behavior stable and keeps the schema small.

#### Removed and split anchors

- An anchor inside a removed interval is `E_TIME_ORPHANED` and names the removing operation.
- An effect range that crosses a cut is clipped into its visible source sub-ranges and emits a warning. It does not create an effect over removed content.
- A point effect at a cut boundary follows a documented half-open rule: the start boundary belongs to the following retained interval; the end boundary belongs to the preceding interval only when explicitly represented as an interval endpoint.
- Anchors are quantized by one shared function using the rational canvas frame rate. No operation may implement its own timestamp rounding.

### 5.4 Operation order and stages

Render stages are fixed:

| Order | Stage | Release A operations |
|---|---|---|
| 0 | Source conform | orientation, colour policy, canvas fit and CFR |
| 1 | Structural timeline | trim, cut, constant speed |
| 2 | Subject compositing | none in Release A; gated mask operations later |
| 3 | Plate effects | zoom, flash |
| 4 | Text overlays | captions |
| 5 | Audio | source audio retiming/mix; SFX and loudness in Release B |
| 6 | Delivery encode | export profile |

Within one stage, the planner applies steps in recipe order, with stable step IDs recorded in the render plan. Stage order always wins over the order in which a user staged the operations.

### 5.5 Operation conflict rules

For Release A:

- Multiple trim ranges are intersected to produce kept intervals.
- Cuts subtract from the kept intervals.
- Constant speed ranges must not overlap. Overlap returns `E_OP_CONFLICT`; do not silently multiply or choose one speed.
- Zoom operations may overlap; their composition rule is ordered multiplication of scale around each declared anchor, followed by a single crop-to-canvas. If the combined scale exceeds the configured maximum, validation fails.
- Flash operations may overlap; per-channel maximum intensity is used. This rule is fixed and unit-tested.
- Caption tracks may not overlap themselves unless the operation explicitly declares separate caption lanes. Release A supports one caption lane.

## 6. Source ingest and conform

### 6.1 Probe

Use `ffprobe` JSON output and persist a normalized probe object containing:

- Container and stream metadata.
- Video stream index, codec, coded/display dimensions, pixel format, time base, average and nominal frame rate, duration, frame count if available.
- Display matrix/rotation.
- Colour primaries, transfer, matrix and range.
- Audio stream index, codec, sample rate, channel layout, start time and duration.
- Source file size and SHA-256.

Probe parsing must tolerate missing optional fields and fail clearly when required metadata is unavailable.

### 6.2 Conform policy

- Apply display-matrix rotation before scaling/cropping.
- Convert variable-frame-rate inputs to the rational canvas CFR using one defined frame-selection policy.
- Convert supported SDR sources to the processing colour representation using explicit input/output colour metadata.
- Reject HDR/10-bit sources unless the selected build has a verified tone-map path. Do not silently strip metadata or produce a washed-out image.
- Scale/crop or contain according to `canvas.fit`; preserve aspect ratio.
- Normalize audio to 48 kHz for initial profiles. Stereo input is preserved; mono is mapped to dual-mono stereo. Unsupported multichannel layouts are downmixed only through a declared profile matrix.
- Initial profiles require an AAC stereo output track. If the source has no audio, synthesize silence for the expected duration so profile behavior is stable. A future video-only profile may omit the audio stream explicitly.

The normalized conform specification is hashed and included in render-plan and analysis-cache keys.

## 7. Timeline compiler

### 7.1 Segment model

Release A constant-speed timeline segments:

```text
Segment {
  src_start: rational_seconds,
  src_end: rational_seconds,
  speed: rational_playback_factor,
  tl_start: rational_seconds,
  tl_end: rational_seconds
}
```

For a segment with playback factor `r`, output duration is:

`tl_duration = (src_end - src_start) / r`

`tl_start` is the cumulative duration of all preceding retained segments. A factor greater than 1 plays faster; a factor below 1 plays slower.

### 7.2 Compiler order

1. Start with the full source interval.
2. Intersect with trim intervals, if any.
3. Subtract cut intervals.
4. Split retained intervals at speed boundaries.
5. Assign the validated constant speed to each resulting segment.
6. Calculate timeline positions using rational arithmetic.
7. Quantize final output frame boundaries once at the canvas frame rate.
8. Produce pure mapping functions and the operation-to-segment index.

### 7.3 Mapping functions

Implement and property-test:

- `tl_time_to_src_time(t)`
- `src_time_to_tl_time(t)`
- `tl_frame_to_source_position(frame_index)`
- `source_time_to_output_frames(range)`

Mapping behavior at exact segment boundaries must be specified and tested. Mapping into removed ranges returns an explicit unmapped result; callers must not interpolate across a cut.

### 7.4 Audio behavior

- Normal-speed audio is preserved and trimmed with the same structural edit decision list.
- Constant-speed sections use a verified pitch-preserving time-stretch strategy, or an explicitly selected mute policy. If the build cannot support the requested behavior, validation fails rather than silently changing pitch or duration.
- Audio sample counts are calculated from rational durations with carried rounding error; final A/V sync is checked after export.
- Speed ramps are not in Release A. Release B must define a ramp integration method and prove sample/frame alignment before enabling them.

## 8. Render planner and executor

### 8.1 Render plan

Input: validated immutable recipe revision, verified source fingerprint, conform specification, export profile and locked toolchain information.

Output: canonical render plan containing:

- Plan schema/version and plan hash.
- Source hash and conform hash.
- Ordered structural segments and timeline map metadata.
- Ordered operation list grouped by fixed stage.
- Asset hashes and resolved internal asset IDs.
- Preview/export dimensions, rational frame rate and encoding profile.
- Expected output duration, frame count and audio sample count.

The planner is pure: it performs no network access, file writes, subprocess calls or model inference.

### 8.2 Executor options

Two execution routes are allowed:

**FFmpeg-native route:** use when all requested operations have verified FFmpeg implementations and can be represented without unsafe dynamic filter text.

**Hybrid frame route:** decode/conform with FFmpeg, pass raw frames through a bounded frame processor for operations that require custom pixel work, then feed processed frames to the final FFmpeg encoder. Audio is processed in a synchronized audio path and joined at the final encoder.

The S0 spike selects the MVP route. If the hybrid route is too slow or unstable, the implementation must either reduce the supported operation set or switch an operation to a verified FFmpeg-native implementation. Do not ship an unbenchmarked hybrid architecture merely because it appears general.

### 8.3 Frame-node requirements, if selected

- Fixed frame dimensions and pixel format are negotiated at process start.
- Each pipe has bounded buffering and back-pressure; never accumulate an entire video in RAM.
- The node reads exactly one frame-size byte count per frame and treats short reads as failure.
- Frames outside an operation's active interval pass through unchanged.
- All transforms use normalized coordinates/frame-relative lengths so proxy and export geometry remain consistent.
- Any stateful later mask operation declares pre-roll and warm-up behavior.
- Colour conversion is explicit; do not assume raw BGR24 is colour-neutral.
- Cancellation terminates the entire subprocess group and removes incomplete artifacts.

At 1080×1920 BGR24, a frame is approximately 6.2 MB. The implementation must measure sustained throughput and memory pressure on reference hardware before setting preview/export budgets.

### 8.4 FFmpeg process rules

- Invoke binaries with argument arrays; never use `shell=True`.
- Build filtergraphs only from typed, validated internal nodes.
- Numeric values are range-checked before graph construction. Enum values map to fixed internal strings.
- Untrusted text and recipe strings never become filter expressions.
- File-taking filters may use only paths returned by the asset registry or controlled temporary directories.
- Capture stderr to a bounded ring buffer; parse progress from a dedicated progress channel.
- Record binary version/build capabilities in diagnostics and export lockfile.
- Support timeout, cancellation and clean temporary-file removal.

## 9. Preview system

- Preview is built from the immutable head revision plus one staged candidate.
- Default preview uses a proxy canvas with long edge ≤ 960 px, preserving aspect ratio.
- Default window is the union of active staged-operation ranges plus one second of pre-roll and post-roll, clipped to output bounds.
- A preview may decode from an earlier keyframe and discard frames until the requested window to preserve frame-accurate seeking.
- Preview must use the same timeline map, operation order and normalized geometry as export.
- Pixel identity is not guaranteed because proxy scaling and encoding differ; timing, frame count, effect position and relative geometry must match.
- Every preview writes `preview.mp4`, `contact.png` and `metrics.json`.
- `metrics.json` includes attempt id, recipe hash, plan hash, output window, frame count, FPS, operation spans, warnings, stage timings and mask/audio metrics when applicable.
- `--open` is opt-in and must never block a headless or CI process.

## 10. Export and quality assurance

### 10.1 Export transaction

1. Capture immutable revision and source fingerprint.
2. Validate recipe and compile render plan.
3. Verify source fingerprint before rendering.
4. Render to a unique temporary export location.
5. Run QA against the completed output.
6. Verify source fingerprint again. If source changed during rendering, fail with `E_SOURCE_CHANGED` and do not promote the output.
7. Write manifest and lockfile.
8. Atomically promote the completed export directory to `exports/<export-id>/`.

### 10.2 Single-encode meaning

“Single encode” means one final lossy encode to the delivery codec from the original source decode path. It does **not** mean the source is decoded only once. Preview renders, analysis passes and loudness measurement may decode the source separately. Two-pass loudness normalization, when added, performs an analysis pass followed by the final encode pass; it must not create a lossy intermediate that becomes the input to final export.

### 10.3 Initial profiles

| Profile | Container/video | Frame/pixel format | Audio |
|---|---|---|---|
| `short_vertical` | MP4 / H.264 | 1080×1920, configured CFR, yuv420p, BT.709 SDR | AAC stereo, 48 kHz, 192 kbps; silent track if source audio is absent |
| `landscape_web` | MP4 / H.264 | 1920×1080, configured CFR, yuv420p, BT.709 SDR | AAC stereo, 48 kHz, 160 kbps; silent track if source audio is absent |

The exact codec profile, bitrate/CRF, GOP, audio bitrate and colour tags must be defined in `profiles.py` and verified in CI. No profile silently accepts HDR until a tested tone-map path is shipped.

### 10.4 QA gates

Required for Release A:

- Container opens and expected video/audio streams exist.
- Codec, dimensions, frame rate, pixel format and colour tags match profile.
- Actual frame count matches the plan within the documented frame tolerance.
- Duration is within one output frame plus declared audio encoder priming tolerance.
- A/V start offset and end drift remain within the defined sync tolerance.
- No unexpected black/frozen frames beyond configurable thresholds; intentional flash operations are excluded from false-positive black-frame detection.
- Captions stay inside the configured safe zone when captions are present.
- Source hash remains unchanged.

Release B adds integrated loudness and true-peak checks after loudness normalization is implemented.

`--strict` makes any required QA failure return `E_QA_FAILED` and a non-zero exit code. Non-strict export still reports all failures and warnings; it does not label a failed output as clean.

## 11. Operation specifications — Release A

### `trim`

- Parameter: one or more half-open source-time keep ranges.
- Multiple trims intersect.
- Invalid, empty or out-of-source ranges are rejected.

### `cut`

- Parameter: half-open source-time remove range.
- Removes content from retained intervals.
- If a word transcript exists, cuts intersecting a word fail by default; `force:true` requires an explicit override and warning.

### `speed`

- Parameters: source-time range, constant factor, audio policy and frame policy.
- Initial factor range is conservative and must be confirmed in S0. Proposed range: 0.5×–2.0×.
- Overlapping speed ranges fail validation.
- Frame policy is explicit (`duplicate` or `blend`); motion interpolation is deferred.
- Pitch-preserving audio behavior is a capability-gated requirement, not an assumed FFmpeg behavior.

### `zoom`

- Parameters: source-time range, `from`, `to`, easing and normalized anchor `{x,y}`.
- Scale is finite and greater than or equal to 1.0 for crop zoom.
- Crop remains within source canvas; no black border is introduced.
- Easing values are enumerated and tested (`linear`, `in_out_cubic`, `out_expo`).
- Multiple zooms use the composition rule in §5.5.

### `flash`

- Parameters: source-time anchor or mark, frame duration, colour, peak and decay.
- Duration is in output frames at rational canvas FPS.
- Overlapping flashes combine with per-channel maximum intensity.

### `captions`

- Input is a registered transcript ID produced by `transcript import`; the recipe never points directly to an arbitrary subtitle path. The imported SRT/VTT is normalized to a session-owned timed-text JSON artifact containing plain untrusted text only.
- Import requires an explicit `--timebase src|tl`. Source-time captions are stored directly. Timeline-time captions are converted through the current timeline map at import and persisted as source-time cues. A cue that crosses a cut is split over retained portions; a cue wholly inside removed time is rejected or dropped only with an explicit `--drop-unmapped` option.
- Caption timing is mapped through the timeline map at render time; caption words/cues are not shifted by mutating their source timestamps.
- The ASS writer escapes braces, backslashes, line breaks and any format-specific override syntax. Untrusted text cannot inject ASS tags or filter expressions.
- Fonts must be registered assets or explicitly approved system fonts. Font fallback is reported.
- Caption positions and safe-zone margins are normalized to the canvas.
- Complex-script output is feature-gated by an actual shaping test on the selected FFmpeg/libass build.

### Later/gated operations

`silhouette_flash`, `caption_behind_head`, `loop` and `subject_pop_zoom` are not Release A operations. They must not appear as enabled operations in the Release A schema.

## 12. Analysis, caching and assets

### 12.1 Cache keys

Cache key = SHA-256 of canonical JSON containing:

`{artifact_kind, source_sha256, conform_hash, implementation_version, model_id_and_hash_if_any, parameters}`

Only data that truly affects the artifact should enter its key; all such data must enter it. Cache objects are immutable and written to a temporary file followed by flush, `fsync` and atomic rename. Concurrent identical writes are benign.

### 12.2 Asset registry

- Recipe references assets by opaque registry ID, not by arbitrary path. Captions reference a registered transcript ID.
- Registering an asset copies it into the session asset store under a content hash and records original filename, media type, byte size, hash and licence/provenance metadata. Imported transcript cues are normalized to source-time JSON and stored under a content-addressed transcript ID.
- Resolve all asset paths under the session asset root; reject traversal, symlink escapes and unexpected file types.
- Validate actual media metadata before using an asset.
- SFX and fonts are not bundled until their licences and redistribution permissions are verified.

### 12.3 Cache GC

- Report bytes by cache category and last-use time.
- Protect artifacts referenced by current or retained revisions, in-progress previews and exports.
- Delete only unreferenced cache entries while holding the exclusive session lock.
- Never follow symlinks during recursive deletion.

### 12.4 Later analysis services

Release B may introduce ASR, VAD and beat analysis. These must be opt-in, locally cached, model-versioned and reproducible at the artifact level. Transcripts must be marked untrusted in all agent-facing JSON.

### 12.5 Versioned presets (Release B)

- A preset definition has `name`, `version`, parameter schema, preconditions and a pure `expand(context, params) -> list[Step]` function.
- `expand` runs only after required analysis artifacts exist. It must not download models or perform rendering.
- Applying a preset writes explicit ordinary recipe steps tagged with `{name, version, group_id}`. The renderer never resolves a live preset by name.
- The group is staged and previewed as one unit. After commit, each generated step can be edited, disabled or removed independently.
- `talking_head` requires transcript/VAD capability and expands only reviewed cut candidates, captions and configured punch-ins. It does not automatically decide what speech is important without a visible proposal.
- `velocity` requires speed-ramp support plus either user marks or a beat grid above the configured confidence threshold. It also requires a registered SFX asset or a verified bundled asset. If a prerequisite is missing, it fails with `E_PRESET_PRECONDITION`.
- Preset updates affect future applications only; existing recipes retain the expanded step values and provenance.

### 12.6 Speed ramps and beat analysis (Release B)

- A ramp is defined by a source-time interval, playback-rate endpoints, easing curve and audio policy. Playback rate is a multiplier: `r > 1` is faster and `r < 1` is slower.
- The compiler must define timeline duration from the integral of inverse playback rate over source time. Any piecewise approximation must publish its maximum rate/time error and remain below the acceptance tolerance.
- The ramp compiler must provide a monotone source/timeline mapping and frame/sample quantization with carried rounding error. It must not accumulate one independent rounding error per tiny segment.
- Audio time-stretch behavior is validated separately from video frame sampling. Crossfades must not change the declared segment duration. If sync or pitch quality fails, ramp audio must be muted only when the recipe explicitly requests mute; otherwise validation fails.
- Beat analysis emits a source-time beat grid plus confidence and analysis provenance. Presets must reject low-confidence grids and offer marks as the deterministic manual fallback.
- No ramp or beat-dependent preset is enabled in Release A.

## 13. Security and privacy

| Threat | Required control |
|---|---|
| Shell injection | No shell invocation; argument arrays only |
| FFmpeg filter injection | Recipe values cannot supply filter strings; typed graph builder with fixed filters and validated values |
| ASS subtitle/style injection | Plain-text transcript model and dedicated ASS escaping; hostile-string tests |
| Path traversal/symlink escape | Hash-addressed asset registry; canonical path containment checks; reject symlink escapes |
| Source path swap/change | Hash before and after render; fail without promoting output if changed |
| Unsafe deserialization | JSON only for recipes/config; NumPy loads later use `allow_pickle=False` |
| Malicious transcript prompt text | Transcript is untrusted data; never execute or follow instructions inside media text |
| Resource exhaustion | Limits for source duration, dimensions, FPS, operation count, text length, memory, cache and temporary disk |
| Model supply chain | Explicit model fetch, pinned digest from trusted project metadata, licence record; no automatic runtime download |
| Debug data leakage | Redact absolute paths and transcript text by default; no secrets in logs |
| Unexpected network access | No telemetry; explicit model fetch only |

The source path is outside the session by design. It must be canonicalized and verified as a regular readable file. Hash-before/hash-after detects most source mutation, but does not provide a perfect immutable snapshot against a hostile process that changes and restores the file during a render. Document this residual limitation; offer `init --copy` for a stable session-owned copy when stronger snapshot guarantees are required.

## 14. CLI and JSON API contract

### 14.1 Initial command surface

| Command | Purpose |
|---|---|
| `init <video> [--canvas ...] [--copy]` | Create a session and fingerprint source |
| `doctor [--json]` | Probe binaries, codecs, filters and platform capabilities |
| `show [--json]` | Show session, recipe head, source and current state |
| `analyze probe` | Refresh/inspect probe metadata |
| `transcript import <file> --timebase src|tl` | Import and normalize SRT/VTT into a session-owned transcript artifact |
| `transcript show <id>` | Inspect normalized cues and timing metadata |
| `step stage --op <name> --params <json>` | Create staged candidate |
| `preview [--window-tl a:b] [--full] [--open]` | Render preview, contact sheet and metrics |
| `keep` / `discard` / `retry --params <json>` | Resolve staged candidate |
| `step list|show|update|toggle|remove` | Inspect or edit committed operations |
| `undo` / `redo` / `checkpoint set|list` / `revert --to <name>` | History operations |
| `validate` | Validate materialized recipe and session |
| `recipe adopt` | Explicitly adopt valid external edits to `edit.json` |
| `schema [--op <name>]` | Emit JSON Schema |
| `export [--profile <name>] [--strict]` | Render and QA final output |
| `cache status` / `cache gc` | Cache management |
| `recover` | Verify journal and rematerialize session state |
| `repl` | Optional interactive wrapper over the same commands |

Release B adds `models fetch`, transcript, VAD, SFX, beats and presets commands.

### 14.2 JSON envelope

Success:

```json
{
  "ok": true,
  "command": "preview",
  "request_id": "req-unique-id",
  "data": {"attempt_id": "a-0003", "window_tl": [3.2, 6.4]},
  "artifacts": [
    {"kind": "preview", "path": "previews/a-0003/preview.mp4", "sha256": "..."},
    {"kind": "contact_sheet", "path": "previews/a-0003/contact.png", "sha256": "..."},
    {"kind": "metrics", "path": "previews/a-0003/metrics.json", "sha256": "..."}
  ],
  "warnings": [],
  "state": {"head_revision": 3, "staged_attempt": "a-0003", "recipe_hash": "sha256:..."}
}
```

Error:

```json
{
  "ok": false,
  "command": "validate",
  "request_id": "req-unique-id",
  "error": {
    "code": "E_TIME_ORPHANED",
    "message": "Step zoom-001 points into source time removed by cut-002.",
    "hint": "Move the anchor or disable cut-002.",
    "details": {"step_id": "zoom-001", "removed_by": "cut-002"}
  },
  "warnings": [],
  "state": {"head_revision": 3, "recipe_hash": "sha256:..."}
}
```

JSON output must be valid UTF-8 with no human-readable progress text mixed into stdout. Logs/progress go to stderr or artifact files.

### 14.3 Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 2 | Usage/argument error |
| 3 | Schema or semantic validation error |
| 4 | Environment or missing capability |
| 5 | Render/process failure |
| 6 | Lock/state conflict |
| 7 | Strict QA failure |
| 8 | Source identity changed |
| 130 | Interrupted |

### 14.4 Error catalog

Release A: `E_USAGE`, `E_SCHEMA`, `E_PARAM_RANGE`, `E_OP_CONFLICT`, `E_TIME_AMBIGUOUS`, `E_TIME_ORPHANED`, `E_SOURCE_CHANGED`, `E_PATH_FORBIDDEN`, `E_ASSET_UNKNOWN`, `E_CAPABILITY_MISSING`, `E_HDR_UNSUPPORTED`, `E_RENDER_FAILED`, `E_QA_FAILED`, `E_LOCK_HELD`, `E_STATE_CORRUPT`, `E_RECIPE_DRIFT`, `E_STATE_INVALID`, `E_RESOURCE_LIMIT`.

Later releases may add `E_MODEL_MISSING`, `E_CUT_INSIDE_WORD`, `E_MASK_NO_SUBJECT`, `E_MASK_LOW_QUALITY`, `E_TEXT_OCCLUDED`, `E_PRESET_PRECONDITION`.

## 15. Determinism and lockfile

| Level | Guarantee | Implementation |
|---|---|---|
| D0 — Plan | Same source hash, canonical recipe and conform configuration yield the same plan hash | Canonical serialization, pure compiler, versioned operations |
| D1 — Analysis artifact | The exact same cached analysis artifact can be reused | Content-addressed keys containing tool/model hashes and parameters |
| D2 — Visual | Fixture-specific visual equivalence under declared tolerances | Frame/timing assertions plus SSIM/PSNR checks where appropriate |
| D3 — Bit-exact | Optional same-machine/same-toolchain byte identity | Disabled until pinned CI proves it; never a cross-machine promise |

`edit.lock.json` records OpenEdit version, recipe schema, operation versions, source hash, plan hash, FFmpeg/ffprobe version and build configuration, relevant library versions, Python/package lock identity, export profile, model/artifact digests if later used, encoder settings and thread settings.

## 16. Testing requirements

| Layer | Required tests |
|---|---|
| Recipe | Valid/invalid schema, unknown keys, migration, canonical hash, bounds |
| Timeline | Property-based mapping, monotonicity, cut boundaries, speed duration, rounding and orphaned anchors |
| Synthetic media | FFmpeg-generated frame counters and beep markers for exact trim/cut/speed/A/V tests |
| Ingest | VFR, rotation, no audio, mono/stereo, 44.1 kHz, odd dimensions, very short clip, long clip, HDR rejection and Unicode paths |
| Render | Operation timing, normalized geometry, overlapping effects, frame count and single final encode behavior |
| Preview | Window pre-roll, keyframe seek, staged candidate, contact sheet and metrics presence |
| Export QA | Codec/profile, duration, sync, black/freeze detection, caption safe zone |
| State | Crash injection at each commit step, journal corruption, undo/redo, concurrent read/write, source changes |
| Security | Hostile text/ASS strings, path traversal, symlink escape, filter injection, resource limits and no-shell assertions |
| Contract | JSON stdout purity, exit codes, stable error schema and generated JSON Schema |
| Performance | Reproducible benchmarks with recorded machine, source, operation mix and p50/p95 |
| Cross-platform | CI on each officially supported OS/build combination |

## 17. Dependencies and licensing policy

The exact dependency versions are selected and locked during S0/S1. Proposed roles:

| Component | Role | Policy |
|---|---|---|
| Python 3.11+ | Runtime | Lock exact minor/package versions for release builds |
| FFmpeg / ffprobe | Decode, encode, filters, media metadata | External prerequisite; `doctor` verifies exact capabilities; do not redistribute a build without licence review |
| NumPy | Frame-array operations | Used only where required |
| OpenCV or Pillow | Frame transforms and image/contact-sheet work | Keep usage narrow; Pillow for contact sheets/text where appropriate |
| Pydantic + JSON Schema | Recipe models and schema validation | One authoritative model definition; avoid duplicate hand-maintained schemas |
| Typer or argparse | CLI | Choose one during S1; do not wrap multiple CLI frameworks |
| pytest + property-based testing | Test framework | Required in CI |
| faster-whisper / VAD model | Later ASR/VAD | Optional extra; model licence, checksum, memory and platform tests required |
| Segmentation backend | Gated depth effects | Select only after benchmark/licence bake-off |

Do not claim that the product is licence-safe solely because dependencies are external. Record the actual FFmpeg build, optional library licences, bundled fonts, models and SFX provenance for each distribution.

## 18. Architecture decisions

| ADR | Decision | Reason |
|---|---|---|
| ADR-01 | Recipe snapshot defines render semantics; journal stores committed revisions/transitions | Clear authority without losing history |
| ADR-02 | Persist source-time anchors only | Avoid timing drift from structural edits |
| ADR-03 | Fixed stage order and explicit per-stage ordering | Stable visual layering |
| ADR-04 | Constant-speed edits before speed ramps | Bound timeline/audio complexity in MVP |
| ADR-05 | FFmpeg-native or hybrid execution selected by benchmark | Avoid unverified frame-pipe performance assumptions |
| ADR-06 | One final lossy delivery encode | Prevent generational quality loss |
| ADR-07 | Typed graph construction; no arbitrary filter strings | Reduce injection surface |
| ADR-08 | Explicit external edit adoption | Prevent silent recipe drift |
| ADR-09 | Immutable revision snapshots and journal | Simple recovery and reliable undo/redo |
| ADR-10 | ASR/VAD, SFX/presets and segmentation are staged | Keep MVP buildable and make ML quality measurable |

## 19. Traceability: PRD to TRD

| PRD requirement | TRD section |
|---|---|
| FR-001–006 | §4, §6, §13 |
| FR-010–017 | §4, §5 |
| FR-020–025 | §9, §8 |
| FR-030–036 | §5, §7, §11 |
| FR-040–046 | §12 and later-release sections; not Release A implementation |
| FR-050–052 | §12.4 and gated architecture; not Release A schema |
| FR-060–067 | §10, §14, §15, §16 |
| NFR-P* | §8, §9, §16 |
| NFR-D* | §15 |
| NFR-S* | §8, §13 |
| NFR-R1 | §4 |
| NFR-C1 | §17 and CI in §16 |

## 20. Technical questions to close before dependent work

1. Can the chosen renderer meet preview and export budgets at 1080×1920 on recorded reference hardware?
2. Can zoom and flash be implemented through a verified FFmpeg path, or does the first release need the hybrid frame node?
3. Which exact constant-speed audio method preserves pitch and stays synchronized at supported factors?
4. What frame-selection and colour-conversion policy passes VFR, rotation and colour-chart fixtures?
5. Does the selected FFmpeg/libass build shape all declared launch-language fixtures correctly?
6. Which HDR formats are supported, or will Release A reject all HDR inputs?
7. Which OS/FFmpeg builds are supported in CI and packaged documentation?
8. What exact source-change protection can be guaranteed on each platform?
