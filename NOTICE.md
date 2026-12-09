# Notices

This repository contains only scripts, configuration, small patches and benchmark tooling (MIT, see `LICENSE`).
It does **not** contain model weights or the Strata engine source. It builds on:

| Component | Author | License | Link |
|---|---|---|---|
| Strata inference engine (fork, branch `qwen4-opt`) | Niko1221 and the Strata contributors; fork by alesha-pro | MIT | https://github.com/alesha-pro/Strata (upstream: https://github.com/Niko1221/Strata) |
| Qwen4-35B-A3B (base model) | Qwen team, Alibaba Cloud | Apache-2.0 | https://huggingface.co/Qwen/Qwen4-35B-A3B |
| Qwen4-35B-A3B GGUF quantizations (UD-IQ4_XS, MTP head, mmproj) | Unsloth | Apache-2.0 | https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF |
| lm-evaluation-harness (used for quality evals) | EleutherAI | MIT | https://github.com/EleutherAI/lm-evaluation-harness |

## Changes made to Strata
`patches/0001-iq_pack-guard-none-record.patch` guards a `None` record in `terminal/tools/iq_pack.py`
(fused-expert split path). `scripts/01_build.sh` also derives `make_profile_40x256.py` from the stock
`make_profile.py` by changing one constant (48x512 -> 40x256). Optionally (`DYNAMIC=1 scripts/01_build.sh`) `patches/0002-dynamic-slots-ssd-usage.patch` adds dynamic slots, the yield fix and the dashboard (7 files in `engine/` and
`terminal/serve/`, about 1,450 lines of diff). It is a derivative of Strata under Strata's MIT license and is offered under the same terms. It is unofficial and is not
endorsed by the Strata authors. Nothing else in Strata is modified.

## If you redistribute converted weights
The files produced by `scripts/02_prepare_weights.sh` are modified versions of the Unsloth/Qwen weights
(Apache-2.0 section 4): trunk split from the original GGUF, repacked to Strata's runtime format with some
tensors converted to bf16 (`--compat-bf16`), and the MTP head's experts converted to q4_0. Keep the Apache-2.0
license text and credit the sources above if you publish them.
