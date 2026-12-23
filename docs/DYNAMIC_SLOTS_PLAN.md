# Dynamic slot pool: plan and milestones
> Note: `mode.sh` in these logs was the author's own helper for switching between the presets on one machine; with this repo use `PRESET=dynamic|solo|dual` (see README). Binary names like `bin/strata.dynslots-m5` are the author's builds of the same patch.

Companion to `DYNAMIC_SLOTS_DESIGN.md` (analysis). This file is the working plan. Every milestone is one or more commits on the engine
branch `dynslots` (server: `/mnt/ai/strata/Strata`), tagged `dynslots-mN`, with measurements recorded here. Revert point: tag
`baseline-2026-12-06` in both repos.

## Required behaviour (owner's words, restated)
* A pool of up to **X** slots. Nothing is pre-allocated: a slot is **allocated when a request arrives**, sized from the request
  (`prompt + max_tokens`, or a default when unspecified).
* When the request completes the slot is **freed, or kept as a cached conversation**: it is marked **stale** (reusable) but still holds
  that conversation.
* A **continuation** of a stale conversation re-marks the slot **active** and uses it as its cache (no re-read of the history).
* When memory is used up, a new request takes the **oldest stale** slot.
* Memory preference: **VRAM first, then RAM**.

## Slot states
`FREE` (no memory) -> `ACTIVE` (running a request) -> `STALE` (idle, holds a conversation in VRAM) -> `PARKED` (conversation saved in RAM
by the existing park/checkpoint code, slot memory given back) -> restored into a slot on the next turn (~0.7 s per 225K tokens measured).

## What the code already gives us (engine branch `qwen4-5090-local` @ baseline)
* Fixed vector of slot sessions `bslot_ss[stage][slot]` (generate.cpp ~8080-8233), allocated once at startup, each `session_bytes(.., o.max_context ..)`.
* Per-slot park / checkpoint save / restore (~17230, ~17889, ~19549): the "stale -> stored as a cached conversation" path exists.
* Batched windows use CUDA graphs cached by slot layout with an LRU (`set_batch_graph_limit`, ~13536/13619): reallocating a slot means dropping
  the cached graphs that contain it.
* ~34 places in the serving path bound by the global `o.max_context` (lines ~17275-25362): length limits, room, parking. These become per-slot.
* Elastic (VMM) K/V exists for one session (`kvg_*`, ~11646-11850) and is the model for stable addresses; switched off with batch slots (~7848).
* Paged K/V with a pinned-RAM authoritative copy and VRAM page slots exists (KV streaming) and is the RAM tier for milestone M4.

## Milestones
| # | Goal | Done when | Disruption to the live server |
|---|---|---|---|
| M0 | Baselines and tags in both repos | tags exist | none (done) |
| M1 | **Per-slot capacity, still allocated at startup**: `--slot-ctx 524288,131072,32768`; replace the global bounds in slot code with per-slot values; server routes a request to the smallest slot that fits | slots of different sizes decode together; output equals solo output (greedy) for each size | build in `build-dyn/`; one ~15 min test window |
| M2 | **Allocate at admission, free at release** from a VRAM budget (`--slot-pool-mib`), sizes rounded to classes (32K/64K/128K/256K/512K); drop graphs of a reallocated slot; queue when no memory | no slot memory held when idle; many small + one large run; no leaks over a soak | test window |
| M3 | **Stale/active lifecycle with LRU reuse**: finished slots stay `STALE` keyed by conversation; continuation re-activates (grows if needed); new work takes the oldest stale; evicted stale conversations are parked to RAM | cache hit rate in the mixed-load test >= the fixed-slot baseline; no re-reads for continuations | test window |
| M4 | **RAM tier for requests that do not fit VRAM** (per-slot resident window from the existing streaming code) | a 500K request runs next to small ones | test window |
| M5 | Hardening: equality gates, soak at power limit with GPU error monitoring, mixed-load comparison, docs | soak clean for 1 h | test window |

## Test protocol (every milestone)
1. Equality gate: greedy output of each slot size equals solo output for the same prompt (4K, 64K, 256K).
2. `bench/loadtest.py --duration 120 --chats 2 --bg` and a 3-4 user variant; compare chat TTFT p95, coding turn time, cached share against
   `RESULTS.md` (one slot and two slots).
