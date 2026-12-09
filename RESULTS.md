# Results

**Setup:** RTX 5090 32 GB, Ubuntu 22.04, driver 595.112.07, CUDA 13.0, 60 GB RAM, Strata `qwen4-opt` @ `a8f4598`,
Qwen4-35B-A3B `UD-IQ4_XS`, int8 KV cache, MTP speculative decoding (4 draft tokens), 512K context (YaRN x2).
Single user, nothing else using the GPU (a ComfyUI instance idled alongside, ~0.7 GB).

## Throughput (`bench/tput.py`, streaming, temperature 0)

| | |
|---|---|
| Decode, short prompt (5 runs x 512 tokens) | median **419 tok/s** (min 357, max 448) |
| Prefill speed | 6.3-6.7K tok/s from 4K to 256K tokens; 5.9K at 412K; 5.6K at 517K |
| Decode speed at depth | 435-451 tok/s up to 64K; 388 @128K; 347 @256K; 408 @412K; 389 @517K |

| Prompt tokens | Time to first token | Prefill tok/s |
|---|---|---|
| 972 | 0.2 s | 4,254 |
| 15,635 | 2.3 s | 6,709 |
| 64,192 | 9.5 s | 6,740 |
| 129,447 | 19.6 s | 6,617 |
| 259,996 | 41.2 s | 6,306 |
| 517,363 | 92.0 s | 5,624 |

* **Prefix cache:** 64K-token shared prefix: 10.3 s cold, 2.6 s on later requests with a different question.
* **Concurrency:** the server handles one request at a time. 4 simultaneous clients get about 200 tok/s combined; the last one waits ~4.4 s for its first token.
* Decode speed depends on how well the MTP draft is accepted, so it varies with content (prose vs. code).

## Prompt chunk size: `--prefill auto` doubles prompt-reading speed (added after the runs below)

Every number in this file except this section was measured with `--prefill 512` (the value in the upstream README, sized for a 24 GB card).
On the 5090, `--prefill auto` (the engine picks the chunk, up to 32,768 tokens, by borrowing expert-cache slots during the read) is much faster:

| Prompt tokens | TTFT, `--prefill 512` | TTFT, `--prefill auto` | Prefill tok/s (512 -> auto) |
|---|---|---|---|
| 15,635 | 2.3 s | 1.3 s | 6,709 -> 12,226 |
| 64,191 | 9.5 s | 5.0 s | 6,740 -> 12,719 |
| 129,448 | 19.6 s | 10.5 s | 6,617 -> 12,312 |
| 259,996 | 41.2 s | 23.1 s | 6,306 -> 11,259 |

Decode speed was unchanged (median 426 tok/s) and VRAM use stayed ~28.4 GB. Needle retrieval still passed: 254K tokens in 20.5 s (was ~36-41 s),
517K tokens in 52.5 s and 44.9 s (was 86-92 s). Batch mode (`parallel: 2`) caps the chunk lower and was only measured at `--prefill 512`.

## Long-context retrieval (`bench/ctx_test.py`, single needle, 512K config: int8 KV, YaRN x2)

12 of 12 passed: 4 context sizes x 3 needle depths (0.1 = near the start, 0.9 = near the end).

| Prompt tokens | depth 0.1 | depth 0.5 | depth 0.9 |
|---|---|---|---|
| 31,472 | pass (4.8 s) | pass (4.8 s) | pass (2.4 s) |
| 129,421 | pass (20.1 s) | pass (12.8 s) | pass (12.9 s) |
| 260,023 | pass (40.4 s) | pass (25.2 s) | pass (25.5 s) |
| 517,525 | pass (86.5 s) | pass (57.0 s) | pass (86.8 s) |

Times after the first run at each size are shorter because the server reuses the cached prompt prefix (the filler text before the
needle is identical across depths), so use the throughput table above for prefill speed, not these.

1M configuration (4-bit KV, YaRN x4), tested separately:

