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
