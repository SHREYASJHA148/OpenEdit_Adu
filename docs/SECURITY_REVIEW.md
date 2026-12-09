# Release A adversarial review

Scope includes CLI input validation, source and asset binding, FFmpeg arguments, staged edits, export publication and recovery, diagnostic handling and locked Python dependencies. Verification used Windows 11, FFmpeg/ffprobe 9.0.1 Gyan Essentials and Python 3.11/3.14.

## Findings and fixes

| Finding | Severity | Resolution |
| --- | --- | --- |
| Interrupted export recovery only authenticated the manifest before publishing the directory. | Medium | Recovery checks the video and canonical recipe against the authenticated manifest. New manifests also bind the toolchain lock. A damaged pending export stays unpublished. Tests cover damaged video, recipe and lock. |
| A background diagnostics parser could exit without the caller receiving the exception. | Medium | The process owner now receives a bounded render error, terminates the child if needed, and joins both readers. A regression test checks a failing diagnostics consumer. |
| Cancellation after video encoding could still lead to publication. | Medium | The cancellation signal reaches both QA passes and a final check runs before publication. An export test exercises cancellation between scan and promotion. |
| Conform values loaded from a cache could cross the FFmpeg argument boundary with only a digest check. | Medium | Conform independently validates colour enums and typed stream indexes. A digest proves integrity relative to the stored value. The argument allowlist applies regardless of the cache origin. |
| Caption rendering verified an asset path and then reopened it to load the font or text. | Medium | Asset consumers now use the exact bounded bytes that passed the content-address check. The existing traversal and asset-integrity tests exercise this boundary. |
| Windows tool discovery could include the current directory implicitly. | Medium | Resolve FFmpeg and ffprobe from explicit absolute PATH directories and invoke the resulting absolute executable paths. The regression test checks relative entries and the current directory. |
| Preview lacked the delivery path's disk budget. QA also assumed audio duration and a valid average frame rate were always present. | Low | The render budget applies to both paths and contact-sheet thumbnails fit within a 240-pixel box. Missing timing metadata becomes a QA finding. Delivery probing accepts the longest duration reachable with supported 0.5× playback. |

## Dependency and execution boundaries

A live OSV audit of the locked Python packages on Windows, Linux and macOS returned zero known vulnerabilities or adverse project statuses in the resolved packages. FFmpeg, libass and system fonts are external runtime components and require separate patch management. The [upstream FFmpeg security page](https://ffmpeg.org/security.html) lists fixes by supported branch. The Python dependency audit does not establish which fixes a particular FFmpeg distributor shipped.

The application is a local editor. It expects a user-controlled session directory, trusted executables on PATH, and a source that is stable during rendering. Journals and artifacts bind hashes for integrity and recovery. They provide no cryptographic publisher authentication. The subprocess limits and format allowlists are defense in depth. FFmpeg still processes native media in the current account and does not run inside an OS security sandbox. A process with write access to the same workspace can interfere with files between operations. The source is fingerprinted before and after rendering, and a session-owned input copy reduces exposure to changes at the original path.

A damaged pending export stays on disk for inspection. A user can move the affected hidden export directory out of the session exports folder before recovery and re-export. Earlier manifests authenticate the recipe and video. Their toolchain locks lack a separately committed hash.

Native Linux and macOS execution remains a release gate. Dependency resolution for those platforms passed. The local host has no running Linux container engine or macOS runner.
