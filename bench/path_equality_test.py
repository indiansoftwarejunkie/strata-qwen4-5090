#!/usr/bin/env python3
"""Does the serving path change the answer? The same long log conversation, the same lookup questions, asked over different paths of the server.

Paths (each uses its own salt, so nothing is shared through the prompt cache):
  solo   the request is alone: the single-request fast path (slot_only off)
  slot   slot_only on: the request is alone but runs in a slot (VRAM-elastic if it fits 262K, else a RAM slot)
  yield  slot_only off; a long cold read is interrupted by short requests so the server pauses it at a chunk boundary (BYIELD) and resumes it in a slot

Each path asks N questions about one conversation (find 'Log <tag> entry <idx>'; the answer is a unit and a sector). The first question reads the log cold; the
rest reuse the cache. A path is suspect if its answers are wrong where the other paths are right.

  python3 path_equality_test.py --sizes 200000,400000 --questions 8 --paths solo,slot,yield --out results_paths
Environment: QWEN4_BASE (default http://127.0.0.1:30000), QWEN4_MODEL, QWEN4_API_KEY, STRATA_ENGINE_LOG (to count yields).
"""
import argparse, json, os, sys, threading, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agentbench as ab   # stream_chat, log_line, BASE, KEY


def post_settings(defaults):
    req = urllib.request.Request(ab.BASE + "/settings", json.dumps({"defaults": defaults}).encode(), ab.headers())
    urllib.request.urlopen(req, timeout=30).read()


def dash():
    return ab.dash() or {}


def engine_log_count(word):
    p = os.environ.get("STRATA_ENGINE_LOG", "/mnt/ai/strata/strata-engine.log")
    try:
        with open(p, "rb") as f:
            return f.read().lower().count(word.encode())
    except OSError:
        return -1


def prefix(tag, ctx_tokens):
    lines = int(ctx_tokens / ab.TOK_PER_LINE)
    ctx = "".join(ab.log_line(tag, i) for i in range(lines))
    msgs = [{"role": "user", "content": "You are an operations agent. Below is a service log (%s). I will send questions; answer exactly in "
             "the format requested.\n\n%s\nReady?" % (tag, ctx)}, {"role": "assistant", "content": "Ready."}]
    return msgs, lines


def question(tag, lines, k):
    idx = (k * 7919) % lines
    unit, sector = (idx * 7) % 997, (idx * 13) % 311
    q = ("Question: in the service log above, find 'Log %s entry %d'. Reply with its unit, its sector, a vertical bar, and then the numbers from 1 to 20 "
         "separated by single spaces - nothing else. Example shape: 12 34 | 1 2 3" % (tag, idx))
    return q, unit, sector, idx


def ask(msgs, q, unit, sector):
    r = ab.stream_chat(msgs + [{"role": "user", "content": q}], max_tokens=120)
    ans = r["text"].strip()
    head = ans.split("|", 1)[0].split()
    r["answer"] = ans
    r["retrieval_ok"] = len(head) >= 2 and head[0] == str(unit) and head[1] == str(sector)
    return r


