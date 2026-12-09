"""M1 test: three requests of very different sizes (~8K, ~90K, ~300K tokens): alone ("solo") vs all at once ("concurrent", batch slots).
Two tasks per size: a short secret-code lookup and a longer greedy free-text reply (for exact equality between modes)."""
import json, sys, time, threading, urllib.request
U = "http://127.0.0.1:30000"
def line(i, tag): return f"Log {tag} entry {i}: unit {i*7%997} reported status nominal at sector {i*13%311}, no action required.\n"
def body(tokens, code, tag):
    n = int(tokens / 27); ls = [line(i, tag) for i in range(n)]
    ls.insert(int(n * 0.4), f"IMPORTANT: the secret code for {tag} is {code}.\n")
    return "".join(ls)
CASES = [("A_8K", 8000, "AMBER-SEVEN-731"), ("B_90K", 90000, "COBALT-NINE-204"), ("C_300K", 300000, "VIOLET-THREE-558")]
bodies = {n: body(t, c, n) for n, t, c in CASES}
code_q = {n: bodies[n] + f"\nWhat is the secret code for {n}? Answer with the code only." for n, _, _ in CASES}
gen_q = {n: bodies[n] + f"\nCopy the first three log entries of this log word for word, then say the secret code for {n}, then write one sentence about what a log like this is for." for n, _, _ in CASES}
def ask(p, mt):
    b = {"model": "qwen4-35b-a3b-strata", "max_tokens": mt, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False},
         "messages": [{"role": "user", "content": p}]}
    r = urllib.request.Request(U + "/v1/chat/completions", json.dumps(b).encode(), {"Content-Type": "application/json"})
    t = time.time()
    try:
        d = json.load(urllib.request.urlopen(r, timeout=1800))
        return {"text": d["choices"][0]["message"]["content"].strip(), "pt": d["usage"]["prompt_tokens"], "s": round(time.time() - t, 1)}
    except urllib.error.HTTPError as e:
        return {"text": "HTTP %d: %s" % (e.code, e.read()[:200].decode(errors="replace")), "pt": 0, "s": round(time.time() - t, 1)}
mode = sys.argv[1]
codes, gens = {}, {}
if mode == "solo":
    for n, _, _ in CASES: codes[n] = ask(code_q[n], 40)
    for n, _, _ in CASES: gens[n] = ask(gen_q[n], 160)
else:
    for store, qs, mt in ((codes, code_q, 40), (gens, gen_q, 160)):
        ths = [threading.Thread(target=lambda n=n: store.__setitem__(n, ask(qs[n], mt))) for n, _, _ in CASES]
        [x.start() for x in ths]; [x.join() for x in ths]
for n, t, c in CASES:
    r = codes[n]; print(f"{mode:10} {n:7} code  prompt_tokens={r['pt']:>7} {r['s']:>6}s got={r['text']!r} {'OK' if c in r['text'] else 'MISS'}")
for n, _, _ in CASES:
    r = gens[n]; print(f"{mode:10} {n:7} text  prompt_tokens={r['pt']:>7} {r['s']:>6}s {r['text'][:100]!r}")
json.dump({"codes": {n: codes[n]["text"] for n in codes}, "gen": {n: gens[n]["text"] for n in gens}}, open(f"/mnt/ai/strata/bench/m1_{mode}.json", "w"))
