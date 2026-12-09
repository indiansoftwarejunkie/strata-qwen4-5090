#!/usr/bin/env python3
"""Long-running multi-agent benchmark for an OpenAI-compatible Strata server.

Each *agent* keeps one growing conversation of about --ctx tokens (a service log) and runs --turns turns. A turn is: a tool result (fixed text)
plus a question with a checkable answer (look up one log entry, then count 1..N). Between turns the agent "runs a tool" for a fixed --tool-s
seconds. Everything is deterministic (temperature 0, thinking off, fixed prompts, fixed tool time), so the same agent can be run alone, with a second
agent, and with a chat user, and the runs compared: per-turn time to first token, per-turn decode tok/s, total time, and overall tok/s.

A *chat* user keeps a small (~6K token) document conversation and asks short fact questions with a fixed think time.

Scenarios (comma separated, run one after another):  A1 (one agent) | A1A2 (two agents) | A1A2C (two agents + chat) | C (chat alone) | A1C
Every scenario run gets its own salt in the first line of each context, so no run reuses another's prompt cache.

  python3 agentbench.py --scenarios A1,A1A2,A1A2C --ctx 400000 --turns 20 --tool-s 3 --out results_dynamic
Environment: QWEN4_BASE (default http://127.0.0.1:30000), QWEN4_MODEL, QWEN4_API_KEY.
"""
import argparse, json, os, statistics, sys, threading, time, urllib.error, urllib.request

BASE = os.environ.get("QWEN4_BASE", "http://127.0.0.1:30000")
MODEL = os.environ.get("QWEN4_MODEL", "qwen4-35b-a3b-strata")
KEY = os.environ.get("QWEN4_API_KEY", "")
TOK_PER_LINE = 32.5           # tokens in one log line (measured); the real prompt size is read back from the server


def headers():
    h = {"Content-Type": "application/json"}
    if KEY:
        h["Authorization"] = "Bearer " + KEY
    return h


def stream_chat(messages, max_tokens):
    """One streaming request. Returns timings and usage; never raises."""
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": 0, "stream": True,
            "stream_options": {"include_usage": True}, "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(BASE + "/v1/chat/completions", json.dumps(body).encode(), headers())
    t_send, t_first, text, usage, err = time.time(), None, [], {}, None
    try:
        with urllib.request.urlopen(req, timeout=3600) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:") or line.endswith("[DONE]"):
                    continue
                d = json.loads(line[5:])
                usage = d.get("usage") or usage
                ch = d.get("choices") or []
                if ch:
                    piece = (ch[0].get("delta") or {}).get("content") or ""
                    if piece:
                        if t_first is None:
                            t_first = time.time()
                        text.append(piece)
    except urllib.error.HTTPError as e:
        err = "HTTP %d %s" % (e.code, e.read()[:200].decode("utf-8", "replace"))
    except Exception as e:                      # connection reset etc.
        err = repr(e)
    t_end = time.time()
    ct = int(usage.get("completion_tokens") or 0)
    det = usage.get("prompt_tokens_details") or {}
    return {"t_send": t_send, "t_first": t_first, "t_end": t_end, "text": "".join(text), "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "cached_tokens": int(det.get("cached_tokens") or 0), "completion_tokens": ct, "error": err,
            "ttft": (t_first - t_send) if t_first else None,
            "decode_tok_s": ((ct - 1) / (t_end - t_first)) if (t_first and ct > 1 and t_end > t_first) else None}


def log_line(tag, i):
    return "Log %s entry %d: unit %d sector %d, status nominal.\n" % (tag, i, (i * 7) % 997, (i * 13) % 311)