| Prompt tokens | Needle depth | Result | Time |
|---|---|---|---|
| 253,918 | 0.3 | pass | 35 s |
| 1,025,134 | 0.5 | pass | 221 s |
| 1,025,134 | 0.05 | pass | 227 s |

Single-needle retrieval is the easiest long-context test. It does **not** show that the model reasons well over
hundreds of thousands of tokens. The model was trained for 262,144 tokens; anything longer relies on YaRN extrapolation.
Multi-needle and aggregation tests (e.g. RULER) were not run.

## 1M configuration (4-bit KV, YaRN x4, `--max-context 1048576`), same tests

Throughput (`TPUT_CTX=1000,16000,64000,256000,500000,980000 python tput.py`):

| Prompt tokens | Time to first token | Prefill tok/s | Decode tok/s at that depth | 512K config, same depth |
|---|---|---|---|---|
| 971 | 0.2 s | 4,738 | 495 | 442 |
| 15,635 | 2.5 s | 6,364 | 443 | 435 |
| 64,191 | 10.1 s | 6,385 | 401 | 451 |
| 259,996 | 43.6 s | 5,957 | 303 | 347 |
| 517,364 | 96.3 s | 5,372 | 274 | 389 |
| 1,024,673 | 231.2 s | 4,433 | 207 | not run |

Short-prompt decode: median 424 tok/s (360-452), the same as 512K. Prefix-cache and concurrency behaviour matched the 512K runs
(64K prefix: 12.1 s cold, 2.7 s warm; the server still handles one request at a time).

Quality, no thinking, vs. the 512K config (differences are within the error bars, so no measurable loss from the 4-bit KV cache / YaRN x4):

| Eval | 1M config | 512K config |
|---|---|---|
| GSM8K, 5-shot (1,319) | 92.65% (+/-0.7) | 92.3% |
| MMLU-Pro, 5-shot (5% sample) | 79.4% (+/-1.5) | 79.1% |
| HumanEval `humaneval_chat` (164) | 94.5% (+/-1.8) | 95.1% |
| IFEval (541) | prompt strict 79.3%, loose 83.7%; instruction strict 85.7%, loose 88.7% | 78.7 / 82.1 / 85.0 / 87.7 |

Needle retrieval on the 1M config: 250K tokens at depths 0.1/0.5/0.9: 3/3 pass; 517K tokens at depths 0.1 and 0.5: 2/2 pass.
Earlier 1M-config runs also passed at 1,025,134 tokens (depths 0.5 and 0.05). The remaining grid cells (517K at depth 0.9, and the
1M row of the grid) were **not completed** because of the incident below.

**Stability incident (cause unknown).** On the 1M config, about 45 minutes into continuous testing, the RTX 5090 dropped off the PCIe bus
(`lspci` showed `rev ff`; `nvidia-smi` could no longer open the device; the NVIDIA driver logged `uvm encountered global fatal error 0x60,
requiring os reboot to recover`) during the last few thousand tokens of a 517K-token prompt. The same prompt size had already passed
repeatedly on both configs, including 1M-token prompts earlier the same day, so we cannot attribute it to the 1M settings; it may be power, PCIe,
thermal or driver related. We did not reproduce it (recovering it needed a host reboot). If you run sustained long-prompt load, watch power and temperature.

## Mixed load: one coding session + two chat users (`bench/loadtest.py`, 512K config, 120 s per phase)

The coding user starts with a ~40K-token prompt and adds ~3K tokens per turn (400-token replies); two chat users send ~300-token replies
with 5-12 s pauses. The server handles one request at a time, so these show queueing, not parallel decoding.

