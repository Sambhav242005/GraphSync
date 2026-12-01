"""Review unchanged provider reports with current deterministic source-format normalization."""
import argparse
import json
from pathlib import Path
from benchmark_ci_triage import grade, HARNESS_SHA256
from render_triage_benchmark import render

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("sources",type=Path,nargs="+")
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    rows=[]
    for source in args.sources:
        for p in sorted(source.glob("[0-9]*-*.json")):
            report=json.loads(p.read_text())
            case=report["fixture"].removeprefix("synthetic ")
            report["recorded_grade"]=report.get("grade")
            report["grade"]=grade(report.get("answer"),case)
            report["review"]={"raw_source":str(p.resolve()),"scorer_sha256":HARNESS_SHA256,
                              "note":"Offline regrade accepts source locations, exact subspans, and correction comments. Raw response unchanged."}
            index=len(rows)+1
            target=args.output/f"{index}-{case}-{report['arm']}.json"
            target.write_text(json.dumps(report,indent=2),encoding="utf-8")
            primary=[t for t in report["trace"] if "usage" in t]
            rows.append({"case":case,"arm":report["arm"],"status":report["status"],"grade":report["grade"],
                         "primary_tokens":sum(t["usage"].get("total_tokens",0) for t in primary),
                         "primary_calls":len(primary),"elapsed_ms":report["elapsed_ms"],
                         "active_ms":sum(t.get("ms",0) for t in report["trace"] if t.get("status")!="retry"),
                         "local_tokens":sum((t.get("input") or 0)+(t.get("output") or 0) for t in report.get("helper_trace",[]))})
    (args.output/"summary.json").write_text(json.dumps({"fixture_mode":True,"rows":rows},indent=2),encoding="utf-8")
    print(json.dumps(rows,indent=2))
    print(render(args.output))
