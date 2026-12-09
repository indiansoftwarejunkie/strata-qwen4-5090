#!/usr/bin/env bash
# Switch the context size. Usage: set_context.sh 262k|512k|1m [--restart]
#   262k : 262,144 tokens, int8 KV, no YaRN  (the model's trained length; ~25 GB VRAM)
#   512k : 524,288 tokens, int8 KV, YaRN x2  (~28 GB VRAM; the default)
#   1m   : 1,048,576 tokens, 4-bit KV, YaRN x4 (~30 GB VRAM; little headroom for other GPU jobs)
# Rewrites the config; --restart also restarts the systemd service (needs sudo). Without a service, stop the old server and run 03_run.sh.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
case "${1:-}" in
  262k) export CTX=262144  SCALE=1 KV=int8 ;;
  512k) export CTX=524288  SCALE=2 KV=int8 ;;
  1m)   export CTX=1048576 SCALE=4 KV=q4_0 ;;
  *) echo "usage: $0 262k|512k|1m [--restart]"; exit 1 ;;
esac
"$HERE/make_config.sh"
if [ "${2:-}" = "--restart" ]; then
  sudo systemctl restart "${SERVICE:-strata-qwen4}"
  echo "restarted; check: curl -s http://127.0.0.1:${PORT:-30000}/health   (max_context should read $CTX)"
fi
