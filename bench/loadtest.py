"""Mixed-load test: one long-running coding session plus a couple of chat users sharing one server.

Simulates what happens when a coding agent and several Open WebUI chats hit the same single-slot server.
  coding user : a ~40K-token codebase prompt, then turns that each append ~3K tokens of new "files" and ask for ~400 tokens
                (the growing, mostly-cached prefix a coding agent sends). A fresh session starts after 25 turns.
  chat users  : short messages (first one ~1.5K tokens of pasted text), ~300-token replies, 5-12 s think time.
  --bg        : after each chat reply also send a tiny "title generation" request, as Open WebUI does.

Phases (each --duration seconds): coding alone, chats alone, all together. Reports time-to-first-token (TTFT) and totals.

  QWEN4_URL / QWEN4_MODEL / QWEN4_API_KEY  as in the other bench scripts.
  python loadtest.py [--duration 120] [--chats 2] [--bg] [--coding-ctx 40000]
"""
import argparse, json, os, random, statistics, threading, time, urllib.request

URL = os.environ.get("QWEN4_URL", "http://127.0.0.1:30000/v1/chat/completions")
MODEL = os.environ.get("QWEN4_MODEL", "qwen4-35b-a3b-strata")
HDR = {"Content-Type": "application/json",
       **({"Authorization": "Bearer " + os.environ["QWEN4_API_KEY"]} if os.environ.get("QWEN4_API_KEY") else {})}


def filler(tokens, tag):
    return "".join(f"def {tag}_fn_{i}(x):\n    return x * {i % 97} + {i % 13}  # helper {i}\n" for i in range(int(tokens / 22)))


def stream(messages, max_tokens):
    body = {"model": MODEL, "max_tokens": max_tokens, "temperature": 0.3, "stream": True,
            "stream_options": {"include_usage": True}, "chat_template_kwargs": {"enable_thinking": False},
            "messages": messages}
    req = urllib.request.Request(URL, json.dumps(body).encode(), HDR)
    t0 = time.time(); first = None; text = []; usage = {}
    with urllib.request.urlopen(req, timeout=3600) as r:
        for raw in r:
            line = raw.decode().strip()
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            d = json.loads(line[5:])
            usage = d.get("usage") or usage
            ch = d.get("choices") or []
            if ch:
                delta = ch[0].get("delta", {})
                piece = delta.get("content") or ""
                if piece or delta.get("reasoning_content"):
                    first = first or time.time()
                    text.append(piece)
    end = time.time()
    return {"t0": t0, "ttft": (first or end) - t0, "total": end - t0, "text": "".join(text),
            "pt": usage.get("prompt_tokens", 0), "ct": usage.get("completion_tokens", 0),
            "cached": (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)}


def coding_user(stop, out, ctx):
    while not stop.is_set():
        tag = f"c{random.randrange(10**6)}"
        msgs = [{"role": "user", "content": f"Here is a codebase:\n{filler(ctx, tag)}\nSummarize what this module does."}]
        for turn in range(25):
            if stop.is_set():
                return
            r = stream(msgs, 400); r["kind"] = "coding"; r["turn"] = turn; out.append(r)
            msgs += [{"role": "assistant", "content": r["text"]},
                     {"role": "user", "content": f"Here is another file:\n{filler(3000, f'{tag}t{turn}')}\nExplain what changed in one paragraph."}]


QUESTIONS = ["What are the trade-offs between B-trees and LSM trees?", "Give me a quick plan for learning Rust in a month.",
             "Explain eventual consistency to a new engineer.", "Write a regex that matches ISO 8601 dates and explain it.",
             "What should I check before deploying a database migration?", "Summarize the CAP theorem in three sentences."]


def chat_user(stop, out, bg):
    msgs = [{"role": "user", "content": f"Here are my notes:\n{filler(1500, f'n{random.randrange(10**6)}')}\nWhat should I do first?"}]
    while not stop.is_set():
        r = stream(msgs, 300); r["kind"] = "chat"; out.append(r)
        msgs += [{"role": "assistant", "content": r["text"]}, {"role": "user", "content": random.choice(QUESTIONS)}]
        if bg:
            b = stream([{"role": "user", "content": "Generate a 3-5 word title for this chat:\n" + r["text"][:600]}], 30)
            b["kind"] = "bg"; out.append(b)
        stop.wait(random.uniform(5, 12))


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] if xs else float("nan")


def summarize(label, rows):
    print(f"\n### {label}")
    print("| who | requests | TTFT median | TTFT p95 | TTFT max | total time median | cached prompt share |")
    print("|---|---|---|---|---|---|---|")
    for kind in ("coding", "chat", "bg"):
        rs = [r for r in rows if r["kind"] == kind]
        if not rs:
            continue
        if kind == "coding":      # turn 0 of a session is a cold prefill, report it apart from the cached turns
            groups = [("coding (cold start)", [r for r in rs if r["turn"] == 0]), ("coding (later turns)", [r for r in rs if r["turn"] > 0])]
        else:
            groups = [(kind, rs)]
        for name, g in groups:
            if not g:
                continue
            tt = [r["ttft"] for r in g]; tot = [r["total"] for r in g]
            share = sum(r["cached"] for r in g) / max(1, sum(r["pt"] for r in g))
            print(f"| {name} | {len(g)} | {statistics.median(tt):.1f} s | {pct(tt, 95):.1f} s | {max(tt):.1f} s | {statistics.median(tot):.1f} s | {share:.0%} |")
    sys_tok = sum(r["ct"] for r in rows)
    print(f"\ngenerated {sys_tok} tokens in this phase")


def phase(label, duration, coding, chats, bg, ctx):
    stop = threading.Event(); out = []; ths = []
    if coding:
        ths.append(threading.Thread(target=coding_user, args=(stop, out, ctx)))
    for _ in range(chats):
        ths.append(threading.Thread(target=chat_user, args=(stop, out, bg)))
    t0 = time.time()
    [t.start() for t in ths]
    time.sleep(duration); stop.set()
    [t.join() for t in ths]
    summarize(f"{label} ({time.time() - t0:.0f} s)", out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=int, default=120)
    ap.add_argument("--chats", type=int, default=2)
    ap.add_argument("--bg", action="store_true", help="also send Open WebUI-style title-generation requests")
    ap.add_argument("--coding-ctx", type=int, default=40000)
    a = ap.parse_args()
    stream([{"role": "user", "content": "hi"}], 5)   # warm-up
    phase("Coding alone", a.duration, True, 0, False, a.coding_ctx)
    phase(f"{a.chats} chats alone", a.duration, False, a.chats, a.bg, a.coding_ctx)
    phase(f"Coding + {a.chats} chats together" + (" (+ background title requests)" if a.bg else ""), a.duration, True, a.chats, a.bg, a.coding_ctx)
