# Dynamic request slots for Strata: design note and estimate

Status: investigation only, nothing implemented. Based on reading `engine/src/program/generate.cpp` (25,770 lines) and
`terminal/serve/server.py` at Strata commit `a8f4598`, plus the measurements in `RESULTS.md`. Line numbers refer to that commit.
Confidence is medium: I read the allocation, batching and elastic-KV paths, not every kernel that assumes a session layout.

## Goal
Serve several people at once on one RTX 5090 with a 512K context, where a request's memory is sized by the context it actually
needs, so that several small requests run in parallel and one large request can still take most of the memory. Slots should appear
when requests arrive and disappear when they finish (2-4 slots), with idle conversations held in system RAM.

## What the engine does today
* **Fixed slots.** `--batch N` (`"parallel": N`) allocates N full session states at startup, each sized for `--max-context`:
  one `cudaMalloc(session_bytes(g, o.max_context, ...))` plus `session_init` per slot (generate.cpp ~8197-8230).
  The slot count and sizes never change while the server runs.
* **Elastic KV exists, for one session.** `--kv-grow` maps physical memory only for the cells a request reaches, using CUDA virtual
  memory (one reserved address range per K/V pool; addresses never move, so captured CUDA graphs stay valid). The expert cache gives up
  slots to the K/V as it grows and takes them back (`kvg_start`, `kvg_ensure`, `kvg_trim`, generate.cpp ~11646-11850).
  It is explicitly disabled with batch slots: the gate at ~7848 requires `o.batch == 0` ("the batch slots carve their own K/V").
* **Global state.** The elastic-KV and KV-streaming switches are process-wide (`qsa_set_kv_elastic`, `qsa_set_kv_resident`), and the
  growth bookkeeping is one `kvg` struct. That is why all slots share one placement and why a mixed layout (some slots in VRAM,
  some in RAM) is not possible today.
* **Parking.** Finished conversations are copied to RAM and restored later (`--conversation-cache-*`): 90K tokens parked in 134 ms,
  225K in 689 ms. This is already most of an "idle conversation lives in RAM" mechanism.
* **Scheduling.** `server.py` picks a free slot (the one holding the start of the prompt, else the least recently used) and waits
  when none is free (~2385-2440). A batch window holds at most 8 rows.

## Measured facts that bound the design
* Total decode speed does not grow with slots: ~400 tok/s in total however many streams run (two streams: ~200 each). More slots buy
  responsiveness, not throughput.
* After the weights and the full expert cache (16.25 GiB) about 10 GB of VRAM is left for sessions. At ~12.5 KB per token (int8 KV)
  that is ~800K tokens in total across all slots (about double with the 4-bit KV). Dynamic allocation shares that budget better; it does
  not enlarge it.
* A slot costs 1.15 GiB of VRAM plus 5.16 GiB of pinned RAM with the 32K window (`--kv-resident 32768`); 3.64 GiB with a full 512K
  4-bit KV (the two-slot, 512K, all-in-VRAM start failed with "device arena does not fit").
* Batch mode reads prompts 15-25% slower than solo, even with the window raised to 128K. KV streaming is therefore not the cause.
  The cause is not identified. (Solo got 2x faster with `--prefill auto`; batch mode caps the chunk, so the gap probably widens.)

## Proposed design (phases)
**Phase 0 - done / cheap.** `--conversation-cache-slots 8`, `--conversation-cache-min-tokens 2048` (short side requests stop evicting long
conversations), `--prefill auto` in solo (2x prompt speed). No engine change.

**Phase 1 - find and fix the batch-mode prompt slowdown (est. 1-3 days).** Compare chunk size, the "prompt path borrows N cache slots"
loan, and window scheduling between solo and `--batch 2`. Try `--prefill auto` with batch. Output: a measured cause and, if cheap, a fix.

**Phase 2 - elastic K/V for slot sessions (est. 1-2 weeks, the core work).**
1. Make the K/V and indexer pools of each slot session VMM-backed, each with its own reserved range and its own "cells mapped" counter
   (today one global).
2. Allow `--kv-grow` with `--batch`: lift the `o.batch == 0` gate and call `kvg_ensure(prompt + max_tokens + margin)` at slot admission,
   `kvg_trim` at slot release or park.
3. Slot memory is then proportional to the context actually used. Requests with a small prompt and a small `max_tokens` hold little, so
   many can run at once; one large request can grow until the shared pool is exhausted.
4. Admission control: the server already knows `prompt + max_tokens` before a request starts. It must ask the engine for free pool
   space and queue or reject (HTTP 503 with a reason) instead of failing mid-request.

**Phase 3 - 2-4 slots, created when needed (est. ~1 week).** Keep up to N cheap session shells allocated (recurrent GDN state ~0.07 GB,
PLE history), because only the K/V and indexer scale with context. Let the scheduler claim a shell on arrival and free it at the end.
The 8-row window limit and `--batch-mtp` row sharing stay as they are.

