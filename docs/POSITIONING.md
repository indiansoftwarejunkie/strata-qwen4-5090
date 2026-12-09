# How this relates to existing work

This page is for readers who want to know what the dynamic-slot patch adds, what it builds on, and which claims it does and does not make.

## Summary
The dynamic-slot patch applies well-known ideas (on-demand KV allocation, tiering GPU memory to host RAM, parking idle conversations, prefix reuse) inside one
specific engine (Strata's Qwen4 path) on one consumer GPU. It does not invent these ideas, and it has not been benchmarked against the mainstream serving engines.
What it contributes is the integration for this engine, measurements specific to this model and card, and a few fixes.

## Prior art
Checked by search on 2026-12-07; details of current releases were not re-checked.

| Work | What it does | Relation to this patch |
|---|---|---|
| vLLM / PagedAttention ([paper](https://arxiv.org/pdf/2309.06180)) | KV in fixed blocks allocated on demand; prefix sharing; preemption by swapping blocks to CPU RAM or recomputing | the general idea of on-demand KV, a host tier and reuse; finer-grained (blocks) than per-slot memory |
| vAttention ([paper](https://arxiv.org/pdf/2405.04437)) | keeps KV contiguous in virtual memory and maps physical memory on demand (CUDA virtual memory), no paged kernels | the same mechanism family as the elastic slots; the closest prior art |
| SGLang RadixAttention + HiCache ([blog](https://lmsys.org/blog/2025-09-10-sglang-hicache)) | prefix tree cache; a host-memory (and storage) tier with a page table; blocks demote to host as the device pool fills | tiered KV with automatic demotion; this patch demotes whole idle conversations by timeout |
| llama.cpp server ([unified KV discussion](https://github.com/ggml-org/llama.cpp/discussions/22658)) | `--kv-unified`: slots share one KV pool; idle slots can be purged or saved to a RAM prompt cache; slot save/restore endpoints | a shared pool among slots and idle-slot eviction already exist there |
| Strata's own `--kv-grow` | the single session's K/V takes VRAM only for the cells requests reach, and the expert cache uses the rest | the direct predecessor: the patch extends the idea to several slots with separate capacities, one shared pool, idle release and routing |
| Survey ([arXiv 2607.02574](https://arxiv.org/pdf/2607.02574)) | KV cache management for LLM serving | context |

Strata already had, at the `qwen4-opt` commit this patch is based on: elastic K/V through virtual memory for a single cache, KV streaming from pinned RAM, a RAM
conversation cache with an optional SSD tier, fixed-size batch slots, and a Monitor view with `/metrics`. In the Qwen4 path the elastic mode was switched off whenever
batch slots were on. Strata's `main` branch has moved on since; the patch has not been compared with it or rebased onto it.

## What the patch adds
1. Per-slot context capacity and size-aware slot choice.
2. Elastic slots: each slot's K/V is mapped on demand from a shared VRAM pool and reclaimed least-recently-used.
3. Mixed slot kinds: VRAM slots first, RAM-streamed 512K slots for what does not fit.
4. Idle release: an idle slot parks its conversation in RAM and gives its VRAM back after a timeout; the conversation is restored on the next turn.
5. A hand-back fix: a lone request returns to the single-request fast path after 6 s alone, with no cap on hand-backs.
6. A yield fix: a long cold prompt read stops at a chunk boundary so a waiting short request can run. The stock yield hook crashed the engine when yielding into an
   elastic slot.
7. Settings and dashboard parts for Strata's own SSD conversation cache (the cache is stock; this project enabled and measured it), and a daily usage section.
8. A live dashboard (`/dashboard`) with per-slot state, the pool, idle countdowns and the single-request session. It partly overlaps Strata's Monitor view.

Separately from the patch: `--prefill auto` doubled prompt-reading speed on the RTX 5090, a 4-bit KV cache is what makes 1M context fit, and the build recipe for sm_120 is in
this repository.

## What was measured
One RTX 5090, one model, the project's own tests. Details and conditions are in `RESULTS.md` and `docs/DYNAMIC_SLOTS_PLAN.md`.
* **Idle release:** VRAM fell from 27.6 to 26.5 GB after the timeout; a 105K-token follow-up answered in 2.1-2.4 s from RAM against 12-19 s cold.
* **Memory fit:** five slots (3 x 262K VRAM-elastic and 2 x 512K RAM) used 26.4 GB idle and 28.8 GB under two 211K requests. Two fixed 512K slots in VRAM did not fit.
* **Long requests:** requests of 387K and 473K tokens were served in RAM slots beside small VRAM requests, with correct answers.
* **K/V in RAM against VRAM** (single-request path, same engine and format): 1-6% slower decode, 2-3% slower prompt reading, 3.0 GB less VRAM. The likely reason is the model's
  sparse (top-k) attention, which reads few cache blocks per step; that explanation was not tested.
* **Mixed load:** with two long agent tasks and a chat running together, the chat's worst wait fell from 42.6 s to about 9.4 s after the yield fix, and its cached turns
  from 34-36 s to 0.6 s. Total run time was unchanged.
* **Conversation cache on disk:** an 80K-token conversation resumed in 0.3-0.7 s from the SSD tier (read 278-460 ms) against 8-14 s to read it again.
* **Decode speed:** slots decode much more slowly than the single-request path at depth (129 against 364 tok/s at 128K), and total throughput does not grow with more
  slots (about 400 tok/s is shared).

## What this project claims
* An experimental extension that lets Strata share GPU memory between concurrent requests, park idle conversations in RAM, and serve 512K requests beside small ones on a
  32 GB card, with the measurements above. It has a known, unexplained correctness problem at very long contexts (see the open questions and `docs/AGENT_BENCH.md`).

## What it does not claim
* It is not novel, first or state of the art. The mechanisms exist in vLLM, vAttention, SGLang and llama.cpp, and there is no head-to-head comparison with them.
* It does not raise throughput. The GPU's roughly 400 tok/s is shared. The benefits are memory flexibility, continuity and latency under mixed load.
* RAM-streamed K/V is not shown to be as good as VRAM in general. One model and one GPU were measured, for decode and prompt-reading speed, plus needle retrieval and the
  earlier short-context evaluations. There is no quality evaluation of the 4-bit KV cache at 512K and beyond.

## Open questions and untested areas
* A controlled comparison against fixed slots and, if possible, vLLM, SGLang and llama.cpp on the same multi-user trace.
* An exact-output equality test between the slot path and the single-request path.
* **The lookup-accuracy problem** described in `docs/AGENT_BENCH.md`: find the cause, and check whether it also happens on the stock engine.
* A long run at the card's power limit.
* A test of the sparse-attention explanation above.
* A page-level pool in place of the slot-level one.
* More than one model and GPU, and a rebase onto Strata's current `main`.
