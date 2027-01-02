# RTX 2070 8 GB with 64 GB RAM

Recorded on 2027-01-01 on Windows AMD64 with a Ryzen 7 5700G. The figures come from the hardware runs recorded in the project handoff. Packaging and unit tests do not repeat inference.

| Measurement | Neutrino-2 | Qwen4-35B-A3B |
|---|---|---|
| Runtime | Fermion 0.3.46, CUDA 12.8 | llama.cpp b13876, CUDA 12.4 |
| Context | Automatic 16K, 6 of 24 layers offloaded to RAM | 32768 tokens, CPU experts and MoE cache fit |
| Prefill | 861 tokens/s | 297–350 tokens/s on warm code |
| Decode | 39.74 tokens/s greedy, 37.99 at temperature 0.6 | 47.77–48.19 tokens/s hot, 45.98 with thinking |
| Three questions | 7.26 s, 3/3 correct in MCP analysis | 32.77 s, 3/3 correct on warm 6.7K code, 12–16 decode tokens/s |

The Qwen run used `unsloth/Qwen4-35B-A3B-GGUF` at UD-IQ4_XS (32.04 GB). MTP acceptance reached 89.6%. Hot decode alone does not predict total time for a long code prompt. The workloads and sampling conditions differ, so these timings do not establish a general speed ranking.

## Reuse the settings

The [Fermion profile](../profiles/win-rtx2070-8gb-ram64gb/neutrino-2-fermion.json) leaves context selection to the runtime. The [llama.cpp profile](../profiles/win-rtx2070-8gb-ram64gb/qwen4-35b-a3b-llamacpp.json) contains the full flag list. Set `FRUGAL_LLM_GGUF` to your downloaded file before starting llama-server.

```text
-ngl 99 -cmoe --moe-cache-fit --spec-type draft-mtp --spec-draft-n-max 2
-fa on -ctk q8_0 -ctv q8_0 -c 32768 -np 1 -b 2048 -ub 1024 -t 8 -tb 16
```

## 2027-01-02 Qwen4 file analysis

The RTX 2070 Qwen4 profile opts in to `inference.disableThinkingForNone`. For local llama.cpp requests with normalized effort `none`, the MCP worker sends `chat_template_kwargs.enable_thinking=false`. Higher efforts keep the prior request format. The server flags above are unchanged.

Medians of three runs after warm-up, measured at temperature 0 with one slot and 32K context.

| Workload | Original | Applied |
|---|---:|---:|
| Direct server, fresh code, three facts in one answer | 11.152 s | 10.599 s |
| Direct server, repeated prefix, first token | 0.140 s | 0.120 s |
| Direct server, repeated prefix, short decode | 31.18 tok/s | 30.60 tok/s |
| MCP file analysis, single request | 1.534 s | 1.174 s |
| Same-file follow-up | 2.230 s | 1.130 s |
| Identical follow-up | 1.358 s | 0.251 s |
| Median of the three-request totals | 5.132 s | 2.599 s |

The direct test supplied about 4.4K tokens from five Python modules and explicitly disabled thinking in both runs. It checked the profile schema version, backup function and executable mode. The MCP test used `files.py` with a warm server prefix and requested bare values. The original included unsolicited citations. The applied profile returned the requested values alone in all nine measured responses. Shorter output contributes to the gain. There is no client response cache. These measurements do not establish a general increase in raw model speed.

## Locked v2 evaluation (2027-01-02)

Each of three rounds used a fresh server for a 4.4K-token factual prompt and a ten-line edit. The stdio MCP client then analyzed responses_proxy.py, sync_config.py and mcp_fast.py. The four calls covered a fresh question, a follow-up, its repeat and the first question after a server restart. The last column includes the intervening stop/start. Each time is the median of round totals.

| Version | Strict checks | Four calls (s) | With restart (s) |
|---|---:|---:|---:|
| e0d4ccf | 12/18 | 14.897 | 35.223 |
| 4fdff56 | 18/18 | 7.469 | 26.466 |
| Reinstalled 4fdff56 | 18/18 | 7.461 | 26.191 |

