#!/usr/bin/env bash
# Render config/strata-qwen4.json.template into $STRATA_HOME/strata-qwen4.json. Does not start anything.
#   PRESET=<dynamic|solo|dual>  use a ready-made config (dynamic needs the engine patch: DYNAMIC=1 ./01_build.sh); CTX/SCALE/KV then do not apply
#   CTX=<tokens> SCALE=<YaRN factor, 1 = off> KV=<int8|q4_0> HOST=<addr> PORT=<port>
set -euo pipefail
STRATA_HOME="${STRATA_HOME:-$HOME/strata}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CTX="${CTX:-524288}"; SCALE="${SCALE:-2}"; KV="${KV:-int8}"; PORT="${PORT:-30000}"; HOST="${HOST:-127.0.0.1}"
CFG="$STRATA_HOME/strata-qwen4.json"; mkdir -p "$STRATA_HOME/conv-spill"
SRC="$HERE/config/strata-qwen4.json.template"
[ -z "${PRESET:-}" ] || SRC="$HERE/config/presets/strata-qwen4.$PRESET.json"
[ -f "$SRC" ] || { echo "no such preset: $PRESET (dynamic, solo or dual)"; exit 1; }
sed "s#@STRATA_HOME@#$STRATA_HOME#g; s#@CTX@#$CTX#g; s#@KV@#$KV#g; s#@PORT@#$PORT#g; s#@HOST@#$HOST#g" \
  "$SRC" > "$CFG"
if [ -n "${PRESET:-}" ]; then :
elif [ "$SCALE" = "1" ]; then   # no YaRN: drop the rope flags
  python3 - "$CFG" <<'PY'
import json,sys; p=sys.argv[1]; c=json.load(open(p)); a=c["args"]
i=a.index("--rope-scaling"); del a[i:i+4]; json.dump(c,open(p,"w"),indent=1)
PY
else
  sed -i "s#\"@SCALE@\"#\"$SCALE\"#" "$CFG"
fi
if [ -n "${PRESET:-}" ]; then echo "wrote $CFG  (preset $PRESET)"; else echo "wrote $CFG  (context $CTX, KV $KV, YaRN x$SCALE)"; fi
