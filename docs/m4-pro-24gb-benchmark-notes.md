# M4 Pro 24 GB — Neutrino-2 26.4B (Fermion Research) Local Serving Benchmark Notes

Previously recorded measurements for **Neutrino-2 (26.4B)** by **Fermion Research** on **Apple M4 Pro (24 GB Unified Memory, 273 GB/s bandwidth, macOS 26.5.2, Metal 4)** running `fermion-research v0.3.46`.

> Powered by Neutrino, Fermion Research. Benchmark results are published pursuant to Section 3, item 5 of the Fermion Community License 1.1.

## 1. Recorded serving baseline (`127.0.0.1:8000`)

- **Command**:
  ```bash
  fermion serve neutrino-2 \
    --host 127.0.0.1 --port 8000 \
    --ctx 131k --kv auto --effort low \
    --temperature 0 --max-new-ceiling 16384
  ```
- **Memory footprint**: ~6.0–6.9 GB resident (4.84 GB weights + 138 MB draft tree + Fermion-KV Compact 131K cache)
- **Measured decode throughput**:
  - Live streaming API (`--temperature 0`, greedy decode): **~76.9–86.9 tok/s**
  - Previous default (`temperature=0.6`, sampling path): **~60.5 tok/s**
  - **Gain**: **+36.7% decode throughput** (+22.2 tok/s on locked benchmark). The weights were unchanged. This speed comparison did not measure coding quality.

## 2. Pure Serving Optimization Ledger

Locked harness: identical short + long (~2,000 tok) coding prompts, 3 runs each, single-slot Metal 4 serving.

| Experiment | Category | Result vs Baseline | Decision |
| --- | --- | --- | --- |
| `--temperature 0` (greedy decode default on server & MCP worker) | Sampling / Decode path | **60.5 → 82.7 tok/s (+36.7%)** | **ADOPTED** (LaunchAgent + MCP worker default) |
| Non-default Metal precision / prefill chunking overrides | Runtime tuning | No net win or regression vs Metal 4 default | REJECTED |
| `--kv balanced` / KV skip toggles | KV cache tuning | Higher memory or speed/quality trade-off without net win | REJECTED |
| Runtime speculative calibration overrides | Speculative decoding | Overhead without steady-state gain | REJECTED |
| `fermion 0.3.46` default Metal 4 serving | Roofline check | Already near M4 Pro 273 GB/s bandwidth ceiling (~4.84 GB weights, ~55–87 tok/s with speculative draft tree) | Confirmed baseline |

## 3. Alternative Local Coding Models Tested on This 24 GB MacBook

| Model | Engine | Wired/Resident Memory | Decode Speed | Verdict for Daily 24 GB Mac |
| --- | --- | --- | --- | --- |
| **Neutrino-2 26.4B** (`131K` Compact KV, Fermion Research) | `fermion 0.3.46` (Metal 4) | **~6.0–6.9 GB** | **~77–87 tok/s** | **Active** — fits comfortably alongside heavy daily apps |
| **Ternary Bonsai 2.5 27B** (`Q2_0`, 7.67 GB) | `llama.cpp` | ~9.7–10.2 GB | ~14.7–16 tok/s | Rejected (memory pressure + too slow for interactive use) |
| **Muse Glimmer 1.5 30B** (`Ora 2.5bpw v2`, 8.88 GB) | `llama.cpp` | ~10.0+ GB | ~18–20 tok/s | Rejected (memory pressure + too slow for interactive use) |

## 4. Next Candidate Improvement Axes

1. **Upstream `fermion-research` upgrades**: Re-benchmark whenever Fermion Research ships newer Metal 4 / draft-tree kernels or native `type: "namespace"` Responses API support (which would allow retiring `neutrino2-proxy`).
2. **MCP Worker prompt & chunking quality**: Measure real coding accuracy on `neutrino2_analyze_files`, `neutrino2_review_diff`, and `neutrino2_draft_patch` (e.g., optimal `effort` per tool, structured diff hunk framing).
3. **Responses Proxy latency & streaming**: Profile `neutrino2-proxy` overhead and keep compatibility with future Codex CLI releases.
