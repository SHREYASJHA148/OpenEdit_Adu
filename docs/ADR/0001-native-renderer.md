# ADR 0001 — Native renderer and initial capability policy

Accepted after Stage 0 on the reference Windows build.

- Select FFmpeg-native decoding, filtering and final H.264/AAC encoding. The synthetic trim, speed and effect experiments passed, and the vertical raw-frame passthrough took 2.684 s versus 1.401 s for native conversion. Use ordered affine zoom composition and per-channel flash intensity maxima. Benchmark the production graphs before setting performance budgets.
- Normalize timestamps to zero before CFR conform. Start with FFmpeg's nearest CFR timestamp policy for ingest and verify the compiler's separate speed-frame policy against retained frame counters. Use pitch-preserving atempo for supported constant speed from 0.5× to 2×. Verify the declared duplicate policy and sample boundaries in Stage 3–5. The blend frame policy remains gated until its fixtures pass.
- Deliver tagged, limited-range BT.709 SDR. Test both the matrix and range conversion path with fixture pixels. Reject HDR and high-bit-depth inputs in Release A. Untagged and out-of-policy SDR metadata need an explicit Stage 3 fallback or rejection rule.
- Use libass complex shaping and registered or explicitly approved system fonts. Ship no fonts. A reference host capability pass does not establish language support across builds.
- Use the reference FFmpeg build as Windows development evidence. Test macOS and Linux through CI before declaring first-class support. Check the installed FFmpeg build at runtime.