**Phase 4 - idle conversations to RAM (est. few days).** Use the existing park/restore for slots that stay idle; policy: park the
least recently used idle slot when the pool is short, restore on the next turn (~0.7 s per 225K tokens).

Rough total: 3-5 weeks of focused work for someone who knows the codebase; I would expect the first usable version (Phases 1-2 for
2 slots) in 1-3 weeks. These are estimates from code reading, not commitments; the largest uncertainty is Phase 2.

## Risks
* **Correctness.** Kernels size buffers from `max_context` (e.g. top-k score buffers use `capacity / 4 + 2` blocks) and CUDA graphs capture
  addresses. Elastic pools must keep addresses fixed (the existing design does) and every per-session buffer must be audited.
  The repo has batch-vs-solo equality gates (`q36_batch_gate.py` style); we would extend them.
* **Upstream drift.** Strata moves fast. Either keep a small, well-isolated patch set or send the work upstream as a pull request.
* **Hardware.** This GPU hung once under sustained load (cause unknown). Debugging memory-mapping code on it is risky; fix power/cooling
  questions first and test on short runs.
* **Quality of service, not capacity.** Four slots share ~400 tok/s, so each runs at ~100 tok/s. This improves fairness and latency,
  not total speed. A heavy agent loop will still slow everyone.

## Test plan
1. Solo vs 2-slot equality gate on identical prompts (greedy), at 4K, 64K, 256K.
2. Mixed-load test (`bench/loadtest.py`) with 2-4 chat users plus a coding loop; compare chat TTFT p95 and coding turn times.
3. Memory: many small requests in parallel, then one 400K request; confirm admission control queues instead of failing.
4. Soak: 1 hour at the 575 W power limit with GPU error log monitoring.

## Decision points for the owner
* Is 2 fixed slots with good defaults enough (Phases 0-1 only), or is the dynamic pool worth weeks of work?
* Fork and maintain, or contribute upstream?
* Before any engine work: resolve the GPU hang (power limit, cable, cooling).

## Revision: one shared, tiered KV pool (VRAM first, then RAM)
Proposal from the owner: treat the ~8 GB of free VRAM and the system RAM as one shared pool; on each request, allocate KV sized from the
request's context (prompt + max_tokens, or a default), taking VRAM first and spilling to RAM when VRAM is full.

**It fits what the engine already has.** KV streaming is already a paged, two-tier design: the QSA pools are made of pages
(`page_size`, `pages = max_cells / page_size`), the authoritative K/V of every cell lives in pinned RAM, and a limited set of VRAM page slots
(`n_slots`, `--kv-resident`) holds what attention needs (core/layer.cpp ~630-930, kernels/cuda/kv_stream.cu). A slot with all pages in VRAM
is the `--kv-resident 0` case. So "VRAM first, RAM after" is a policy on top of existing tiers, not a new memory system.

**Evidence that the RAM tier is cheap for this model.** With KV streaming (32K window, 512K context) decode at 64K/128K/256K depth was
413/398/353 tok/s against 451/388/347 with everything in VRAM, and widening the window to 128K did not speed up prompt reading. Attention is
sparse (top-k blocks), so a decode step reads few pages. Prompt reading was 15-25% slower in batch mode, but not because of the RAM tier.

**What is missing**
1. Pools are per session and fixed at session init (pages and VRAM page slots decided once, from `--max-context` and `--kv-resident`),
   and the resident setting is process-wide (`g_kv_resident`).
2. No global allocator: nothing owns "the free VRAM" and "the free pinned RAM" and hands pages to requests.
3. No admission by size: the server knows `prompt + max_tokens` before a request starts but the engine cannot be told "give this one N cells".
   (Bounded now by the shared default `max_tokens: 32768`, so the "default if unspecified" case is already finite.)
4. No migration: when a new request needs VRAM, an idle request's VRAM pages must be demoted to the RAM copy (the RAM copy is authoritative,
   so demotion is just dropping VRAM page slots; promotion is the existing upload).

**Staged prototype**
* **Prototype A (est. 2-4 days): static size classes.** Create slot sessions of different capacities at startup, e.g. `512K (128K resident)`,
  `128K (all resident)`, `32K (all resident)`; route each request to the smallest class that fits (server.py `pick_slot` + a capacity check).
  Tests the idea end to end (varied sizes in parallel, VRAM-first for small requests) without a shared allocator. Unknown: whether the batched
  verify kernels tolerate slots of different capacity.
* **Prototype B (est. 2-3 weeks): shared page pool.** One VRAM page pool and one pinned-RAM page pool, pages handed to sessions on demand
  (the VMM-backed elastic pools are the model), admission control from `prompt + max_tokens`, demotion of idle sessions' VRAM pages.
* Both need: batch-vs-solo equality gates, and a soak test with GPU error monitoring.

**Memory budget.** Free VRAM after weights and the full expert cache is ~8 GB (about 650K tokens of int8 KV); RAM for KV is about 30 GB
(about 2.4M tokens) once the engine's experts arena and the other services are accounted for. The pool could hold several 512K requests;
the limit becomes compute (about 400 tok/s in total), not memory.
