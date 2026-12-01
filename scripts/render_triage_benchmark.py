"""Render measured benchmark JSON into a standalone HTML timeline; no invented costs."""
import argparse
import html
import json
from pathlib import Path

def render(folder):
    reports=[(p,json.loads(p.read_text())) for p in sorted(folder.glob("[0-9]*-*.json"))]
    scale=max((r.get("elapsed_ms",0) for _,r in reports),default=1) or 1
    blocks=[]
    for path,r in reports:
        primary=[t for t in r["trace"] if "usage" in t]
        active_ms=sum(t.get("ms",0) for t in r["trace"] if t.get("status") != "retry")
        wait_ms=sum(t.get("ms",0) for t in r["trace"] if t.get("status") == "retry")
        inputs=sum(t["usage"].get("prompt_tokens",0) for t in primary)
        cached=sum(t["usage"].get("cached_input_tokens") or 0 for t in primary)
        outputs=sum(t["usage"].get("completion_tokens",0) for t in primary)
        helpers=r.get("helper_trace",[])
        local_in=sum(t.get("input") or 0 for t in helpers)
        local_out=sum(t.get("output") or 0 for t in helpers)
        estimated_cost=(inputs*0.8+outputs*4)/1_000_000
        cost_label=f"Primary list-price estimate: ${estimated_cost:.5f} (not billed cost)" if r.get("model")=="qwen/qwen3.8-27b" else "Codex subscription usage; dollar charge unavailable" if str(r.get("endpoint", "")).startswith("codex-exec:") else "Local inference: no hosted API charge; electricity and hardware cost unmeasured"
        rows=[]
        events=sorted(r["trace"]+[t for t in helpers if "start_ms" in t],key=lambda t:t.get("start_ms",0))
        for i,t in enumerate(events):
            local="step" in t
            label=t.get("step") or t.get("tool") or t.get("target","model")
            if t.get("tool") in ("run_check","read_source"):
                try:
                    arguments=json.loads(t.get("arguments", "{}"))
                    label+=" / "+arguments.get("revision", "")+" "+arguments.get("check", arguments.get("path", ""))
                except ValueError:pass
            if local:
                model=t.get("model","")
                label=("Clairic / " if "clairic" in model else "D1 / " if "d1" in model else "GraphSync / ")+label
            color="#4cddb1" if local else "#f6ae77" if "tool" in t else "#ab99ff"
            if t.get("status") in ("failed","retry"):color="#ff6c81"
            start=t.get("start_ms",0)
            duration=t.get("ms",0)
            x=360+start/scale*720
            width=max(2,duration/scale*720)
            y=35+i*27
            rows.append(f'<text x="8" y="{y+12}" fill="{color}">{html.escape(label)}</text><rect x="{x:.1f}" y="{y}" width="{width:.1f}" height="14" fill="{color}"/><text x="1100" y="{y+12}" fill="#cad4df">{duration/1000:.3f}s</text>')
        helper_note = "; ".join(f"{t.get('step')}: {t.get('ms',0)/1000:.3f}s" for t in helpers if "start_ms" not in t)
        height=70+len(events)*27
        ticks=''.join(f'<text x="{360+i*180}" y="18" fill="#a8b8ca">{i*scale/4000:.1f}s</text>' for i in range(5))
        grade=r.get("grade",{})
        blocks.append(f'<section><h2>{html.escape(path.stem)} — {r["status"]}</h2><p>{len(primary)} LLM calls · {inputs:,} input ({cached:,} reported cached subset) + {outputs:,} output tokens · {r.get("elapsed_ms",0)/1000:.2f}s elapsed including retries · {active_ms/1000:.2f}s recorded active work · {wait_ms/1000:.2f}s rate-limit waits</p><p>{cost_label} · Local helper tokens: {local_in:,} input + {local_out:,} output · Strict quality pass: {grade.get("passed",False)} · Diagnosis pass: {grade.get("diagnosis_passed",grade.get("passed",False))}</p><svg viewBox="0 0 1200 {height}" role="img" aria-label="Measured model and tool timeline">{ticks}{"".join(rows)}</svg><p>Helper durations without recorded start offsets: {html.escape(helper_note) or "none"}</p><details><summary>Answer and checks</summary><pre>{html.escape(json.dumps({"answer":r.get("answer"),"grade":grade},indent=2))}</pre></details></section>')
    real=any(str(r.get("fixture", "")).startswith("real ") for _,r in reports)
    fixture_label="Real pinned GitHub PR; live local Git and test execution." if real else "Synthetic fixtures."
    codex=any(str(r.get("endpoint", "")).startswith("codex-exec:") for _,r in reports)
    note=("Codex CLI startup and repeated session context are included. Subscription dollar charge is unavailable. " if codex else "Provider and local token counts are separate; local electricity and hardware cost is unmeasured. ")
    page='<!doctype html><meta charset="utf-8"><title>GraphSync benchmark</title><style>body{background:#101923;color:#eaf0f7;font:17px system-ui;margin:40px}h1{font-size:32px}section{border-top:1px solid #415065;padding:18px 0}p{color:#bac9d8}svg{width:100%;font:14px monospace}pre{white-space:pre-wrap}summary{cursor:pointer}</style><h1>GraphSync · Measured model and tool timeline</h1><p>'+fixture_label+' Same primary model across arms. Shared time scale; helper events overlap their parent investigate call. Red bars show failures or rate-limit waits. '+note+'This development comparison does not establish general accuracy or speed. Only Qwen hosted estimates use $0.80/M input and $4.00/M output from <a href="https://console.groq.com/docs/model/qwen/qwen3.8-27b">Groq pricing</a>; those rates do not apply to Codex or local models.</p>'+''.join(blocks)

    output=folder/'timeline.html'
    output.write_text(page,encoding="utf-8")
    return output

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path)
    print(render(parser.parse_args().folder))