3. GPU watch: `nvidia-smi` temperature/power log, `dmesg` for Xid/NVRM during every run.
4. Record: commit hash, tag, config, results table appended below.

## Working rules
* Builds go to a separate directory (`build-dyn/`); the live `build-q4lite/strata` is not touched until a milestone passes.
* The live server is not restarted for tests without the owner's agreement and a check that it is idle.
* No push to any remote; local commits only. New behaviour sits behind a flag, so the old fixed-slot mode keeps working.

## Defaults to confirm (proposed)
* Max slots X = 4 (hardware limit 8 per window).
* Pool budget = free VRAM left after the weights and the full expert cache, about 8 GB, leaving ~1.5 GB headroom for other GPU programs.
* Size classes: 32K, 64K, 128K, 256K, 512K; unspecified request size = prompt + 32,768 (the shared `max_tokens` default), rounded up.
* A request larger than the largest class is rejected with a clear error (until M4).

## Results log

### M1 - per-slot capacity (engine tag `dynslots-m1`, commit 2b4623dcc) - PASSED 2026-12-06
Setup: `config/presets/strata-qwen4.dyn-m1.json` (parallel 3, `--slot-ctx 524288,131072,32768`, KV streaming 32K window), dev binary.
Test: `bench/m1_slots_test.py` - three requests of ~9K, ~107K and ~373K prompt tokens, alone vs all at once.

| Check | Result |
|---|---|
| Routing (server log) | 373K -> slot 0 (512K), 107K -> slot 1 (128K), 9K -> slot 2 (32K): smallest slot that fits |
| Secret-code lookup, 3 sizes | all correct, identical alone vs concurrent |
| Free-text reply (greedy, 160 tokens) | 300K identical; 8K and 90K identical up to the last open-ended sentence |
| Unmodified baseline, equal slots, same batch path | differs from solo at the same places (chars 323/362) and from mine - so late-word differences come from batch timing, not slot size |
| GPU errors (dmesg Xid/NVRM) | 0 |
| VRAM / RAM | 25.2 GB VRAM; slot sessions 2.2 GiB VRAM in total |

Findings while building (useful for M2):
* `Verifier::init_slots` demanded equal `max_cells`; relaxed to "not larger than the stage's own session". The batch indexer calls already
  use each slot's own `max_cells`; the scratch rows are sized by the stage's (largest) one.
* `BSlot` is reset with `sl = BSlot{}` at five places; any per-slot field must survive that (`reset_keep_cap()`).
* Build loop is fast: a change to `verify.cpp` or `generate.cpp` rebuilds and links in about 5-70 s.
* The server's solo-to-slot promotion and checkpoint park/restore worked across slots of different capacity in this test (not yet stress-tested).
* Not done yet: slots are still allocated at startup; nothing is freed; no stale/active reuse (M2/M3).

### M2 (+ LRU reclaim) - elastic slots (engine tag `dynslots-m2`) - PASSED 2026-12-06
Setup: `config/presets/strata-qwen4.dyn-m2.json` (4 slots, q4_0 KV, `--slot-elastic --slot-init-cells 4096 --slot-reserve-mib 1024`, `--batch-mtp`), dev binary.
Test: `bench/m2_elastic_slots_test.py`.

| Phase | What happened |
|---|---|
| 1. three sizes at once (6.8K / 24.7K / 50.3K prompt tokens) | all answered correctly; each slot mapped only what its request needed (e.g. slot 1: 36K, later 58K cells); VRAM +420 MiB in total |
| 2. two more 50K requests with the pool short | D ran; E waited, then ran after the least-recently-used idle slot was reclaimed (`BFREE`, "20 chunks back to the driver") |
| 3. the first prompt again with a new question | answered in 0.7 s from the slot that still held the conversation |
| GPU errors / crashes | none |

Findings and limits:
* A slot's addresses never move, so no graph invalidation or drafter rebinding was needed (the earlier worry).
* A first run without the server-side fix showed drift: the server's mirror of the pool was optimistic after an engine refusal; fixed by reverting the
  assignment and taking the engine's own free-VRAM figure from the refusal message.
* Free VRAM is volatile (new batch layouts capture CUDA graphs): the reserve must be generous (1024 MiB here); the engine refuses growth instead of failing.
* The pool is small in this configuration (0.4 GiB after a 1 GiB reserve) because the fixed costs are large: the solo session (q4_0, 512K: 3.3 GB),
  each slot's non-K/V state (~0.8 GiB) and each slot drafter (364 MiB). Making the pool large needs M2c below.
