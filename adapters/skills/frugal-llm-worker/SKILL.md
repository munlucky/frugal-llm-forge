---
name: frugal-llm-worker
description: Delegate bounded file analysis, Git review, patch drafting and Q&A to a configured Fermion, llama.cpp or OpenAI-compatible worker.
---

# Frugal LLM worker

- Tools: `frugal_health`, `frugal_analyze_files`, `frugal_review_diff`, `frugal_draft_patch`, `frugal_ask`.
- Inspect the selected model and context budget with `frugal_health`. Set `FRUGAL_LLM_PROFILE` in the MCP client environment before launch. Use `frugal-llm profiles list` for IDs.
- Managed Fermion and llama.cpp servers wake on demand. For `openai_compat`, verify the destination is trusted before sending files or diffs. Set a workspace root and omit secrets.
- The worker reads files and returns suggestions. Review and test patches in the host.
- Always check `[Coverage Notice]` in tool output for any truncated or unreviewed files before relying on results.
- Name the functions or `file.py:line` in `frugal_analyze_files` tasks. For large Python inputs only those definitions and their direct dependencies are read. Use `detail="full"` when several questions about the same files follow, or for reviews.
- File analysis uses `reasoning_effort="none"` by default. Legacy `"auto"` is an alias. Check the cited lines, especially when the worker only saw excerpts.
- On Fermion, choose `"low"` for calculations or tracing control flow (up to 512 thinking tokens locally), or `"medium"` for harder analysis. Q&A defaults to `"low"`, diff review and patch drafting to `"medium"`.
- If unreachable, check `frugal_health()` or run `frugal-llm doctor` and `frugal-llm serve start`.