| | Coding alone | 2 chats alone | All three together | All three + Open WebUI-style background title requests |
|---|---|---|---|---|
| Coding, later turns: TTFT median / p95 / max | 0.8 / 0.8 / 0.8 s | - | 0.8 / 2.0 / 2.6 s | 0.8 / 2.2 / 2.5 s |
| Coding, cold session start (~40K tokens) TTFT | 9.6 s | - | 9.4 s | 10.2 s |
| Chat: TTFT median / p95 / max | - | 0.1 / 0.7 / 1.8 s | 1.0 / 6.4 / 7.6 s | 0.9 / 9.3 / 10.2 s |
| Chat: prompt tokens served from cache | - | 96% | 94% | 68% |
| Background title requests: TTFT median / p95 | - | 0.1 / 1.0 s | - | 1.5 / 11.4 s |

* Most requests stay fast. The long waits happen when a chat message arrives just behind a cold ~40K-token prompt (about 10 s) -
  that request cannot be interrupted.
* Background requests (titles, tags) hurt: they use different prompts, so they push parked conversations out of the cache; the chats'
  cached share fell from 94% to 68%, which means more full re-reads of the chat history. Turning those features off in Open WebUI helps.
* Limits of the test: two simulated chat users, contexts up to ~120K tokens; more users, longer chats or bigger cold prompts
  (100K cold = ~15 s, 500K cold = ~90 s) would wait longer.
* GPU during the test: peak 86 C, power at the 575 W limit (peak 579 W), fan up to 99%, SM clock held ~2.8 GHz, no throttling reported.

## Quality (lm-evaluation-harness, `bench/run_evals.sh`, via the OpenAI-compatible endpoint, chat template applied)

| Eval | Mode | Samples | Score |
|---|---|---|---|
| GSM8K, 5-shot | no thinking | 1,319 (full) | **92.3%** flexible-extract (+/-0.7), 92.1% strict |
| GSM8K, 5-shot | thinking | 1,319 (full) | **97.1%** (+/-0.5) |
| IFEval | no thinking | 541 (full) | prompt-level strict 78.7%, loose 82.1%; instruction-level strict 85.0%, loose 87.7% |
| MMLU-Pro, 5-shot CoT | no thinking | ~600 (5% sample) | **79.1%** (+/-1.6) |
| MMLU-Pro, 0-shot | thinking | 247 (2% sample) | **85.8%** (+/-2.2) |
| HumanEval (`humaneval_chat`, pass@1) | no thinking | 164 (full) | **95.1%** (+/-1.7) |
| HumanEval (`humaneval_chat`, pass@1) | thinking | 164 (full) | **97.6%** (+/-1.2) |

Thinking vs. no thinking is not a clean comparison for MMLU-Pro (0-shot vs. 5-shot, and different sample sizes).
Thinking mode cost roughly 1.4x (GSM8K, ~15 vs ~11 min) to 3x (HumanEval, ~8 vs ~2.5 min) the wall time here; the model thinks briefly on easy questions.

**HumanEval note:** lm-eval's stock `humaneval_instruct` task scored every sample 0 through this API. It depends on an assistant
prefill (`gen_prefix`) that `/v1/chat/completions` does not support, plus base-model stop sequences. We use our own
`bench/tasks/humaneval_chat` (the prompt as a normal user message; code taken from the reply's first ```python block).

Notes: these are our own runs on a 4-bit quantization with int8 KV and MTP, not the vendor's published settings, so do not compare
them directly with published scores. Sampled evals have wide error bars (see `results/*/` for the stderr).

## Reproduce
```bash
python think_proxy.py 30001 0 &             # no-thinking proxy   (UPSTREAM / OPENAI_API_KEY for a remote or keyed server)
python think_proxy.py 30002 1 &             # thinking proxy
python think_proxy.py 30003 0 nostop &      # same, with 'stop' stripped (used for HumanEval)
python think_proxy.py 30004 1 nostop &
pip install "lm_eval[api,ifeval,math]"
OPENAI_API_KEY=$STRATA_API_KEY ./run_evals.sh
QWEN4_API_KEY=$STRATA_API_KEY python tput.py
QWEN4_API_KEY=$STRATA_API_KEY python ctx_test.py 500000 0.5
```
