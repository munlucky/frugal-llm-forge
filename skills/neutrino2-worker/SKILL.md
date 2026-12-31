---
name: neutrino2-worker
description: Reference for invoking the local Neutrino-2 (26.4B, 131K Fermion-KV) worker MCP server (Fermion Metal 4 @ 127.0.0.1:8000) to offload read-only analysis, diff review, patch drafting, and Q&A from paid subscription sessions.
---

# Local Neutrino-2 Worker (`neutrino2-worker` MCP)

- Tools: `neutrino2_health`, `neutrino2_analyze_files`, `neutrino2_review_diff`, `neutrino2_draft_patch`, `neutrino2_ask`.
- Read-only worker backed by local `fermion serve neutrino-2` (`127.0.0.1:8000`, 131K context via Fermion-KV Compact, ~6 GB resident, single-slot lock via `/tmp/neutrino2_worker.lock`).
- Always check `[Coverage Notice]` in tool output for any truncated or unreviewed files before relying on results.
- Recommended effort levels: `low` for file analysis / Q&A, `medium` for diff review / patch drafting (`none` for fast deterministic answers).
- If unreachable, check `neutrino2_health()` or restart with `launchctl kickstart -k gui/$(id -u)/com.fermion.neutrino2`.
