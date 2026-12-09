import json,sys,time,random,urllib.request,os,subprocess
def mk(seed,n):
    r=random.Random(seed); w=[ "".join(r.choice("abcdefghijklmnop") for _ in range(r.randint(3,7))) for _ in range(3000)]
    return " ".join(r.choice(w) for _ in range(n))
def ask(text,tag):
    body={"model":"qwen4-35b-a3b-strata","messages":[{"role":"user","content":text+"\n\nReply with the single word OK."}],"max_tokens":8,"chat_template_kwargs":{"enable_thinking":False}}
    t=time.time(); rq=urllib.request.Request("http://localhost:30000/v1/chat/completions",json.dumps(body).encode(),{"Content-Type":"application/json"})
    d=json.load(urllib.request.urlopen(rq,timeout=900)); dt=time.time()-t
    print(f"{tag}: {dt:.1f}s prompt_tokens={d['usage']['prompt_tokens']}",flush=True); return dt
def cache():
    c=json.load(urllib.request.urlopen("http://localhost:30000/dashboard/data"))["cache"]
    print({k:c.get(k) for k in ("parked","bytes","evictions","parks","restores","disk_on","disk_files","disk_mib","disk_writes","disk_reads")},flush=True)
cmd=sys.argv[1]
if cmd=="fill":
    ask(mk(1,30000),"A cold"); cache()
    for i in range(2,int(sys.argv[2])+1): ask(mk(i,30000),f"filler {i}")
    cache()
elif cmd=="resume":
    ask(mk(1,30000),"A resume"); cache()
