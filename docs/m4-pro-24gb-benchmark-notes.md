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

### Reading less input (2026-12-31)

Commit 5233b35 against prompt pins, focused input and a 512 token thinking cap. Isolated server on port 8010, 64K context, Compact KV, temperature 0. The input is the kit's 15 Python files (51,358 tokens). Eight lookup questions with known answers were fixed before the final runs. One run per question on a machine that was swapping, so treat small differences as noise. The old build was measured on four questions at `max_tokens=256` (172 to 184 s) and on two for each row below.

| Path | Before | After | Ratio |
| --- | --- | --- | --- |
| New question, complete files, effort `none` | 170.1, 170.6 s | median 1.03 s (0.76 to 3.02 s) | about 165x |
| New question, complete files, default settings | 175.6, 194.5 s | median 12.0 s (5.8 to 13.2 s) | about 15x |
| New question, default `auto` | 175.6, 194.5 s | median 5.6 s (4.0 to 9.5 s) | about 33x |
| Repeated `codex exec`, one-word answer | 7.8, 8.1 s | 0.9 to 1.2 s | about 7x |
| First read of the complete files | 172 to 184 s | 171 to 174 s | none |

- A later question about complete files reads 78 tokens instead of 51,358. The remaining time is mostly decoding, which did not change.
- Effort `none` answered 5 of 8 questions correctly. Default settings answered all 8 with `auto`. With complete files one answer named 256 but led with "1 entry".
- A cap of 128 thinking tokens gave 4 s answers but got one of six calculation questions wrong. With 512 and 1,024 all six were right.
- At 131K context with the 17 current files (57,917 shared tokens), the first read took 216 s. Later questions read 71 to 80 tokens. Seven took a median of 11.8 s with default settings, and eight a median of 0.95 s with effort `none`. The old build was not measured on this input.
- Pins of 4,096 tokens or more survive a server restart. With 59,190 shared tokens the first read took 212 s. The same question after the restart took 1.15 s with effort `none`. The first request after a restart, which also loads the 476 MB snapshot, took 5.0 s with `none` and 14.0 s with default settings.

#### Evidence instead of hidden thinking

`neutrino2_analyze_files` now defaults to `reasoning_effort="auto"`. A short question that names definitions gets effort `none` and a form that quotes the deciding code before the answer. Other tasks, and calls with numeric arguments, keep `low`. The form was tuned on 24 questions. Of the 22 below, 12 were new and 10 came from the tuning set. 17 Python files, 59,694 shared tokens, 131K context, default settings, one run each.

| Path | Median | Range | Correct |
| --- | --- | --- | --- |
| Commit 5233b35, 3 questions, no reuse between questions | 212.9 s | 210.4 to 228.3 s | 3 of 3 |
| Later question, complete files already read | 1.93 s (about 110x) | 1.1 to 16.7 s | 20 of 22 |
| New question, `detail="auto"`, nothing read before | 3.3 s (about 64x) | 1.7 to 17.9 s | 21 of 22 |

Both modes missed an arithmetic question even with `low`. Complete files also gave a wrong answer about a retry after a timeout, which the old build answered correctly. The first read of unseen complete files is as slow as before.

- With Playwright connected, a cold Codex turn read 11,926 tokens and took 32.6 s.

### Prose questions without names: tried, not adopted (2026-12-31)

A first question that names no definition still reads the complete files (about 50,000 tokens). Five candidates tried to read less. Each hidden question ran on a fresh server with an empty cache, on this kit at 5233b35 and on ten asyncio modules. Twelve questions per round, one run each. The rule set beforehand was at least 10 of 12 correct and at least 3x faster.

| Candidate | Round 1 median | Correct | Round 2 median | Correct |
| --- | --- | --- | --- | --- |
| Complete files, 5233b35 (4 questions) | 190 s | 4 of 4 | not run | |
| Complete files, current build (2 and 4 questions) | 181 s | 2 of 2 | 185 s | 4 of 4 |
| Word ranking of definitions, 9,000 to 15,000 characters | 24.5 s | 10 | not run | |
| Model picks from an index of names, then thinks | 21.6 s | 11 | 25.0 s | 8 |
| 900 characters of ranked statements, no thinking | 2.7 s | 8 | not run | |
| Index pick, then 3,500 characters, no thinking | | | 8.9 s | 8 |
| Index pick in one conversation, then about 1,300 characters | | | 3.4 s | 8 |

The four round 2 questions that defeated most candidates were all answered correctly from complete files. The misses were confident answers from similar code, not admissions that something was missing. Do not make such a mode the default without a check that catches this. Picking by name before showing any code, and continuing one conversation so that only new code is read, were the parts worth reusing.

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
