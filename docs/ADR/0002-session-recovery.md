# ADR 0002 — Session commits and recovery

Accepted in Stage 2.

Use Pydantic as the source for recipe validation and JSON Schema. Store SHA-256 hashes of canonical recipe JSON. Source identity is assigned at session initialization and bound to every revision. Stage 2 initialization fingerprints the local source and leaves probe metadata pending for Stage 3. It can retain a verified copy under the session directory.

Use Portalocker for shared read locks and exclusive write locks. A commit writes and syncs the immutable snapshot, appends and syncs a newline-terminated journal record, then replaces the materialized recipe and session metadata. A snapshot written before its journal record is uncommitted and its revision slot can be reused. The journal controls undo, redo and checkpoint restoration. Optimistic revision checks prevent a stale edit from replacing a newer head.

An incomplete trailing journal fragment can be removed during recovery. A complete malformed record or a referenced snapshot with the wrong hash fails recovery. A stale materialization is repaired when it matches the journal-backed prior head. Other external edits remain in place and require explicit adoption. Adoption validates schema, assets and identifiers and preserves the original source binding.

The crash tests cover process interruption around every persistence boundary and an abrupt child process exit after the journal sync. POSIX syncs the parent directory after atomic replacements. Stage 2 does not establish power-loss durability on every disk or Windows file system. Internal paths reject symlinks, junctions and hard links. The session directory must be controlled by the user. A competing process with permission to replace files between filesystem operations can still interfere.

