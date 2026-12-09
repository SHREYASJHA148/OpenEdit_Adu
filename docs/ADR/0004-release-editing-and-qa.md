# ADR 0004 — Release A preview, captions and delivery QA

## Timeline and effects

The same planner and FFmpeg graph process preview and delivery. The structural stage retimes on the rational output grid and separately allocates cumulative 48 kHz audio samples. Speed audio uses pitch-preserving atempo or explicit mute. Proxy render uses a canvas of up to 960 pixels on its long edge. The final window trim follows the effects so the cue and flash positions match delivery. Initial previews decode from the beginning for frame accuracy. A seek optimization needs equivalent timing evidence and a workload that benefits from it.

Overlapping zooms multiply in recipe order with a single crop. The planner conservatively rejects overlap whose per-step maximum scales could exceed 4×. Flash contributions combine by channel maximum intensity before delivery encoding. Effect graphs have a 256-span bound. Linear, cubic in-out and exponential ease-out use source-anchored progress through cuts and speed changes.

Staging writes one candidate bound to the current revision and recipe hash. Keep publishes a new revision using the existing journal protocol. Discard clears the stage. A retry creates a new staging identity and earlier preview files remain inspectable. A staged candidate is independent of the committed edit used for delivery.

## Caption scope

Release A accepts SRT and WebVTT cue timing and plain text. It supports one active caption lane, Latin-script text and up to 100 fps for ASS centisecond timing. Additional scripts require visual shaping fixtures before their capability gate opens. Timing is persisted in source time. The renderer splits cues around cut regions and rejects a wholly removed cue unless the user explicitly enables dropping. Word-level transcript timing is deferred with ASR, so cut validation operates on source intervals and captions on whole cues. Advanced WebVTT settings and styles are outside the supported plain-text subset.

The ASS writer maps backslashes and braces to visible safe punctuation. Only code-generated tags control placement. A registered font supplies a validated family and required glyph coverage. The default system font reports possible fallback. Export measures each cue on a synthetic plate and reports visible bounds and missing glyphs separately.

## QA and compatibility

Strict QA blocks publication on stream, timing, black/freeze, glyph or safe-zone failures. Non-strict export reports findings in its result and manifest. Source integrity is checked again before publication. Visual scan defaults are 0.5 seconds for black and 2 seconds for freeze, configurable on each export.

The reference host tested Windows 11 with FFmpeg/ffprobe 9.0.1. The configured Linux and macOS CI lanes still need hosted verification. The [adversarial review](../SECURITY_REVIEW.md) is complete. Release publication awaits the platform matrix. The default full-source read preserves source identity and exact timing. The measured preview target was met on the benchmark fixture.
