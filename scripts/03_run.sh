#!/usr/bin/env bash
# Start the API server. Listens on 127.0.0.1 only and requires an API key unless you change that.
#   STRATA_API_KEY=mysecret ./03_run.sh            # 512K context (default)
#   CTX=262144 SCALE=1 ./03_run.sh                 # the model's native context, no YaRN
#   CTX=1048576 SCALE=4 KV=q4_0 ./03_run.sh        # 1M context: 4-bit KV + YaRN x4 (see RESULTS.md caveats)
set -euo pipefail
STRATA_HOME="${STRATA_HOME:-$HOME/strata}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
: "${STRATA_API_KEY:?set STRATA_API_KEY (or pass --no-api-key yourself if you really want an open port)}"
export CTX="${CTX:-524288}" SCALE="${SCALE:-2}" KV="${KV:-int8}" PORT="${PORT:-30000}" HOST="${HOST:-127.0.0.1}" STRATA_HOME

"$HERE/scripts/make_config.sh"
CFG="$STRATA_HOME/strata-qwen4.json"
cd "$STRATA_HOME/Strata/terminal"
exec .venv/bin/python -m serve.server --engine strata --config "$CFG" --port "$PORT" --host "$HOST" --api-key "$STRATA_API_KEY"