def run_path(path, size, nq, salt):
    tag = "%s%d-%s" % (path[:2].upper(), size // 1000, salt)
    msgs, lines = prefix(tag, size)
    out = {"path": path, "size": size, "tag": tag, "answers": [], "yields_before": engine_log_count("yield")}
    short_done = []
    if path == "yield":
        first = {}
        q, unit, sector, idx = question(tag, lines, 1)
        t = threading.Thread(target=lambda: first.update(ask(msgs, q, unit, sector)))
        t.start()
        time.sleep(8)                          # the long cold read is under way
        chat_msgs = [{"role": "user", "content": "Reference: the access code for project P1 is RED-37. Answer in one short line. Ready?"}, {"role": "assistant", "content": "Ready."}]
        for i in range(3):                    # short requests that should cut in at a chunk boundary
            r = ab.stream_chat(chat_msgs + [{"role": "user", "content": "What is the access code for project P1? Reply with the code only."}], 20)
            short_done.append(round(r["ttft"] or -1, 1))
            time.sleep(2)
        t.join()
        first.update({"unit": unit, "sector": sector, "idx": idx, "k": 1})
        out["answers"].append(first)
        out["short_ttft_during_read"] = short_done
        rest = range(2, nq + 1)
    else:
        rest = range(1, nq + 1)
    for k in rest:
        q, unit, sector, idx = question(tag, lines, k)
        r = ask(msgs, q, unit, sector)
        r.update({"unit": unit, "sector": sector, "idx": idx, "k": k})
        out["answers"].append(r)
        time.sleep(1)
    out["yields_after"] = engine_log_count("yield")
    ok = sum(1 for a in out["answers"] if a.get("retrieval_ok"))
    out["lookup_right"] = "%d/%d" % (ok, len(out["answers"]))
    print("%-6s %7d tokens  prompt %s  lookup right %s  yield log lines %+d  short-request TTFT during the read %s" % (
        path, size, out["answers"][0].get("prompt_tokens"), out["lookup_right"], out["yields_after"] - out["yields_before"], short_done or "-"), flush=True)
    for a in out["answers"]:
        print("     q%d idx %7d want %s %s  got %-14r %s ttft %.1fs cached %s" % (a["k"], a["idx"], a["unit"], a["sector"], a["answer"][:14], "ok" if a["retrieval_ok"] else "WRONG",
              a["ttft"] or -1, a.get("cached_tokens")), flush=True)
    return out


def run_pair(size, nq, salt, stagger=0.0):
    """Two long conversations at once (like agents A1 and A2 in agentbench.py): both read cold together, then both ask nq questions together."""
    res = {}
    def one(name):
        tag = "%s%d-%s" % (name, size // 1000, salt)
        msgs, lines = prefix(tag, size)
        ans = []
        for k in range(1, nq + 1):
            q, unit, sector, idx = question(tag, lines, k)
            r = ask(msgs, q, unit, sector)
            r.update({"unit": unit, "sector": sector, "idx": idx, "k": k})
            ans.append(r)
            time.sleep(1)
        res[name] = ans
    ts = []
    for i, name in enumerate(("PA", "PB")):
        t = threading.Thread(target=one, args=(name,)); ts.append(t); t.start(); time.sleep(stagger)
    for t in ts:
        t.join()
    out = {"path": "pair", "size": size, "answers_by_agent": res}
    for name, ans in res.items():
        ok = sum(1 for a in ans if a["retrieval_ok"])
        print("pair %s %7d tokens  lookup right %d/%d" % (name, size, ok, len(ans)), flush=True)
        for a in ans:
            print("     q%d idx %7d want %s %s  got %-14r %s ttft %.1fs cached %s" % (a["k"], a["idx"], a["unit"], a["sector"], a["answer"][:14],
                  "ok" if a["retrieval_ok"] else "WRONG", a["ttft"] or -1, a.get("cached_tokens")), flush=True)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sizes", default="200000,400000")
    ap.add_argument("--questions", type=int, default=8)
    ap.add_argument("--paths", default="solo,slot,yield")
    ap.add_argument("--out", default="results_paths")
    ap.add_argument("--pair", action="store_true", help="instead of the paths: two long conversations at once, per size")
    a = ap.parse_args()
    d = dash()
    if any(s.get("busy") for s in d.get("slots", [])) or (d.get("solo") or {}).get("active"):
        sys.exit("the server is busy; run this when it is idle")
    original = bool((d.get("solo") or {}).get("slot_only"))
    os.makedirs(a.out, exist_ok=True)
    salt = time.strftime("%H%M%S")
    results = []
    try:
        for size in [int(x) for x in a.sizes.split(",")]:
            if a.pair:
                post_settings({"slot_only": False})
                results.append(run_pair(size, a.questions, salt))
                json.dump(results, open(os.path.join(a.out, "pair.json"), "w"), indent=1)
                time.sleep(8)
                continue
            for path in a.paths.split(","):
                post_settings({"slot_only": path == "slot"})
                time.sleep(1)
                results.append(run_path(path, size, a.questions, salt))
                json.dump(results, open(os.path.join(a.out, "paths.json"), "w"), indent=1)
                time.sleep(8)                  # let the server go quiet between paths
    finally:
        post_settings({"slot_only": original})
    print("\nsummary (lookup right):")
    for r in results:
        if r["path"] == "pair":
            print("  pair   %7d  %s" % (r["size"], "  ".join("%s %d/%d" % (n, sum(1 for x in v if x["retrieval_ok"]), len(v)) for n, v in r["answers_by_agent"].items())))
        else:
            print("  %-6s %7d  %s" % (r["path"], r["size"], r["lookup_right"]))


if __name__ == "__main__":
    main()
