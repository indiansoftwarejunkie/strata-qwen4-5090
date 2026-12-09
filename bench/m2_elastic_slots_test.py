"""M2 test: elastic slots. Phase 1: three sizes at once. Phase 2: two more big ones (the pool must take memory back from idle slots).
Phase 3: the first prompt again with a new question (a slot that still holds it answers from its cache)."""
import json, sys, time, threading, urllib.request
U = "http://127.0.0.1:30000"
def line(i, tag): return f"Log {tag} entry {i}: unit {i*7%997} reported status nominal at sector {i*13%311}, no action required.\n"
def body(lines, code, tag):
    ls = [line(i, tag) for i in range(lines)]; ls.insert(int(lines * 0.4), f"IMPORTANT: the secret code for {tag} is {code}.\n")
    return "".join(ls)
def q(tag, lines, code, extra=""): return body(lines, code, tag) + f"\nWhat is the secret code for {tag}? Answer with the code only.{extra}"
def ask(p, mt=30):
    b = {"model": "qwen4-35b-a3b-strata", "max_tokens": mt, "temperature": 0, "chat_template_kwargs": {"enable_thinking": False},
         "messages": [{"role": "user", "content": p}]}
    r = urllib.request.Request(U + "/v1/chat/completions", json.dumps(b).encode(), {"Content-Type": "application/json"})
    t = time.time()
    try:
        d = json.load(urllib.request.urlopen(r, timeout=1800))
        return {"text": d["choices"][0]["message"]["content"].strip(), "pt": d["usage"]["prompt_tokens"], "s": round(time.time() - t, 1)}
    except urllib.error.HTTPError as e:
        return {"text": "HTTP %d: %s" % (e.code, e.read()[:260].decode(errors="replace")), "pt": 0, "s": round(time.time() - t, 1)}
def vram():
    import subprocess; return subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader"], capture_output=True, text=True).stdout.strip()
def phase(name, jobs):
    res = {}
    ths = [threading.Thread(target=lambda k=k, p=p: res.__setitem__(k, ask(p))) for k, (p, _) in jobs.items()]
    [t.start() for t in ths]; [t.join() for t in ths]
    print(f"== {name}   (VRAM now {vram()})")
    for k, (p, code) in jobs.items():
        r = res[k]; ok = "OK" if code in r["text"] else "MISS"
        print(f"   {k:6} prompt_tokens={r['pt']:>7} {r['s']:>6}s {ok:4} {r['text'][:110]!r}")
    return res
print("VRAM at start:", vram())
A = ("A", 250, "AMBER-SEVEN-731"); B = ("B", 900, "COBALT-NINE-204"); C = ("C", 1800, "VIOLET-THREE-558")
D = ("D", 1800, "SCARLET-FOUR-912"); E = ("E", 1800, "IVORY-SIX-340")
phase("PHASE 1: three sizes at once", {k: (q(k, n, c), c) for k, n, c in (A, B, C)})
phase("PHASE 2: two more big requests (the pool is short)", {k: (q(k, n, c), c) for k, n, c in (D, E)})
phase("PHASE 3: the first prompt again, new question", {"A2": (q("A", A[1], A[2], " Reply in capital letters."), A[2])})