* Not done: the solo (single-request) session is still allocated at full size; an idle slot keeps its memory until another request needs it (no idle
  timeout); no RAM tier; no equality-vs-solo run with elastic slots; no soak.

Next (proposed): M2c shrink the fixed costs (elastic solo session, drafter K/V sized by use, slot state), M3 idle timeout and cache-aware
eviction (prefer parked-to-RAM conversations), M4 RAM tier, M5 soak at the power limit.

### M4a - mixed slot kinds: elastic VRAM slots + RAM-streaming slots (engine tag `dynslots-m4a`) - PASSED 2026-12-06
Setup: `config/presets/strata-qwen4.dynamic.json` (`mode.sh dynamic`; binary `bin/strata.dynslots-m4a`): 5 slots, q4_0 KV, `--kv-resident 32768`, `--batch-mtp`,
`--slot-ctx 262144,262144,262144,524288,524288 --slot-elastic --slot-elastic-max 262144 --slot-init-cells 4096 --slot-reserve-mib 1024`.
Slots 0-2 are elastic (K/V in VRAM, mapped on demand from a shared pool of ~857K cells = 4.6 GiB); slots 3-4 (and the single-request session) keep their
whole 512K K/V in pinned RAM with a 32K window in VRAM (2.8 GiB RAM each). Policy: VRAM slots first (the one that must map the least), then RAM slots;
idle elastic slots are reclaimed least-recently-used (`BFREE`); a request that fits no elastic slot goes to a RAM slot.
Test: `bench/m4_mixed_slots_test.py` (secret-code lookups at each size).

| Scenario | Result |
|---|---|
| 3 small requests (7K / 26K / 52K tokens) | VRAM slots, all correct, 8 s wall |
| 387K-token request + 2 small ones at once | the big one in a RAM slot (44 s), the small ones in VRAM slots, all correct |
| 5 x 105K-token requests at once | all correct (prompt reads are serialized, ~10 s each; already-mapped slots are reused instead of growing new ones) |
| 2 x 211K-token requests + 1 x 105K at once | the two 211K ones in VRAM slots (mapped 213K cells each), all correct, 51 s wall |
| 473K-token request (near the 512K window) | correct, 52 s |
| Lone request, this configuration | decode 429 tok/s (solo: 426), prefill 11.2-11.5K tok/s (solo `--prefill auto`: 12.7K; two fixed slots: 5.4K) |
| GPU errors / crashes | none; VRAM 26.4-28.8 GB during the tests, RAM available 16-24 GB |

Fixes found on the way: a slot that shares only a word with the prompt no longer attracts the request (elastic mode requires 256 shared tokens);
the elastic pool counts only elastic slots.

Known limits (next): dynamic mode is experimental and not the boot default; an idle elastic slot keeps its memory until needed (no idle timeout, so ComfyUI
cannot take it); a big request cannot start in VRAM and later spill - it is placed whole; slot drafters (364 MiB each) are fixed; no equality-vs-solo comparison
or soak yet; decode under 3+ simultaneous streams not measured.

### M3 (idle release to RAM) + live dashboard (engine tag `dynslots-m3-dashboard`) - PASSED 2026-12-06; dynamic mode is the boot default
Idle release: `BFREE` now parks the slot's conversation in the RAM cache first (`park_slot`), then returns the K/V chunks to the driver; the server's
idle loop sends it for elastic slots idle longer than `slot_idle_s` (config key / `STRATA_SLOT_IDLE_S`, live via `POST /settings`).

| Test (20 s timeout) | Result |
|---|---|
| two 105K-token conversations in slots, then idle | both parked to RAM (84 ms and 186 ms), 280 chunks each back to the driver, VRAM 27.6 -> 26.5 GB (the baseline) |
| both follow-up turns (new question, same prompt) | 2.3 s and 2.4 s (cold: 12-19 s); restored into free slots |
| a lone request (runs on the single-request path, not a slot) | unaffected; its follow-up came from the RAM cache in 0.9 s (cold 9.5 s) |
| dashboard load run (small, 387K, five 105K, two 211K requests) | 14/14 answers correct, no GPU errors |

