---
name: neutrino2-worker
description: Reference for invoking the local Neutrino-2 (26.4B, 131K Fermion-KV) worker MCP server (Fermion Metal 4 @ 127.0.0.1:8000) to offload read-only analysis, diff review, patch drafting, and Q&A from paid subscription sessions.
---

# Local Neutrino-2 Worker (`neutrino2-worker` MCP)

- Tools: `neutrino2_health`, `neutrino2_analyze_files`, `neutrino2_review_diff`, `neutrino2_draft_patch`, `neutrino2_ask`.
- Read-only worker backed by local `fermion serve neutrino-2` (`127.0.0.1:8000`, 131K context via Fermion-KV Compact, ~6 GB resident, single-slot lock in the system temporary directory).
- Always check `[Coverage Notice]` in tool output for any truncated or unreviewed files before relying on results.
- Name the functions or `file.py:line` in `neutrino2_analyze_files` tasks. For large Python inputs only those definitions and their direct dependencies are read. Use `detail="full"` when several questions about the same files follow, or for reviews.
- Phrase lookups as one short question that names the function. These are answered from quoted evidence in a few seconds. Set `reasoning_effort="low"` for arithmetic or involved control flow, and check the quoted lines.
- `low` thinks for at most 512 tokens. Use `medium` for harder analysis. `none` is fastest but got 3 of 8 lookup questions wrong in our test.
- Recommended effort levels: `low` for file analysis / Q&A, `medium` for diff review / patch drafting.
- If unreachable, check `neutrino2_health()` or run `neutrino2-kit doctor` and `neutrino2-kit serve start`.
