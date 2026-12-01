"""Run the same three-arm fixture benchmark through native local Ollama chat."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from hashlib import sha256
import benchmark_ci_triage as bench
from benchmark_context_tokens import post

class LocalChat:
    def __init__(self):
        self.names={}
        self.count=0
        self.responses=[]
    def __call__(self,url,body,token=None):
        messages=[]
        for source in body["messages"]:
            message={"role":source["role"],"content":source.get("content") or ""}
            if source.get("tool_calls"):
                message["tool_calls"]=[{"function":{"name":c["function"]["name"],"arguments":json.loads(c["function"]["arguments"])}} for c in source["tool_calls"]]
            if source["role"]=="tool":
                message["tool_name"]=self.names[source["tool_call_id"]]
            messages.append(message)
        reply=post(url,{"model":body["model"],"messages":messages,"tools":body["tools"],
                        "stream":False,"think":False,"keep_alive":"10m","options":{"temperature":0}})
        self.responses.append(reply)
        self.count+=1
        message=reply["message"]
        calls=[]
        for i,c in enumerate(message.get("tool_calls") or []):
            identity=f"local-{self.count}-{i}"
            self.names[identity]=c["function"]["name"]
            calls.append({"id":identity,"type":"function","function":{"name":c["function"]["name"],"arguments":json.dumps(c["function"]["arguments"])}})
        value={"role":"assistant","content":message.get("content","")}
        if calls:value["tool_calls"]=calls
        inp=reply.get("prompt_eval_count",0)
        out=reply.get("eval_count",0)
        return {"choices":[{"message":value}],"usage":{"prompt_tokens":inp,"completion_tokens":out,"total_tokens":inp+out}}

def residency():
    return subprocess.check_output(["ollama","ps"],text=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--case",choices=[*bench.CASES,"all"],default="all")
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    bench.MODEL="openbmb/minicpm5:latest"
    bench.ENDPOINT="http://127.0.0.1:11434/api/chat"
    # The shared runner expects a token variable; the native transport never sends it.
    os.environ.setdefault("GROQ_API_KEY","local-unused")
    cases=list(bench.CASES) if args.case=="all" else [args.case]
    snapshots=[]
    for case in cases:
        for helpers,compact,name in [(False,False,"all_llm"),(False,True,"compact"),(True,False,"system_one")]:
            client=LocalChat()
            bench.post=client
            path=args.output/f"{len(snapshots)+1}-{case}-{name}.json"
            before=residency()
            try:
                bench.run(helpers,path,compact=compact,case=case)
            except Exception as exc:
                print(case,name,type(exc).__name__,flush=True)
            after=residency()
            snapshots.append({"case":case,"arm":name,"before":before,"after":after})
            r=json.loads(path.read_text())
            r["local_transport_sha256"]=sha256(Path(__file__).read_bytes()).hexdigest()
            r["native_responses"]=client.responses
            r["gpu_residency"]={"before":before,"after":after}
            path.write_text(json.dumps(r,indent=2),encoding="utf-8")
            tokens=sum(t.get("usage",{}).get("total_tokens",0) for t in r["trace"])
            print(case,name,r["status"],"tokens",tokens,"ms",r["elapsed_ms"],"grade",r["grade"],flush=True)
            (args.output/"gpu-residency.json").write_text(json.dumps(snapshots,indent=2),encoding="utf-8")
    print(residency())
