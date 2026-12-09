import os, json, sys, time, urllib.request

URL   = os.environ.get("QWEN4_URL", "http://127.0.0.1:30000/v1/chat/completions")
MODEL = os.environ.get("QWEN4_MODEL", "qwen4-35b-a3b-strata")
HDR = {"Content-Type": "application/json", **({"Authorization": "Bearer " + os.environ["QWEN4_API_KEY"]} if os.environ.get("QWEN4_API_KEY") else {})}
TARGET = int(sys.argv[1]) if len(sys.argv) > 1 else 258000   # prompt tokens (limit is 262144 incl. output)
DEPTH  = float(sys.argv[2]) if len(sys.argv) > 2 else 0.5    # where to hide the needle (0..1)
NEEDLE = "The secret vault code is PURPLE-ELEPHANT-4721."

def line(i):
    return f"Log entry {i}: unit {i*7%997} reported status nominal at sector {i*13%311}, no action required.\n"

def build(n, with_needle=True):
    ls = [line(i) for i in range(n)]
    if with_needle:
        ls.insert(int(n * DEPTH), NEEDLE + "\n")
    return "".join(ls)

def call(prompt, max_tokens):
    body = {"model": MODEL, "max_tokens": max_tokens, "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(URL, json.dumps(body).encode(), HDR)
    t = time.time()
    with urllib.request.urlopen(req, timeout=1800) as r:
        d = json.load(r)
    return d, time.time() - t

# calibrate tokens-per-line
d, _ = call(build(2000, False), 1)
per_line = d["usage"]["prompt_tokens"] / 2000
n = int((TARGET - 100) / per_line)
print(f"{per_line:.2f} tokens/line -> {n} lines for ~{TARGET} tokens")

q = "\n\nWhat is the secret vault code? Answer with the code only."
d, secs = call(build(n) + q, 64)
ans = d["choices"][0]["message"]["content"].strip()
u = d["usage"]
print(f"prompt_tokens={u['prompt_tokens']}  completion={u['completion_tokens']}  time={secs:.1f}s")
print(f"answer: {ans!r}  ->  {'PASS' if 'PURPLE-ELEPHANT-4721' in ans else 'FAIL'}")