"""Throughput benchmark for an OpenAI-compatible server (streaming)."""
import json, time, sys, random, statistics, threading, urllib.request
import os
URL = os.environ.get("QWEN4_URL", "http://127.0.0.1:30000/v1/chat/completions"); MODEL = os.environ.get("QWEN4_MODEL", "qwen4-35b-a3b-strata")
HDR = {"Content-Type": "application/json", **({"Authorization": "Bearer " + os.environ["QWEN4_API_KEY"]} if os.environ.get("QWEN4_API_KEY") else {})}

def filler(tokens_target, tpl=27.0, salt=""):
    n = int(tokens_target / tpl)
    return salt + "".join(f"Log entry {i}: unit {i*7%997} reported status nominal at sector {i*13%311}, no action required.\n" for i in range(n))

def stream(prompt, max_tokens, think=False):
    body = {"model": MODEL, "max_tokens": max_tokens, "temperature": 0, "stream": True,
            "stream_options": {"include_usage": True},
            "chat_template_kwargs": {"enable_thinking": think},
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(URL, json.dumps(body).encode(), HDR)
    t0 = time.time(); first = None; last = t0; usage = None
    with urllib.request.urlopen(req, timeout=3600) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data:") or line == "data: [DONE]": continue
            d = json.loads(line[5:])
            if d.get("usage"): usage = d["usage"]
            ch = d.get("choices") or []
            if ch and (ch[0].get("delta", {}).get("content") or ch[0].get("delta", {}).get("reasoning_content")):
                now = time.time()
                if first is None: first = now
                last = now
    end = time.time()
    pt = usage["prompt_tokens"]; ct = usage["completion_tokens"]
    ttft = (first or end) - t0
    dec = ct / (last - first) if first and last > first and ct > 1 else float("nan")
    return dict(prompt_tokens=pt, completion_tokens=ct, ttft=ttft, decode_tps=dec, total=end - t0)

def row(*c): print("| " + " | ".join(str(x) for x in c) + " |", flush=True)

print("## Decode speed (short prompt, 512 new tokens, 5 runs)")
prompts = ["Write a detailed essay on the causes of the French Revolution.", "Implement a red-black tree in Python with insert and delete, and explain it.",
           "Explain how TCP congestion control works, step by step.", "Write a short story about a lighthouse keeper and a storm.", "Explain the differences between B-trees and LSM trees."]
stream("hi", 5)
res = [stream(p, 512) for p in prompts]
row("run", "prompt tok", "new tok", "TTFT s", "decode tok/s")
row("---", "---", "---", "---", "---")
for i, r in enumerate(res): row(i + 1, r["prompt_tokens"], r["completion_tokens"], f'{r["ttft"]:.2f}', f'{r["decode_tps"]:.0f}')
d = [r["decode_tps"] for r in res]; print(f"\nmedian decode {statistics.median(d):.0f} tok/s, min {min(d):.0f}, max {max(d):.0f}\n", flush=True)

print("## Prefill + decode vs context depth (cold prompt each time, 200 new tokens)")
row("target ctx", "prompt tok", "TTFT s", "prefill tok/s", "decode tok/s @depth")
row("---", "---", "---", "---", "---")
for tgt in [int(x) for x in os.environ.get("TPUT_CTX", "1000,4000,16000,32000,64000,128000,256000,400000,500000").split(",")]:
    p = filler(tgt, salt=f"Session {random.random()}\n") + "\nSummarise the log above in one sentence."
    r = stream(p, 200)
    row(tgt, r["prompt_tokens"], f'{r["ttft"]:.1f}', f'{r["prompt_tokens"]/r["ttft"]:.0f}', f'{r["decode_tps"]:.0f}')

print("\n## Prefix-cache reuse (64K shared prefix, then 3 different questions)")
pre = filler(64000, salt=f"Doc {random.random()}\n")
row("request", "prompt tok", "TTFT s")
row("---", "---", "---")
for i, q in enumerate(["How many entries mention sector 5?", "What is the last unit number?", "Is any status not nominal?"]):
    r = stream(pre + "\n" + q, 40); row("cold" if i == 0 else f"warm {i}", r["prompt_tokens"], f'{r["ttft"]:.2f}')

print("\n## Concurrency (4K prompt, 256 new tokens each)")
row("clients", "wall s", "aggregate tok/s", "per-request decode tok/s", "worst TTFT s")
row("---", "---", "---", "---", "---")
for n in [1, 2, 4]:
    out = [None] * n
    def w(i): out[i] = stream(filler(4000, salt=f"c{n}-{i}-{random.random()}\n") + "\nSummarise.", 256)
    t = time.time(); ths = [threading.Thread(target=w, args=(i,)) for i in range(n)]
    [x.start() for x in ths]; [x.join() for x in ths]; wall = time.time() - t
    tot = sum(o["completion_tokens"] for o in out)
    row(n, f"{wall:.1f}", f"{tot/wall:.0f}", f'{statistics.mean(o["decode_tps"] for o in out):.0f}', f'{max(o["ttft"] for o in out):.1f}')