class Agent(threading.Thread):
    def __init__(self, name, salt, ctx_tokens, turns, tool_s, count_n, t0, sink):
        super().__init__(daemon=True)
        self.name, self.tag, self.turns, self.tool_s, self.count_n, self.t0, self.sink = name, "%s-%s" % (name, salt), turns, tool_s, count_n, t0, sink
        self.lines = int(ctx_tokens / TOK_PER_LINE)
        self.done_at = None

    def run(self):
        ctx = "".join(log_line(self.tag, i) for i in range(self.lines))
        msgs = [{"role": "user", "content": "You are an operations agent. Below is a service log (%s). I will send tool results and questions; answer exactly in "
                 "the format requested.\n\n%s\nReady?" % (self.tag, ctx)}, {"role": "assistant", "content": "Ready."}]
        for k in range(1, self.turns + 1):
            idx = (k * 7919) % self.lines
            unit, sector = (idx * 7) % 997, (idx * 13) % 311
            obs = "\n".join("metric_%d_%d=%d" % (k, j, (k * 131 + j * 17) % 1000) for j in range(24))
            expected = "%d %d | %s" % (unit, sector, " ".join(str(n) for n in range(1, self.count_n + 1)))
            msgs.append({"role": "user", "content": "[tool result #%d]\n%s\n\nQuestion: in the service log above, find 'Log %s entry %d'. Reply with its unit, its sector, "
                         "a vertical bar, and then the numbers from 1 to %d separated by single spaces - nothing else. Example shape: 12 34 | 1 2 3"
                         % (k, obs, self.tag, idx, self.count_n)})
            r = stream_chat(msgs, max_tokens=self.count_n * 3 + 60)
            ans = r["text"].strip()
            parts = ans.split("|", 1)
            head = parts[0].split()
            retrieval_ok = len(head) >= 2 and head[0] == str(unit) and head[1] == str(sector)
            count_ok = len(parts) == 2 and parts[1].split() == [str(n) for n in range(1, self.count_n + 1)]
            r.update({"who": self.name, "kind": "agent", "turn": k, "retrieval_ok": retrieval_ok, "count_ok": count_ok, "exact_ok": ans == expected})
            self.sink.append(r)
            print("  [%6.1fs] %s turn %2d/%d  prompt %7d  ttft %5.1fs  decode %s tok/s  %s%s" % (
                time.time() - self.t0, self.name, k, self.turns, r["prompt_tokens"], r["ttft"] or -1,
                ("%.0f" % r["decode_tok_s"]) if r["decode_tok_s"] else "-", "ok" if (retrieval_ok and count_ok) else "WRONG", " ERROR " + r["error"] if r["error"] else ""), flush=True)
            if r["error"]:
                break
            msgs.append({"role": "assistant", "content": ans})
            if k < self.turns:
                time.sleep(self.tool_s)            # the tool's fixed run time
        self.done_at = time.time()


class Chat(threading.Thread):
    def __init__(self, salt, turns, think_s, t0, sink, stop):
        super().__init__(daemon=True)
        self.salt, self.turns, self.think_s, self.t0, self.sink, self.stop = salt, turns, think_s, t0, sink, stop

    def run(self):
        facts = ["Fact %d: the access code for project P%d-%s is %s-%d." % (i, i, self.salt, ["RED", "BLUE", "GOLD", "JADE", "ONYX", "RUBY"][i % 6], (i * 37) % 1000) for i in range(190)]
        msgs = [{"role": "user", "content": "Here is a reference list (%s). Answer my questions from it in one short line.\n\n%s\nReady?" % (self.salt, "\n".join(facts))},
                {"role": "assistant", "content": "Ready."}]
        k = 0
        while (self.turns <= 0 or k < self.turns) and not self.stop.is_set():
            k += 1
            i = (k * 53) % 190
            code = "%s-%d" % (["RED", "BLUE", "GOLD", "JADE", "ONYX", "RUBY"][i % 6], (i * 37) % 1000)
            msgs.append({"role": "user", "content": "What is the access code for project P%d-%s? Reply with the code only." % (i, self.salt)})
            r = stream_chat(msgs, max_tokens=40)
            ans = r["text"].strip()
            r.update({"who": "chat", "kind": "chat", "turn": k, "retrieval_ok": code in ans, "count_ok": True, "exact_ok": ans == code})
            self.sink.append(r)
            print("  [%6.1fs] chat    turn %2d  prompt %7d  ttft %5.1fs  %s" % (time.time() - self.t0, k, r["prompt_tokens"], r["ttft"] or -1, "ok" if r["retrieval_ok"] else "WRONG"), flush=True)
            if r["error"]:
                break
            msgs.append({"role": "assistant", "content": ans})
            self.stop.wait(self.think_s)


def dash():
    try:
        req = urllib.request.Request(BASE + "/dashboard/data", headers=headers())
        return json.load(urllib.request.urlopen(req, timeout=5))
    except Exception:
        return None


def wait_idle(min_quiet=20):
    quiet_since = None
    while True:
        d = dash()
        busy = d is None or (d.get("live") or {}).get("state") not in ("idle", None) or any(s["busy"] for s in d.get("slots", []))
        now = time.time()
        if busy:
            quiet_since = None
            print("  (server busy - waiting for it to be idle)", flush=True)
        elif quiet_since is None:
            quiet_since = now
        elif now - quiet_since >= min_quiet:
            return
        time.sleep(5)


def pct(vals, p):
    vals = sorted(v for v in vals if v is not None)
    return vals[min(len(vals) - 1, int(round(p / 100.0 * (len(vals) - 1))))] if vals else None


