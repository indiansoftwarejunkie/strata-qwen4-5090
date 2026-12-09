# Positioning: what is new here, and what is not

Written for readers of the release who want to know how this relates to existing work. It states what we can claim and what we should not.

## Summary
The dynamic-slot work applies well-known ideas (on-demand KV allocation, tiering GPU memory to host RAM, parking idle conversations, prefix reuse) inside one
specific engine (Strata's Qwen4 path) on one consumer GPU. We did **not** invent these ideas, and we have **not** benchmarked against the mainstream servers.
What is reasonably ours: the integration, several measured results specific to this model and engine, and a set of fixes.

## Prior art (verified by search on 2026-12-07; details of current releases not checked)
| Work | What it does | Relation to ours |
|---|---|---|
| vLLM / PagedAttention ([paper](https://arxiv.org/pdf/2309.06180)) | KV in fixed blocks allocated on demand; prefix sharing; preemption by swapping blocks to CPU RAM or recomputing | the general idea of on-demand KV, host tier and reuse; finer-grained (blocks) than our per-slot memory |
| vAttention ([paper](https://arxiv.org/pdf/2405.04437)) | keeps KV contiguous in virtual memory and maps physical memory on demand (CUDA virtual memory), no paged kernels | the same mechanism family as our elastic slots; closest prior art |
| SGLang RadixAttention + HiCache ([blog](https://lmsys.org/blog/2025-09-10-sglang-hicache)) | prefix tree cache; a host-memory (and storage) tier with a page table; blocks demote to host as the device pool fills | tiered KV with automatic demotion; ours demotes whole idle conversations by timeout |
| llama.cpp server ([unified KV discussion](https://github.com/ggml-org/llama.cpp/discussions/22658)) | `--kv-unified`: slots share one KV pool; idle slots can be purged or saved to a RAM prompt cache; slot save/restore endpoints | shared pool among slots and idle-slot eviction already exist there |
| Strata's own `--kv-grow` (in the stock engine we built on) | the single session's K/V takes VRAM only for the cells requests reach and the expert cache uses the rest | the direct predecessor: our slots extend the idea to several slots with separate capacities, one shared pool, idle release and routing; the stock feature is not a multi-slot pool |
| Survey ([arXiv 2607.02574](https://arxiv.org/pdf/2607.02574)) | KV cache management for LLM serving | context |

Strata itself already had (checked at upstream HEAD, which had no commits after our base): elastic K/V through virtual memory for a single/global cache (several
engine families), KV streaming from pinned RAM, a RAM conversation cache, fixed-size batch slots, and a Monitor tab with `/metrics`. In the Qwen4 path the elastic
mode was explicitly switched off whenever batch slots were on.

## What we added to Strata (commit tags in the engine repo)
1. Per-slot context capacity and size-aware slot choice (`dynslots-m1`).
2. Elastic slots: each slot's K/V mapped on demand from a shared VRAM pool, reclaimed least-recently-used (`dynslots-m2`).
3. Mixed slot kinds, VRAM slots first and RAM-streamed 512K slots for what does not fit (`dynslots-m4a`).
4. Idle release: an idle slot parks its conversation in RAM and gives its VRAM back after a timeout; restore on the next turn (`dynslots-m3-dashboard`).
5. A fix: a lone request returns to the fast path after 6 s alone, with no cap on hand-backs (`dynslots-handback`).
6. A yield fix: a long cold prompt read stops at a chunk boundary so a waiting short request can run; the stock hook crashed the engine when yielding into an elastic slot (`dynslots-yield`).
7. Persistence settings and dashboard parts for Strata's own SSD conversation cache (the cache is stock; we enabled and measured it) and a daily usage section (`dynslots-ssd-usage`).
8. A live dashboard with per-slot state, pool, idle countdown and the single-request session (`/dashboard`); partly overlaps the existing Monitor tab.
9. Findings that need no new code: `--prefill auto` doubled prompt reading on the 5090; q4_0 KV; the build recipe for sm_120.

## What we measured (one RTX 5090, one model, our own tests - see RESULTS.md and DYNAMIC_SLOTS_PLAN.md)
* Idle release: VRAM 27.6 -> 26.5 GB after the timeout; a 105K-token follow-up answered in 2.1-2.4 s from RAM vs 12-19 s cold.
* 5 slots (3 x 262K VRAM-elastic + 2 x 512K RAM) fit at 26.4 GB idle and 28.8 GB under two 211K requests; two fixed 512K slots in VRAM did not fit at all.
* Requests of 387K and 473K tokens served in RAM slots beside small VRAM requests; all answers correct.
* K/V streamed from RAM vs all in VRAM on the single-request path (same engine and format): 1-6% slower decode, 2-3% slower prompt reading, 3.0 GB less VRAM.
  The likely reason is the model's sparse (top-k) attention, which reads few cache blocks per step - **an inference we did not test**.
* Slot decode is much slower than the fast path at depth (129 vs 364 tok/s at 128K); total throughput does not grow with more slots (~400 tok/s shared).

## What we can say
* "An experimental extension that lets Strata share GPU memory between concurrent requests, park idle conversations in RAM, and serve 512K requests beside small
  ones on a 32 GB card, with measurements."
* The measured results above, with their conditions.

## What we should not say
* "novel", "first", or "state of the art": the mechanisms exist in vLLM, vAttention, SGLang and llama.cpp, and we have no comparison with them.
* That it raises throughput: it does not (the GPU's ~400 tok/s is shared). Its benefits are memory flexibility, continuity and latency under mixed load.
* That RAM-streamed K/V is as good as VRAM in general: we measured one model, one GPU, decode and prefill speed only (no quality evaluation of q4_0 at 512K+ beyond
  the earlier short-context evals, and needle retrieval).

## What would strengthen a claim
A controlled comparison against fixed slots and (if possible) vLLM/SGLang/llama.cpp on the same multi-user trace; an exact-output equality test; a soak at the power
limit; a test of the sparse-attention explanation; a page-level (not slot-level) pool; and more than one model and GPU.
