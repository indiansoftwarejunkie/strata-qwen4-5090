#!/usr/bin/env bash
# Build Strata (qwen4-opt branch) for an RTX 5090 (sm_120) with CUDA 13.0, plus the CPU image encoder.
# Needs: git, ninja, a recent cmake (we used 4.5.1; Ubuntu 22.04's 3.22 was too old), gcc/g++, CUDA 13.0 toolkit.
set -euo pipefail
STRATA_HOME="${STRATA_HOME:-$HOME/strata}"
CUDA="${CUDA_HOME:-/usr/local/cuda-13.0}"        # CUDA 12.8 builds but crashes on the prompt path on sm_120 - use 13.x
PIN=a8f45982ba0c63d767e16536334919e94bac1e0b       # the commit these results were measured on
HERE="$(cd "$(dirname "$0")/.." && pwd)"

mkdir -p "$STRATA_HOME"; cd "$STRATA_HOME"
[ -d Strata ] || git clone https://github.com/alesha-pro/Strata.git
cd Strata
git fetch origin && git checkout qwen4-opt && git checkout "$PIN"

# Fix 1: iq_pack.py crashes (NoneType) on the fused-expert split path when packing the trunk GGUF.
git apply --check "$HERE/patches/0001-iq_pack-guard-none-record.patch" 2>/dev/null \
  && git apply "$HERE/patches/0001-iq_pack-guard-none-record.patch" || echo "patch 0001 already applied / not needed"
# Optional (DYNAMIC=1): dynamic slots - per-slot context sizes, K/V memory taken from one shared pool on demand, idle slots park their conversation in RAM,
# chunk-boundary yield, live dashboard at /dashboard (patch 0002; see docs/DYNAMIC_SLOTS_PLAN.md). Then run with PRESET=dynamic ./03_run.sh
if [ "${DYNAMIC:-0}" = "1" ]; then
  git apply --check "$HERE/patches/0002-dynamic-slots-ssd-usage.patch" 2>/dev/null     && git apply "$HERE/patches/0002-dynamic-slots-ssd-usage.patch" || echo "patch 0002 already applied / does not apply: check git status"
fi
# Fix 2: the stock expert-profile tool is hard-coded for 48 layers x 512 experts; Qwen4-35B-A3B is 40 x 256.
sed 's/N_LAYER, N_EXPERT = 48, 512/N_LAYER, N_EXPERT = 40, 256/' terminal/tools/make_profile.py > terminal/tools/make_profile_40x256.py

# Engine. The README omits two flags that Qwen4 needs: STRATA_ENABLE_CUDA=ON and STRATA_GEOMETRY=q4_lite.
# (Without the geometry flag the engine builds fine but fails at load: "expert geometry is not whole blocks".)
cmake -B build-q4lite -S engine -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_ARCHITECTURES=120 \
  -DCUDAToolkit_ROOT="$CUDA" -DCMAKE_CUDA_COMPILER="$CUDA/bin/nvcc" \
  -DSTRATA_ENABLE_CUDA=ON -DSTRATA_GEOMETRY=q4_lite
cmake --build build-q4lite -j"$(nproc)"

# Optional CPU image encoder (0 MiB VRAM) - needed for image input.
cmake -B build-vision -S terminal/tools/vision -DCMAKE_BUILD_TYPE=Release
cmake --build build-vision -j"$(nproc)"

# Python env for the API server (OpenAI + Anthropic compatible) and the packing tools.
python3 -m venv terminal/.venv
terminal/.venv/bin/pip install -r terminal/requirements.txt
echo "built: $STRATA_HOME/Strata/build-q4lite/strata  and  build-vision/bin/strata-vision"