Dashboard: `GET /dashboard` + `GET /dashboard/data` (server.py, `dash_data`), a 15-minute history sampled every 2 s, and a slot-decision log. Verified by
rendering the page with a headless browser (`docs/dashboard.png`).
Default: the live config is `strata-qwen4.dynamic.json` (binary `bin/strata.dynslots-m3`, `slot_idle_s` 120); `mode.sh solo` returns to one fast slot on the
baseline binary. Not yet: a soak at the power limit, an equality comparison with solo output, memory returned when no request has run for a long time on the
single-request path.

### Where does a lone request run, and is VRAM faster? (measured 2026-12-06)
A request that has the server to itself runs on the fast single-request session, not in a slot: its K/V is streamed from RAM (small VRAM window), so
the elastic VRAM pool stays untouched. The dashboard has a "Single-request session" card for it (`docs/dashboard_single_request.png`).

| Lone request, 4-bit KV | slot_only off (fast path) | slot_only on (VRAM slot) |
|---|---|---|
| decode, short prompt | 436 tok/s | 371 tok/s |
| decode at 16K / 64K / 128K depth | 391 / 385 / 364 | 241 / 162 / 129 |
| prompt reading | ~11.2K tok/s | ~11.2K tok/s |
| agent-style turn (total) | 0.9 s | 1.3 s |

So the slot path is slower for a single request (batched decode, not VRAM vs RAM). `slot_only` therefore stays off by default (`POST /settings {"defaults":{"slot_only":true}}`).

Same engine, same path, K/V in VRAM vs streamed from RAM (4-bit KV, baseline binary, `--prefill auto`):

| | RAM-streamed | all in VRAM | gain |
|---|---|---|---|
| decode short | 434 | 439 | +1% |
| decode at 64K / 200K / 400K | 425 / 363 / 327 | 440 / 386 / 332 | +3.5% / +6% / +1.5% |
| prompt reading at 16K / 64K / 200K / 400K | 11.1 / 11.5 / 10.5 / 9.3K | 11.4 / 11.7 / 10.8 / 9.5K | +2-3% |
| VRAM idle | 22.7 GB | 25.7 GB | +3.0 GB |

All-VRAM int8 (solo mode) for reference: prompt reading 12.0 / 12.5 / 11.3 / 9.8K tok/s, decode at 200K 414, 28.4 GB. Conclusion: keeping the single-request
session's K/V in RAM costs 2-6%; the 3 GB it saves is worth more as the elastic pool. Decision left to the owner (`mode.sh solo` is the all-VRAM option).

### Hand-back to the fast path (engine tag `dynslots-handback`) - FIXED 2026-12-07
Found from a dashboard screenshot: a long request decoded alone in a slot at 240 tok/s (fast path: ~350) after other requests had overlapped it. The server moves a
request that is alone in a slot back to the single-request fast path, but only twice per request (`SOLO_AGAIN_MAX`). With elastic slots the cap is gone and the rule
is time-based: alone for `SOLO_ALONE_S` (default 6 s, env `STRATA_SOLO_ALONE_S`) -> back to the fast path.

| `bench/handback_test.py`: a 20K-token generation overlapped three times by short requests | tok/s after the last overlap |
|---|---|
| before (cap of two hand-backs) | stays in the slot: 275-281 |
| after (time rule) | back on the fast path about 6 s later: 306-311 |

Each move between the two paths copies the conversation's K/V; the 6 s rule keeps that from happening more than about once per 6 s.

### SSD tier of the conversation cache (Strata's own feature, enabled and measured here; dashboard card is ours; engine tag `dynslots-ssd-usage`) - PASSED 2026-12-09
The SSD tier is part of upstream Strata (`conversation_spill.hpp`, in its history since 2026-11-17); this recipe only turns it on, measures it and adds the dashboard card. The conversation cache (RAM, 15 GiB, 8 conversations) drops its oldest entry when full. With the engine's SSD tier on, an evicted conversation is written to disk in the
background instead, and read back when its conversation continues. It also survives a restart or reboot (persist is keyed by a fingerprint of the model files and the
KV / context configuration, so a changed model or config does not reuse stale entries).

Order of events: a finished request leaves its conversation in its slot (stale); after `slot_idle_s` (120 s) it moves to the RAM cache; when the RAM cache is full the oldest
conversation goes to disk. Disk is touched only when RAM is full.

Config (args in `strata-qwen4.json`; a change needs a restart):
```
"--conversation-spill-dir", "/mnt/ai/strata/conv-spill",
"--conversation-spill-mib", "49152",        (size cap; 0 = off; unset = min(32 GiB, a quarter of the free disk))
"--conversation-spill-persist"             (entries survive a restart)
```

