# Qwen4-35B-A3B on a single RTX 5090 with Strata (512K-1M context)

A reproducible recipe for running **Qwen4-35B-A3B** (Unsloth `UD-IQ4_XS`) on one **RTX 5090 (32 GB)** with the
[Strata](https://github.com/alesha-pro/Strata) inference engine, with an OpenAI- and Anthropic-compatible API,
speculative decoding (native MTP), image input, and a context window of up to 1M tokens.

Measured on our machine: **~420 tok/s decode, ~6.5K tok/s prefill, needle retrieval at 517K and 1.02M tokens.**
Full numbers and caveats: [RESULTS.md](RESULTS.md).

> **Status:** this is a community recipe, not an official release. The upstream Strata `qwen4-opt` branch documents an RTX 3090 build;
> this repo adds what was needed for the 5090 (sm_120). The scripts are assembled from the commands that worked on one machine;
> if one breaks on yours, please open an issue.

## What is different from the upstream README
1. **CUDA 13.0 is required** for sm_120. CUDA 12.8 builds but crashes on the prompt path.
2. The build needs **`-DSTRATA_ENABLE_CUDA=ON`** (otherwise you silently get a CPU-only build) and **`-DSTRATA_GEOMETRY=q4_lite`**
   (the default geometry is for a different model and fails at load with "expert geometry is not whole blocks").
3. Pack from the **40-layer trunk GGUF**, not shard 1 directly, and apply a small `iq_pack.py` fix ([patches/](patches/)).
4. The expert-profile tool is hard-coded for 48x512 experts; Qwen4-35B-A3B is 40x256 (handled in `01_build.sh`).
5. The optional 40.5K draft-vocabulary file from the upstream README has no tool in the branch, so we run MTP without it.

## Requirements
* RTX 5090 (32 GB). Other GPUs are untested; the VRAM budget below is for 32 GB.
* ~60 GB system RAM (experts are loaded through RAM at start; the per-layer embedding table stays in RAM).
* ~45 GB disk for weights, ~35 GB download. Linux (we used Ubuntu 22.04, driver 595.112, CUDA 13.0 toolkit), plus git, ninja, a recent cmake, gcc/g++, python 3.10+.

## Quick start
```bash
git clone <this repo> && cd strata-qwen4-5090
export STRATA_HOME=$HOME/strata
./scripts/01_build.sh            # clone + patch + build Strata
./scripts/02_prepare_weights.sh  # download from Hugging Face and convert
export STRATA_API_KEY=choose-a-secret
./scripts/03_run.sh              # serves on 127.0.0.1:30000
```
Then:
```bash
curl http://127.0.0.1:30000/v1/chat/completions \
  -H "Authorization: Bearer $STRATA_API_KEY" -H "Content-Type: application/json" \
  -d '{"model":"qwen4-35b-a3b-strata","messages":[{"role":"user","content":"Hello"}],"max_tokens":200}'
```
OpenAI base URL: `http://127.0.0.1:30000/v1`; Anthropic-style: `/v1/messages`; model name: `qwen4-35b-a3b-strata`.
Thinking is on by default; set `"chat_template_kwargs": {"enable_thinking": false}` per request to turn it off.
To expose the server on a network, set `HOST=0.0.0.0` and keep the API key.

## Context and VRAM (RTX 5090, 32 GB)
| Config | Context | KV | VRAM used* | Notes |
|---|---|---|---|---|
| `set_context.sh 262k` | 262K | int8 | ~25 GB | model's trained length, no YaRN |
| `set_context.sh 512k` (default) | 512K | int8 | ~28.3 GB | YaRN x2; recommended for daily use |
| `set_context.sh 1m` | 1M | 4-bit | ~29.8 GB | YaRN x4, 4-bit KV; ~3 GB headroom, a 1M prompt takes ~4 min |

\*Includes ~0.7 GB used by another process. About 16 GB of this is the expert cache holding all 10,240 experts in VRAM.
The model is trained for 262,144 tokens; longer contexts rely on YaRN and a 4-bit KV is less precise than int8 - retrieval worked
in our tests, but we did not measure reasoning quality at those lengths.

## Changing the context size
Three presets, set with one command (this rewrites `$STRATA_HOME/strata-qwen4.json`; the context is fixed when the server starts):
```bash
./scripts/set_context.sh 262k   # 262,144 tokens, int8 KV, no YaRN
./scripts/set_context.sh 512k   # 524,288 tokens, int8 KV, YaRN x2  (default)
./scripts/set_context.sh 1m     # 1,048,576 tokens, 4-bit KV, YaRN x4
```
Then restart the server:
* **Systemd service:** `./scripts/set_context.sh 1m --restart` (or `sudo systemctl restart strata-qwen4`).
* **Started by hand with `03_run.sh`:** stop it (Ctrl+C) and start it again; `03_run.sh` also takes the settings directly,
  e.g. `CTX=1048576 SCALE=4 KV=q4_0 ./scripts/03_run.sh`.

A restart takes about 15-20 seconds in our setup. Check it took effect with `curl -s http://127.0.0.1:30000/health`; `max_context` should show the new size.

Rules of thumb behind the presets (the engine flags are `--max-context`, `--kv`, `--rope-scaling yarn --rope-scale N`):
* Up to 262,144 tokens needs no YaRN (the model's trained length). Above that, scale = context / 262,144 (x2 for 512K, x4 for 1M).
  YaRN is fixed at startup and applies to short prompts too.
* int8 KV does not fit at 1M on a 32 GB card next to the weights; 1M uses a 4-bit KV cache (`--kv q4_0`), which is less precise.
* Bigger context costs VRAM (see the table above) and some speed at depth, not speed on short prompts. See [RESULTS.md](RESULTS.md) for measured numbers per size.
* To go back, run the preset you want again. If you edited the config by hand, `set_context.sh` overwrites it.

## Dynamic slots and the live dashboard (experimental)
**How to get it:** the dynamic-slot engine is an optional patch on top of the stock Strata source: `DYNAMIC=1 scripts/01_build.sh`, then
`PRESET=dynamic STRATA_API_KEY=... scripts/03_run.sh` (PRESET also takes `solo` and `dual`). The presets bind to 127.0.0.1; set `HOST=` to open the server to a network.
The default build and `03_run.sh` without PRESET are unchanged. It builds on Strata's own `--kv-grow` (elastic K/V for one session); see `docs/POSITIONING.md` for what is
new and what is not.

The `dynamic` preset (`config/presets/strata-qwen4.dynamic.json`) runs five slots on one GPU: three **elastic VRAM slots** (up to 262K
tokens each) that take K/V memory from a shared pool only while they are used, and two **RAM slots** (512K) that hold their whole window in pinned RAM.
A request goes to the VRAM slot that has to map the least, and to a RAM slot when it does not fit (or the pool is short). A slot that stays idle for
`slot_idle_s` seconds (config key, default 120; live: `curl -X POST :30000/settings -d '{"defaults":{"slot_idle_s":60}}'`; 0 = never) parks its conversation
in RAM and gives its VRAM back; the next turn restores it in about two seconds. Measurements and limits: `docs/DYNAMIC_SLOTS_PLAN.md`.

**Dashboard:** open `http://<server>:30000/dashboard` (any machine that can reach the server, e.g. over a VPN). It shows, once a second: tokens/s, requests
running and queued, GPU and RAM use, the conversation cache, the K/V pool split by slot, every slot (VRAM or RAM, active / stale / free, tokens held,
idle time and the countdown to its release, the request it is serving), 15 minutes of charts, the last requests and the slot decisions.
The page is `dashboard/dashboard.html` (a single file, no external libraries, served from `terminal/serve/`). If the server has an API key the page asks for it.

The dashboard's last section keeps a **daily usage** history (sessions, tokens generated, busy time; `usage-history.json` next to the config, JSON at `/dashboard/usage`).

![dashboard](docs/dashboard.png)

**Known issue (found 2026-12-09, not yet understood):** in the long-agent benchmark (`docs/AGENT_BENCH.md`, "Lookup accuracy across all runs"), a
log-entry lookup at about 400K tokens was answered wrongly in every turn for some agents (0/20 in 9 of 25 agent results), in runs after the admission and yield changes,
while counting stayed correct. The cause is unknown; one suspect is how a conversation's K/V is carried between the single-request path, a slot and a paused long read.
Until that is checked, do not rely on the dynamic-slot path for correctness-sensitive work at very long contexts. The `solo` preset serves one request at a time and does not use
slots, and `dual` uses two fixed slots without the elastic memory; neither was run on this workload, so no claim is made for them either way.

**Sharing the card with other GPU programs (ComfyUI and similar):** the engine sizes its slot pool once, from the VRAM free at start. If an image or video generator is running
when the engine (re)starts, the pool can come out empty. Set `STRATA_PRE_ENGINE_CMD` to a command that frees the card (for example, one that asks the other program to unload its
models); the server runs it before every engine start. Details: `docs/DYNAMIC_SLOTS_PLAN.md`.

### Conversation cache on disk (optional, off in the stock config)
A finished conversation is kept in RAM so it can resume without re-reading its prompt (about 8 conversations, 15 GiB). With the SSD tier on (a Strata feature that we enabled and measured; see
`docs/DYNAMIC_SLOTS_PLAN.md`), the oldest ones go to disk instead of being dropped and survive a restart. An 80K-token conversation resumes in about 0.3-0.7 s instead of
8-14 s. Set it in the `args` of `strata-qwen4.json` (restart to apply):
`--conversation-spill-dir <folder>`, `--conversation-spill-mib <size cap in MiB; the dynamic preset uses 49152>`, `--conversation-spill-persist`.
Each 80K tokens take about 0.85 GiB of disk.

## Running as a service
See [config/strata-qwen4.service](config/strata-qwen4.service) (edit the user, paths and key).

## Benchmarks
`bench/` has the throughput test, a needle-in-a-haystack test, and a runner for GSM8K / IFEval / MMLU-Pro / HumanEval through
lm-evaluation-harness (with a small proxy to switch thinking on and off). See [RESULTS.md](RESULTS.md#reproduce).

## Credits and licenses
Strata (MIT) by Niko1221 and contributors, fork by alesha-pro; Qwen4 by the Qwen team (Apache-2.0); GGUF quantizations by Unsloth
(Apache-2.0). This repo is MIT. See [NOTICE.md](NOTICE.md), including what to do if you redistribute converted weights.
