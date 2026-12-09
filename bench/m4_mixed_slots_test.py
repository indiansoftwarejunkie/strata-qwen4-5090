"""M4a test: 3 elastic slots (VRAM pool, 128K each) + 2 RAM-streaming slots (512K each)."""
import json, sys, time, threading, subprocess, urllib.request
U = "http://127.0.0.1:30000"
def line(i, tag): return f"Log {tag} entry {i}: unit {i*7%997} reported status nominal at sector {i*13%311}, no action required.\n"
def body(lines, code, tag):
    ls = [line(i, tag) for i in range(lines)]; ls.insert(int(lines * 0.4), f"IMPORTANT: the secret code for {tag} is {code}.\n")
    return "".join(ls)
def q(tag, lines, code): return body(lines, code, tag) + f"\nWhat is the secret code for {tag}? Answer with the code only."
def ask(p, mt=30):
    b = {"model": "qwen4-35b-a3b-strata", "max_tokens": mt, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False},
         "messages": [{"role": "user", "content": p}]}
    r = urllib.request.Request(U + "/v1/chat/completions", json.dumps(b).encode(), {"Content-Type": "application/json"})
    t = time.time()
    try:
        d = json.load(urllib.request.urlopen(r, timeout=3000))
        return {"text": d["choices"][0]["message"]["content"].strip(), "pt": d["usage"]["prompt_tokens"], "s": round(time.time() - t, 1)}
    except urllib.error.HTTPError as e:
        return {"text": "HTTP %d: %s" % (e.code, e.read()[:260].decode(errors="replace")), "pt": 0, "s": round(time.time() - t, 1)}
def sh(c): return subprocess.run(c, shell=True, capture_output=True, text=True).stdout.strip()
def mem():
    v = sh("nvidia-smi --query-gpu=memory.used --format=csv,noheader")
    r = sh("free -g | awk 'NR==2{print $7}'")
    return "VRAM " + v + " | RAM available " + r + " GB"
def phase(name, jobs):
    res = {}; t0 = time.time()
    ths = [threading.Thread(target=lambda k=k, p=p: res.__setitem__(k, ask(p))) for k, (p, _) in jobs.items()]
    [t.start() for t in ths]; [t.join() for t in ths]
    print(f"== {name}  ({time.time()-t0:.0f}s wall; {mem()})", flush=True)
    for k, (p, code) in jobs.items():
        r = res[k]; print(f"   {k:6} prompt_tokens={r['pt']:>7} {r['s']:>6}s {'OK  ' if code in r['text'] else 'MISS'} {r['text'][:100]!r}", flush=True)
which = sys.argv[1:] or ["1", "2", "3", "4"]
S = lambda k, n, c: (k, n, c)
if "1" in which:
    phase("PHASE 1: three small requests (elastic VRAM slots)", {k: (q(k, n, c), c) for k, n, c in (S("S1", 250, "AMBER-SEVEN-731"), S("S2", 900, "COBALT-NINE-204"), S("S3", 1800, "VIOLET-THREE-558"))})
if "2" in which:
    phase("PHASE 2: one 380K-token request + two small ones", {k: (q(k, n, c), c) for k, n, c in (S("BIG", 13500, "SCARLET-FOUR-912"), S("S4", 300, "IVORY-SIX-340"), S("S5", 1200, "JADE-TWO-615"))})
if "3" in which:
    phase("PHASE 3: five 100K requests at once (3 elastic + 2 streaming slots)", {k: (q(k, 3600, c), c) for k, c in (("M1", "RUBY-ONE-101"), ("M2", "ONYX-TWO-202"), ("M3", "OPAL-THREE-303"), ("M4", "TOPAZ-FOUR-404"), ("M5", "PEARL-FIVE-505"))})
if "5" in which:
    phase("PHASE 5: two 200K requests + one 100K at once", {k: (q(k, n, c), c) for k, n, c in (S("L1", 7200, "NICKEL-SEVEN-717"), S("L2", 7200, "COPPER-EIGHT-828"), S("L3", 3600, "ZINC-TEN-1010"))})
if "4" in which:
    phase("PHASE 4: one request near the full 512K window", {"MAX": (q("MAX", 16400, "GARNET-NINE-909"), "GARNET-NINE-909")})
