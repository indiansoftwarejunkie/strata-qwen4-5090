#!/usr/bin/env bash
# Download the Unsloth GGUFs and convert them into Strata's runtime format. ~35 GB download, ~45 GB on disk.
# Needs: pip install -U "huggingface_hub[cli]"   (and enough RAM: packing the experts is memory-heavy)
set -euo pipefail
STRATA_HOME="${STRATA_HOME:-$HOME/strata}"
S="$STRATA_HOME/Strata"; M="$STRATA_HOME/models"; PY="$S/terminal/.venv/bin/python"
mkdir -p "$M"; cd "$M"

# Separate calls: passing several --include patterns to one `hf download` treated the extras as filenames.
hf download unsloth/Qwen4-35B-A3B-GGUF --include "UD-IQ4_XS/*"                       --local-dir .
hf download unsloth/Qwen4-35B-A3B-GGUF --include "MTP/mtp-Qwen4-35B-A3B-Q8_0.gguf"   --local-dir .
hf download unsloth/Qwen4-35B-A3B-GGUF --include "mmproj-F16.gguf"                    --local-dir .

# 1. Split off the 40-layer trunk (drops the MTP block blk.40 and the per-layer token-embedding table).
"$PY" "$S/terminal/tools/qwen4_split_gguf.py" \
  --gguf UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf --out Qwen4-35B-A3B-UD-IQ4_XS-trunk40.gguf

# 2. Pack from the TRUNK file (packing shard 1 directly trips over blk.40 / MTP tensors).
"$PY" "$S/terminal/tools/iq_pack.py" --gguf Qwen4-35B-A3B-UD-IQ4_XS-trunk40.gguf --out pack-trunk40b --compat-bf16

# 3. Expert-usage profile for the 40-layer x 256-expert geometry.
"$PY" "$S/terminal/tools/make_profile_40x256.py" --no-base --n-expert 256 --out expert-profile-40x256.bin

# 4. Native MTP (speculative-decoding) head, experts converted to q4_0.
"$PY" "$S/terminal/tools/qwen4_mtp_rt.py" --gguf MTP/mtp-Qwen4-35B-A3B-Q8_0.gguf --out MTP/rt-q4_0 --experts q4_0
echo "weights ready in $M"