The original added citations to follow-ups and repeats. The 1.997x cumulative ratio includes shorter output. The final range (7.435–7.521 s) overlaps the baseline (7.259–7.534 s). No new setting cleared the 5% gate. Keep the shipped profile and focused excerpts. Slot restoration shortened the post-restart call but raised the total to 7.942 s and exceeded the cold-cache allowance. Expanded AST context increased the first input from 613 to 19,028 tokens.

## Locked v3 evaluation (2027-01-02)

The same Qwen4-35B-A3B-UD-IQ4_XS profile and llama.cpp b13876 flags were used throughout. The test fixed the three input files at 4fdff56 and used a separate cache directory per round. Each round included two MCP initializations, five calls and two managed server restarts. Cross repeats cold after restarting both processes. Edit changes one byte of the port in a temporary file and requires a fresh answer. The SDK client validates the complete answer, reasoning count and coverage.

All times are medians in milliseconds. Init pools both launches. Four calls excludes edit. E2E sums both launches and all five calls per round. With restarts adds both stop/start intervals. Client setup outside the measured operations is excluded.

| Source | Rounds | Strict | Init | Cold | Follow | Repeat | Cross | Edit | Follow KV % | Four calls | E2E | With restarts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| original | 3 | 15/15 | 1,044.03 | 5,129.16 | 2,837.52 | 1,384.92 | 5,004.92 | 6,352.91 | 11.22 | 24,887.57 | 33,465.48 | 72,246.28 |
| baseline | 3 | 15/15 | 1,015.39 | 2,791.85 | 1,834.32 | 401.58 | 2,898.50 | 2,166.98 | 11.19 | 7,908.50 | 12,059.62 | 50,506.16 |
| standard | 1 | 5/5 | 1,059.48 | 2,990.66 | 1,947.74 | 363.82 | 2,925.57 | 2,084.71 | 11.19 | 8,227.80 | 12,431.47 | 51,061.87 |
| windows | 1 | 5/5 | 136.92 | 2,940.80 | 1,820.52 | 378.19 | 2,858.95 | 2,106.54 | 11.19 | 7,998.46 | 10,378.83 | 49,744.62 |
| cache | 1 | 5/5 | 1,051.34 | 2,949.94 | 1,819.61 | 42.20 | 57.54 | 2,753.29 | 11.19 | 4,869.29 | 9,725.25 | 48,008.75 |
| combined | 3 | 15/15 | 193.21 | 2,830.84 | 1,806.24 | 2.59 | 13.99 | 2,811.21 | 11.19 | 4,650.04 | 7,839.00 | 46,717.16 |
| warm | 3 | 15/15 | 163.43 | 2,898.05 | 1,808.70 | 2.68 | 4.70 | 2,793.07 | 11.19 | 4,714.77 | 7,848.24 | 46,205.83 |
| live | 3 | 15/15 | 172.33 | 2,962.06 | 1,858.92 | 2.96 | 4.80 | 2,794.41 | 11.19 | 4,828.74 | 7,985.35 | 46,887.52 |

Original uses e0d4ccf worker code with the locked profile. Baseline uses 4fdff56. Standard measures prompt layout, client and AST reuse. Windows measures binary stdio. Cache measures response reuse alone. Combined moves the lookup ahead of AST selection. Warm also restores recent validated records during startup. Live repeats warm from the working tree.

Live E2E improved 1.51x over baseline and 4.19x over the original. Follow KV stayed at 33/295. The edit call lost the prefix available after an uncached cross request. Cache hits report historical inference counters. These ratios include avoided inference. They do not measure raw model throughput.

The deterministic file-analysis cache stores plaintext replies including coverage in the worker state directory under `responses`. Configure `FRUGAL_LLM_CACHE_DIR` for another private directory or set `FRUGAL_LLM_DISABLE_CACHE=1` before starting MCP to disable it. Every lookup validates paths and hashes fresh bytes, including the tail beyond the excerpt limit. Avoid persistence for sensitive material. Windows fast dispatch serializes tool execution and processes cancellation messages after the current tool returns.