Results (`bench/spilltest.py`, 80K-token conversations, 836-884 MiB each on disk):

| resume of a conversation that is | whole request | disk read |
|---|---|---|
| in the SSD writer's buffer (just evicted) | 0.3 s | none: taken back from RAM in 0.3 ms |
| only on disk, file cache dropped (`drop_caches`) | 0.6 s | 278 ms (about 3 GB/s) |
| only on disk, after 10 GB of other writes | 0.7 s | 382 ms |
| only on disk, after a server restart | 0.8 s | 454-460 ms |
| not cached (cold read of the same prompt) | 7.7-14.6 s | - |

A resume from disk is about 10-15 times faster than re-reading the prompt. Limits: not measured with a truly warm OS file cache; the disk tier's behaviour when it reaches its
cap (oldest dropped, as far as the engine's description says) was not exercised; a conversation that grows past its slot after being resumed was not tested.

Dashboard: a "Conversation cache (SSD)" card (files, GiB of the cap, spilled, read back, last event). The server's log parser had patterns only for another engine's wording;
patterns for this build's three SSD lines were added.

### Daily usage on the dashboard (2026-12-09)
A "Usage" section at the bottom of the dashboard: today's sessions, tokens generated and busy time, and a table of the last 14 days. Kept in `usage-history.json` next to the
config (written every 30 s, survives restarts; full history as JSON at `/dashboard/usage`). A "session" is a request that starts a new conversation (under 10% of its prompt
came from a cache), an approximation because the server has no conversation id. Busy time is wall-clock time with at least one request running (sampled every 2 s), so
overlapping requests count once; the per-request total and decode seconds are kept as well.

### Crash fix: a slot's draft row past its mapped K/V (engine tag `dynslots-m7-crashfix`) - FIXED 2026-12-22
The engine ended about once a day with `verify batch: an illegal memory access was encountered` (GPU Xid 31, a write to an unmapped page). Cause: with `--batch-mtp`,
every window gave each active slot one draft row at position p + 1 without checking the slot's capacity. The finish test after each emitted token lets a slot reach
p = cap - 1, so the next window carried a token row at cap - 1 and a draft row at cap, one cell past what an elastic slot has mapped. The DFlash2 and pipelined planners
already bounded their rows by cap - p - 2; the plain `--batch-mtp` builder did not. Now a slot gets its draft row only where p + 2 <= cap, and otherwise runs that window with
its token alone. It needs a slot that decodes to its mapped limit (admission maps only the prompt + 9 cells), which is why it was rare.

Reproduced on the RTX 5090 (Qwen4-35B-A3B, `--batch 5 --slot-elastic --batch-mtp`) with a ~65.5K-token prompt, a decode past the limit and a second request keeping the engine
in batch windows: the old engine crashed on the first trial with the production signature. The same 14-trial sweep on the fixed engine ran clean, each trial ending at the
limit with `finish=length`; a 24-turn multi-turn run (prompts to 27K) and a 5-parallel burst also ran without a fault. **Not tested:** a non-elastic slot at its full capacity,
which had the same unguarded row.

Diagnostics added (`STRATA_DIAG_ROWS=0` turns them off): every batch window's rows are checked against their slot's mapped cells and a violation is logged with the rows; a GPU
fault reported by a window's sync dumps every row (slot, position, mapped cells) before the engine ends; each hand-off into a slot drains the device so a fault in the copy is
caught there.

### Optional hook before every engine start: `STRATA_PRE_ENGINE_CMD`
The engine sizes its slot pool once, from the VRAM that is free when it starts. Another program on the card (an image or video generator mid-job) can leave it an empty pool:
with ComfyUI rendering, one start saw 296 MiB free, built a pool of 0 cells and refused every request. The server wrapper restarts a crashed engine itself, so a hook outside it
would miss that case. If the environment variable `STRATA_PRE_ENGINE_CMD` is set, the server runs that command just before every engine start (first start and restarts alike).
Unset: nothing happens. A failure or a timeout (`STRATA_PRE_ENGINE_TIMEOUT`, default 60 s) is logged and the engine starts anyway. Tested with a video render running: a service
restart and a killed engine (restarted by the wrapper) each ran the command, which freed the card, and each start sized a full pool.
