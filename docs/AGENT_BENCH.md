# Long-running agent benchmark (dynamic mode, 2026-12-07)

Tool: `bench/agentbench.py`. Raw results: `bench/results/agentbench_dynamic/` (per-request records and a 2 s hardware/slot series for each scenario).
Setup: the default dynamic mode (3 VRAM-elastic slots up to 262K + 2 RAM slots of 512K), 4-bit KV, `slot_only` off, idle release 120 s, one RTX 5090.

**The work.** An *agent* holds one conversation of about 380K tokens (a service log) and runs 20 turns. Each turn: a fixed tool result plus a question whose
answer is checkable (look up one log entry, then count 1..100). Between turns the agent waits a fixed 3 s (the tool's run time). Temperature 0, thinking off,
fixed prompts: the same agent does the same work in every scenario. The *chat user* keeps a ~6K-token document conversation and asks a short fact question every 6 s.
Every run has its own salt, so no run reuses another's prompt cache. One run per scenario (no repeats yet).

## Results
| scenario | wall | agent total time | agent decode tok/s (median) | cached-turn TTFT (median) | chat TTFT p50 / p95 / max |
|---|---|---|---|---|---|
| A1 alone | 110 s | A1 110 s | 554 | 0.20 s | - |
| A1 + A2 | 206 s | A1 202 s, A2 206 s | A1 185, A2 126 | A1 1.41 s, A2 0.64 s | - |
| A1 + A2 + chat | 215 s | A1 215 s, A2 211 s | A1 104, A2 153 | A1 0.48 s, A2 1.41 s | 0.28 / 30.2 / 42.6 s |
| chat alone | 153 s | - | chat 330 | - | 0.05 / 0.06 / 1.03 s |

A1 against its own run alone: x1.83 total time with a second agent (33% of its decode speed), x1.95 with a second agent and a chat (19%).
Running the two agents back to back would take about 2 x 110 = 220 s, so running them together (206 s) saves only about 6%.

## What the logs show
1. **Cold prompts block everyone.** Prompt reading is serialized. A1's own second turn (a cached turn that took 0.2 s alone) waited **34 s** behind A2's 380K-token
   cold read; A2's first turn waited 90 s in total. In the three-way run two chat turns waited **42.6 s** and **30.2 s** behind the agents' cold reads (19 of 22 chat
   turns were under 1 s). This is the largest user-visible cost: a short request can stall for as long as the longest cold prompt ahead of it.
2. **Two long agents share the GPU badly in slots.** Both ended up in the two RAM slots (their 380K contexts do not fit a 262K VRAM slot). Their decode speeds
   (185 + 126 = 311 tok/s) are well below one agent alone on the fast path (554). A1 alone: 3.7 s per turn; each of two agents: 6.3 s per turn.
3. **Cached turns are slower in slots.** First token 0.6-1.4 s in a slot vs 0.2 s on the fast path.
4. **The hand-back fix works.** When A1 finished, A2's last turn ran at 551 tok/s again (back on the fast path).
5. **Memory was fine.** GPU memory peaked at 26.5-27.1 GiB (solo mode: 28.4), system RAM at 43-49 GiB.
6. **Answers (first three runs only).** Counting was exact in every turn. Looking up one entry in the 380K log was right 16/20 (A1 alone), 16/20, 17/20. At that point
   this looked like a model limit at this length. **Later runs show it is not that simple: see "Lookup accuracy across all runs" below.**

## Lookup accuracy across all runs (unresolved problem)
The benchmark's checkable lookup question (find one log entry at about 380-440K tokens) was scored in every run. The counting answer was right in all of them. The lookup
results, as `A1 / A2` out of 20 turns (a smaller turn count is marked):

| run (in order) | what it was | lookup right |
|---|---|---|
| smoke | 3 turns | 3/3, 3/3 |
| dynamic, A1 alone / A1+A2 / A1+A2+chat | the results above | 16 / 16, 17 / 17, 18 |
| short-first | admission order changed (no yields yet) | 0 / 0 |
| yield, A1+A2 and A1+A2+chat | chunk-boundary yield fixed | 0 / 14 and 0 / 17 |
| read-length, A1+A2 and A1+A2+chat | | 0 / 0 and 13 / 14 |
| trace3 (8 turns) | | 6/8, 6/8 |
| short-first v2 | | 15 / 16 |
| 8K chunk | | 0 / 0 |
| clean build from this repo, A1+A2+chat | | 14 / 0 |

A model that cannot find the entry at 400K tokens would score low everywhere, and the first runs scored 16-18 out of 20. Scores of 0 out of 20 for a whole agent, while the
counting stays perfect, point at something in how that conversation was served, not at the model. A likely candidate is the K/V that a conversation carries when it moves
between the single-request path and a slot, or is paused and resumed by the chunk-boundary yield: a wrong prefix is cached and then reused by every later turn of that
agent. **This has not been tested.** The cause is not known, and neither is whether the problem exists on the stock Strata engine, since the stock engine was not
run on this workload. Treat long-context lookups through the dynamic-slot path with caution until an exact-output comparison (the same conversation through the single-request
path, a slot, and a yield-resume) has been done. The speed and latency results in this page stand as measured; they say nothing about answer correctness.

Only two of these runs' raw files are included under `bench/results/`; the rest were run on the author's server.

**Timing note:** every run above predates the crash fix described in `docs/DYNAMIC_SLOTS_PLAN.md` (`dynslots-m7-crashfix`, 2026-12-22: a slot's draft row could land one cell past its
mapped K/V). That is a separate, now fixed bug, and nobody has shown that it caused the wrong lookups. The lookup-accuracy runs have **not** been repeated on the fixed engine; until
they are, the problem above stays open.

## Caveats
* The counted output is extremely predictable, so the fast path's speculative drafting makes it run at ~555 tok/s; ordinary prose is slower (about 430). Compare scenarios
  with each other, not with prose speeds. In slots that drafting help is smaller, which exaggerates the single-vs-double gap for this kind of output.
* One run per scenario, one GPU, one model; the tool time is a sleep. Thinking mode (which makes agent turns far longer) was not used.
* `tok/s over the wall time` in the raw summary is small (55-58) because the 3 s tool pauses dominate the clock; `tok/s while decoding` is the meaningful one.
* Not yet compared against `mode.sh solo` (one slot, requests queue), nor repeated.

## Leads for improvement
Let a short request cut in at a chunk boundary of a long cold prompt read (done: see the last section; engine tag `dynslots-yield`);
make slot decode use the lookup drafting the fast path has; start a cold agent's read before it is needed (warm-up).

## Test: `STRATA_ADMIT_SHORT_FIRST=65536` (short prompts take the prompt-reading lane first) - no improvement, reverted
Two more runs of the three-way scenario (A1 + A2 + chat) with the setting on (a service override; removed afterwards). Raw log and the second run: `bench/results/agentbench_shortfirst/`.

| run | chat waits over 1 s (send time, wait) | chat TTFT p95 / max |
|---|---|---|
| baseline, default order | 7 s: 2.5 s; 15 s: **42.6 s**; 64 s: **30.2 s** | 30.2 / 42.6 s |
| short-first, run 1 | 2 s: 2.2 s; 21 s: 5.8 s; 27 s: **69.0 s**; 123 s: 1.2 s | up to 69 s |
| short-first, run 2 | 10 s: 2.6 s; 49 s: **26.8 s**; 57 s: 1.6 s; 63 s: **31.0 s** | 26.8 / 31.1 s |

The chat still waited for whole cold reads (26-69 s), and run 1 was worse than the baseline. The setting only reorders requests that are *waiting* for the lane; it cannot
interrupt a read in progress, and once a long read has been admitted the order was already fixed. The wait is the length of the cold read ahead (35-57 s each at 414K tokens).
Conclusion: reordering is not enough; the long read has to be paused at a chunk boundary (the server's `BYIELD` yield, which needs a spare large slot to park the half-read
prompt, and never fired - zero yield log lines), or the read has to be done before the user needs it.

## Chunk-boundary yield: fixed, with short-first as the default (engine tag `dynslots-yield`, 2026-12-08)
The `BYIELD` yield above never fired. Causes found and fixed: the engine did not map memory in the target elastic slot before copying the half-read prompt into it (the copy
failed, the engine exited), the failed copy left a stale CUDA error, a cached turn was counted by its whole prompt (414K) instead of the tokens it must read, and short-first
ordering was off. Now a long cold read stops at a chunk boundary (32768 tokens), the waiting short request runs, and the read resumes in its slot.

Three-way scenario (A1 + A2 + chat), chat waits:

| | worst chat wait | cached agent turns |
|---|---|---|
| before | 42.6 s | 34-36 s |
| after | about 9.4 s | 0.6 s |

Total run time (205-215 s), per-agent decode (183 / 121 tok/s against 185 / 126) and single-request speed did not change. About a third of chat turns still wait 2-9 s
during the agents' cold reads, because a yield can only happen at a chunk boundary. A smaller chunk (`STRATA_NV_CHUNK=0` = 8192 tokens) was tried twice: chat max 2.9 s in one
run and 19.0 s in the other, typical wait slightly higher, prompt reading 3-6% slower. Inconclusive, so the default stays at 32768.

Single request, measured after these changes: decode 436-437 tok/s (three repeats), prompt reading 10.2-11.5K tok/s at 16K / 64K / 200K - the same as before. One reading of
356 tok/s came right after a restart and did not repeat. A day of real use with several sessions at once ran without errors in the engine log; the only
"BYIELD not taken" lines were for reads with 646 tokens left, where not yielding is correct.
