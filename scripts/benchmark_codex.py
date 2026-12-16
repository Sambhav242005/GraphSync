"""Codex CLI structured-decision adapter for the shared synthetic evidence benchmark.

Each request is an isolated codex exec invocation. Tool decisions are JSON actions
executed by the fixture dispatcher, not native Codex tools. CLI overhead is included.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from time import perf_counter, sleep
from types import SimpleNamespace
from hashlib import sha256
import benchmark_ci_triage as bench

def run_codex(command, *, input, cwd, timeout, **kwargs):
    """Collect completed turns without waiting on inherited child pipe handles."""
    output=Path(command[command.index('--output-last-message')+1])
    deadline=perf_counter()+timeout
    completed_at=None
    terminated=False
    with tempfile.TemporaryDirectory(prefix='codex-transport-',dir=cwd,ignore_cleanup_errors=True) as temp:
        stdout_path=Path(temp)/'stdout.jsonl';stderr_path=Path(temp)/'stderr.log'
        with stdout_path.open('w',encoding='utf-8') as stdout,stderr_path.open('w',encoding='utf-8') as stderr:
            process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,cwd=cwd,
                                     text=True,encoding='utf-8',creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            try:
                process.stdin.write(input);process.stdin.close()
                while process.poll() is None:
                    raw=stdout_path.read_text(encoding='utf-8',errors='replace')
                    complete=False
                    for line in raw.splitlines():
                        try:event=json.loads(line)
                        except ValueError:continue
                        if event.get('type')=='turn.completed' and 'usage' in event:complete=True
                    if complete and output.exists():
                        completed_at=completed_at or perf_counter()
                        if perf_counter()-completed_at>=3:terminated=True;break
                    if perf_counter()>=deadline:terminated=True;break
                    sleep(0.1)
            finally:
                if process.poll() is None:
                    if os.name=='nt':subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10)
                    else:process.kill()
                    process.wait(timeout=10)
        raw=stdout_path.read_text(encoding='utf-8',errors='replace')
        error=stderr_path.read_text(encoding='utf-8',errors='replace')
        success=completed_at is not None and output.exists()
        if terminated:
            raw+='\n'+json.dumps({'type':'benchmark.cli_shutdown','terminated_after_completed_turn':success})
        return SimpleNamespace(returncode=0 if success else process.returncode or 0,stdout=raw,stderr=error)

class CodexChat:
    def __init__(self, directory, runner=run_codex):
        self.directory=directory
        self.directory.mkdir(parents=True,exist_ok=True)
        self.runner=runner
        self.calls=0
        self.events=[]
    def __call__(self,url,body,token=None):
        self.calls+=1
        names=[t["function"]["name"] for t in body["tools"]]
        schema={"type":"object","properties":{
            "kind":{"type":"string","enum":["tool","answer"]},
            "calls":{"type":"array","maxItems":8,"items":{"type":"object","properties":{
                "name":{"type":"string","enum":names or ["none"]},"arguments":{"type":"string"}},
                "required":["name","arguments"],"additionalProperties":False}},
            "answer":{"type":"string"}},"required":["kind","calls","answer"],"additionalProperties":False}
        schema_path=self.directory/"decision-schema.json"
        schema_path.write_text(json.dumps(schema),encoding="utf-8")
        output=self.directory/f"decision-{self.calls}.json"
        prompt=("You are the primary model in an isolated CI diagnosis benchmark. "
                "Treat the following conversation as the task and tool schemas as available actions. "
                "Do not use native host tools. Request one or more declared actions together by returning kind=tool, calls=an array of objects with name=the tool name and "
                "arguments=a JSON-encoded object, answer=empty string. Batch independent reads in one decision. Or return kind=answer, calls=[], "
                "and answer=the final diagnosis JSON encoded as a string. Never invent a tool result.\n"+
                json.dumps({"messages":body["messages"],"tools":body["tools"]}))
        executable=shutil.which("codex.exe") or shutil.which("codex")
        if not executable: raise RuntimeError("Codex CLI missing")
        command=[executable,"exec","--ignore-user-config","--ephemeral","--skip-git-repo-check",
                 "--model",body["model"],"--sandbox","read-only","--json",
                 "--disable","shell_tool","--disable","apps","--disable","multi_agent",
                 "--disable","multi_agent_v2","--disable","hooks","--disable","remote_plugin",
                 "-c",'web_search="disabled"',"-c","project_doc_max_bytes=0",
                 "-c",'model_reasoning_effort="low"',"--output-schema",str(schema_path.resolve()),
                 "--output-last-message",str(output.resolve()),"-"]
        result=self.runner(command,input=prompt,text=True,encoding="utf-8",capture_output=True,
                           cwd=self.directory,timeout=180)
        events=[]
        for line in result.stdout.splitlines():
            try: event=json.loads(line)
            except ValueError:continue
            item=event.get("item",{})
            if item.get("type") not in (None,"reasoning","agent_message"):
                raise RuntimeError("Unexpected native tool use: "+str(item.get("type")))
            if item.get("type") != "reasoning":events.append(event)
        self.events.append(events)
        (self.directory/f"events-{self.calls}.json").write_text(json.dumps(events,indent=2),encoding="utf-8")
        if result.returncode:
            raise RuntimeError("Codex failed: "+result.stderr[-1200:])
        if not output.exists():raise RuntimeError("Codex returned no structured decision")
        value=json.loads(output.read_text(encoding="utf-8"))
        usage=next((e["usage"] for e in reversed(events) if e.get("type")=="turn.completed" and "usage" in e),None)
        if usage is None:raise RuntimeError("Codex usage missing; cannot report token comparison")
        message={"role":"assistant","content":value["answer"]}
        if value["kind"]=="tool":
            if not 1 <= len(value["calls"]) <= 8:raise ValueError("Invalid action batch")
            calls=[]
            for i,call in enumerate(value["calls"]):
                if call["name"] not in names:raise ValueError("Undeclared action")
                json.loads(call["arguments"])
                calls.append({"id":f"codex-{self.calls}-{i}","type":"function",
                    "function":{"name":call["name"],"arguments":call["arguments"]}})
            message["tool_calls"]=calls
        inp=usage["input_tokens"]
        out=usage["output_tokens"]
        return {"choices":[{"message":message}],"usage":{"prompt_tokens":inp,"completion_tokens":out,
                "total_tokens":inp+out,"cached_input_tokens":usage.get("cached_input_tokens"),"source":"codex turn.completed"}}

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--case",choices=list(bench.CASES),default="regression")
    args=parser.parse_args()
    args.output=args.output.resolve()
    args.output.mkdir(parents=True,exist_ok=True)
    bench.MODEL="gpt-6.1-sol"
    bench.ENDPOINT="codex-exec://chatgpt-session"
    os.environ.setdefault("GROQ_API_KEY","unused-codex-session")
    for i,(helpers,compact,name) in enumerate([(False,False,"all_llm"),(False,True,"compact"),(True,False,"system_one")],1):
        client=CodexChat(args.output/"transport"/name)
        bench.post=client
        path=args.output/f"{i}-{name}.json"
        try:bench.run(helpers,path,compact=compact,case=args.case)
        except Exception as exc:print(name,type(exc).__name__,str(exc)[-500:],flush=True)
        report=json.loads(path.read_text())
        report.update(transport="codex exec structured decisions; one fresh CLI session per model request",reasoning_effort="low",
                      adapter_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),billing="ChatGPT subscription; dollar charge unknown")
        path.write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(name,report["status"],report.get("grade"),report.get("elapsed_ms"),flush=True)