def med(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def run_scenario(name, a):
    salt = "%s%d" % (name, int(time.time()) % 100000)
    want_a2, want_chat = "A2" in name, name.endswith("C")
    agents_wanted = ["A1"] + (["A2"] if want_a2 else []) if name.startswith("A") else []
    sink, series, stop = [], [], threading.Event()
    wait_idle()
    t0 = time.time()
    print("== scenario %s  (agents: %s, chat: %s)  salt %s" % (name, agents_wanted or "none", want_chat, salt), flush=True)

    def poller():
        while not stop.is_set():
            d = dash()
            if d:
                hw = d.get("hardware") or {}
                series.append({"t": round(time.time() - t0, 1), "tok_s": hw.get("tok_s"), "gpu_util": hw.get("gpu_util"), "gpu_mem_gib": round((hw.get("gpu_mem_used") or 0) / 2**30, 2),
                               "ram_gib": round((hw.get("ram_used") or 0) / 2**30, 2), "gpu_power": hw.get("gpu_power"),
                               "slots_busy": [s["slot"] for s in d.get("slots", []) if s["busy"]], "solo_active": (d.get("solo") or {}).get("active"),
                               "pool_free_cells": (d.get("pool") or {}).get("free_cells")})
            stop.wait(2.0)
    threading.Thread(target=poller, daemon=True).start()
    agents = [Agent(n, salt, a.ctx, a.turns, a.tool_s, a.count, t0, sink) for n in agents_wanted]
    chat = Chat(salt, 0 if agents else a.chat_turns, a.think_s, t0, sink, stop) if want_chat else None
    for t in agents + ([chat] if chat else []):
        t.start()
    for t in agents:
        t.join()
    if chat:
        if not agents:
            chat.join()
        else:
            chat.stop.set()
            chat.join(timeout=300)
    wall = time.time() - t0
    stop.set()
    return summarize(name, sink, series, wall, agents_wanted, want_chat, t0)


def summarize(name, sink, series, wall, agents_wanted, want_chat, t0):
    out = {"scenario": name, "wall_s": round(wall, 1), "agents": {}, "chat": None}
    total_tokens = sum(r["completion_tokens"] for r in sink)
    for who in agents_wanted:
        rs = [r for r in sink if r["who"] == who]
        later = [r for r in rs if r["turn"] > 1]
        end = max((r["t_end"] for r in rs), default=t0)
        out["agents"][who] = {
            "turns_done": len(rs), "total_s": round(end - t0, 1), "first_turn_ttft_s": round(rs[0]["ttft"], 1) if rs and rs[0]["ttft"] else None,
            "later_ttft_median_s": round(med([r["ttft"] for r in later]), 2) if later else None, "later_ttft_p95_s": round(pct([r["ttft"] for r in later], 95), 2) if later else None,
            "decode_tok_s_median": round(med([r["decode_tok_s"] for r in rs]), 1) if rs else None, "decode_tok_s_mean": round(statistics.mean([r["decode_tok_s"] for r in rs if r["decode_tok_s"]]), 1) if any(r["decode_tok_s"] for r in rs) else None,
            "tokens_generated": sum(r["completion_tokens"] for r in rs), "prompt_tokens_last": rs[-1]["prompt_tokens"] if rs else None,
            "cached_share_later": round(sum(r["cached_tokens"] for r in later) / max(1, sum(r["prompt_tokens"] for r in later)), 3) if later else None,
            "retrieval_ok": "%d/%d" % (sum(r["retrieval_ok"] for r in rs), len(rs)), "count_ok": "%d/%d" % (sum(r["count_ok"] for r in rs), len(rs)), "errors": sum(1 for r in rs if r["error"])}
    cs = [r for r in sink if r["who"] == "chat"]
    if cs:
        out["chat"] = {"turns": len(cs), "ttft_median_s": round(med([r["ttft"] for r in cs]), 2), "ttft_p95_s": round(pct([r["ttft"] for r in cs], 95), 2), "ttft_max_s": round(max(r["ttft"] or 0 for r in cs), 2),
                       "total_median_s": round(med([r["t_end"] - r["t_send"] for r in cs]), 2), "decode_tok_s_median": round(med([r["decode_tok_s"] for r in cs]), 1) if any(r["decode_tok_s"] for r in cs) else None,
                       "retrieval_ok": "%d/%d" % (sum(r["retrieval_ok"] for r in cs), len(cs)), "errors": sum(1 for r in cs if r["error"])}
    # overall rate: tokens generated / wall time, and the rate while at least one request was decoding
    spans = sorted((r["t_first"], r["t_end"]) for r in sink if r["t_first"])
    active, cur_s, cur_e = 0.0, None, None
    for s, e in spans:
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                active += cur_e - cur_s
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        active += cur_e - cur_s
    out["overall"] = {"tokens_generated": total_tokens, "tok_s_over_wall": round(total_tokens / wall, 1), "decode_active_s": round(active, 1),
                      "tok_s_while_decoding": round(total_tokens / active, 1) if active else None,
                      "mean_decodes_in_parallel": round(sum(r["t_end"] - r["t_first"] for r in sink if r["t_first"]) / active, 2) if active else None,
                      "gpu_mem_gib_max": max((s["gpu_mem_gib"] for s in series), default=None), "ram_gib_max": max((s["ram_gib"] for s in series), default=None),
                      "gpu_power_w_mean": round(statistics.mean([s["gpu_power"] for s in series if s["gpu_power"]]), 0) if any(s["gpu_power"] for s in series) else None}
    out["_requests"] = [{k: (round(v - t0, 2) if k in ("t_send", "t_first", "t_end") and v else v) for k, v in r.items() if k != "text"} for r in sink]
    out["_series"] = series
    return out


def fmt(v, d=1):
    return "-" if v is None else (("%." + str(d) + "f") % v)


def report(results):
    base = {}
    for r in results:
        if r["scenario"] == "A1" and "A1" in r["agents"]:
            base = r["agents"]["A1"]
    lines = ["| scenario | wall | agents (total time) | per-agent decode tok/s (median) | later-turn TTFT median | chat TTFT p50 / p95 / max | overall tok/s (wall) | tok/s while decoding | decodes in parallel |", "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        ag = r["agents"]
        tot = " / ".join("%s %ss" % (k, fmt(v["total_s"], 0)) for k, v in ag.items()) or "-"
        dec = " / ".join("%s %s" % (k, fmt(v["decode_tok_s_median"], 0)) for k, v in ag.items()) or (("chat " + fmt(r["chat"]["decode_tok_s_median"], 0)) if r["chat"] else "-")
        ttft = " / ".join("%s %ss" % (k, fmt(v["later_ttft_median_s"], 2)) for k, v in ag.items()) or "-"
        c = r["chat"]
        ch = "%s / %s / %s s" % (fmt(c["ttft_median_s"], 2), fmt(c["ttft_p95_s"], 2), fmt(c["ttft_max_s"], 2)) if c else "-"
        o = r["overall"]
        lines.append("| %s | %ss | %s | %s | %s | %s | %s | %s | %s |" % (r["scenario"], fmt(r["wall_s"], 0), tot, dec, ttft, ch, fmt(o["tok_s_over_wall"], 0), fmt(o["tok_s_while_decoding"], 0), fmt(o["mean_decodes_in_parallel"], 2)))
    if base:
        lines += ["", "Agent A1 against its own run alone (the same work every time):", "", "| scenario | A1 total time | slowdown | A1 decode tok/s (median) | vs alone | correct (retrieval / count) |", "|---|---|---|---|---|---|"]
        for r in results:
            a1 = r["agents"].get("A1")
            if a1:
                lines.append("| %s | %ss | x%s | %s | %s%% | %s / %s |" % (r["scenario"], fmt(a1["total_s"], 0), fmt(a1["total_s"] / base["total_s"], 2), fmt(a1["decode_tok_s_median"], 0),
                             fmt(100.0 * a1["decode_tok_s_median"] / base["decode_tok_s_median"], 0) if (a1["decode_tok_s_median"] and base.get("decode_tok_s_median")) else "-", a1["retrieval_ok"], a1["count_ok"]))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenarios", default="A1,A1A2,A1A2C")
    ap.add_argument("--ctx", type=int, default=400000, help="tokens of log context per agent")
    ap.add_argument("--turns", type=int, default=20)
    ap.add_argument("--tool-s", type=float, default=3.0, help="fixed tool run time between agent turns")
    ap.add_argument("--count", type=int, default=100, help="numbers each answer must count (fixes the output length)")
    ap.add_argument("--think-s", type=float, default=6.0, help="chat user think time")
    ap.add_argument("--chat-turns", type=int, default=25, help="turns of a chat that runs alone (with agents it runs until they finish)")
    ap.add_argument("--out", default="agentbench_out")
    ap.add_argument("--cooldown", type=float, default=20.0)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    results = []
    for i, name in enumerate(a.scenarios.split(",")):
        if i:
            time.sleep(a.cooldown)
        res = run_scenario(name.strip(), a)
        results.append(res)
        json.dump(res, open(os.path.join(a.out, "%s.json" % name.strip()), "w"))
        print("  -> %s done in %.0fs: overall %.0f tok/s over the wall time" % (name, res["wall_s"], res["overall"]["tok_s_over_wall"]), flush=True)
    md = report(results)
    open(os.path.join(a.out, "summary.md"), "w").write(md + "\n")
    print("\n" + md)


if __name__ == "__main__":
    main()
