"""A long generation (A) overlapped twice by short requests (B1, B2). Poll the dashboard: where does A run, and how fast, after the others are gone?"""
import json, sys, time, threading, urllib.request
U = "http://127.0.0.1:30000"
def line(i, tag): return f"Log {tag} entry {i}: unit {i*7%997} reported status nominal at sector {i*13%311}, no action required.\n"
def body(lines, tag): return "".join(line(i, tag) for i in range(lines))
def post(p, mt):
    b = {"model": "qwen4-35b-a3b-strata", "max_tokens": mt, "temperature": 0.7, "chat_template_kwargs": {"enable_thinking": False}, "messages": [{"role": "user", "content": p}]}
    r = urllib.request.Request(U + "/v1/chat/completions", json.dumps(b).encode(), {"Content-Type": "application/json"}); t = time.time()
    d = json.load(urllib.request.urlopen(r, timeout=1800)); return d["usage"]["completion_tokens"], round(time.time() - t, 1)
def data():
    try: return json.load(urllib.request.urlopen(U + "/dashboard/data", timeout=5))
    except Exception: return None
res = {}; stamps = []
T0 = time.time()
def runA(): res["A"] = post(body(2500, "A") + "\nNow write a very long, detailed story about a lighthouse keeper, at least 18000 words. Do not stop early.", 20000)
def runB(name, delay): time.sleep(delay); res[name] = post(body(1800, name) + "\nSummarise the first three log entries in one sentence.", 60); stamps.append((name, round(time.time() - T0)))
ths = [threading.Thread(target=runA)] + [threading.Thread(target=runB, args=(n, d)) for n, d in (("B1", 8), ("B2", 20), ("B3", 32))]
[t.start() for t in ths]
rows = []
while any(t.is_alive() for t in ths) or len(rows) < 3:
    d = data()
    if d:
        so = d["solo"]; busy = [s for s in d["slots"] if s["busy"]]
        where = "fast path" if (so["active"] and not busy) else ("slot " + ",".join(str(s["slot"]) for s in busy) if busy else "-")
        tok = (so["tok_s"] if so["active"] and not busy else (busy[0]["request"]["tok_s"] if len(busy) == 1 and busy[0]["request"] else None))
        rows.append((round(time.time() - T0), where, len(busy), tok))
    time.sleep(1)
    if time.time() - T0 > 240: break
print("t(s)  where is A running        busy slots   tok/s (when one request is running)")
last = None
for t, w, n, tok in rows:
    if t % 4 == 0 or w != last:
        print(f"{t:4}  {w:<22} {n:>5}        {tok if tok is None else round(tok)}")
    last = w
print("B1, B2 finished at:", stamps, "| A:", res.get("A"))
