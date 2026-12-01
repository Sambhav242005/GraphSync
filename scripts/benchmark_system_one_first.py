"""One real-PR run: System One gathers evidence before a single Codex review."""
import argparse
import json
from pathlib import Path
from time import perf_counter
from benchmark_real_pr import EvidenceTools, QUESTION, score
from benchmark_codex import CodexChat
from app.integrations.ollama import ModelUnavailable

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path);parser.add_argument('output',type=Path);parser.add_argument('--kg',action='store_true')
    args=parser.parse_args();root=args.root.resolve();out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    evidence=EvidenceTools(root,out/'execution','system_one')
    trace=[];packet=[]
    report={'fixture':'real PR 108; System One first; single Codex final review','model':'gpt-6.1-sol',
            'endpoint':'codex-exec://chatgpt-session','arm':'system_one_first','status':'running','trace':trace,
            'reasoning_effort':'low','prior_baseline':str(root/'final-v3/1-all_llm.json'),'kg_enabled':args.kg}
    def save():
        report.update(elapsed_ms=round((perf_counter()-evidence.origin)*1000),helper_trace=evidence.helpers,stored_evidence=evidence.records)
        (out/'1-system-one-first.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    actions={'diff':('git_diff',{}),'history':('git_history',{})}
    for revision in ['base','head']:
        actions[revision+'_source']=('read_source',{'revision':revision,'path':'index.js'})
        actions[revision+'_regression']=('run_check',{'revision':revision,'check':'regression'})
        actions[revision+'_full']=('run_check',{'revision':revision,'check':'full'})
    actions['head_suite']=('run_check',{'revision':'head','check':'suite'})
    actions['head_types']=('run_check',{'revision':'head','check':'types'})
    save()
    try:
        if args.kg:
            from app.knowledge.pr_context import retrieve_pr_context
            start=perf_counter();packet.append(evidence.dispatch('git_diff',{}));actions.pop('diff')
            trace.append({'caller':'System One workflow','executor':'GraphSync','tool':'git_diff','arguments':'{}','start_ms':round((start-evidence.origin)*1000),'ms':round((perf_counter()-start)*1000),'status':'ok'})
            start=perf_counter()
            context,audit=retrieve_pr_context(evidence,evidence.records['git_diff']['text'],out/'kg')
            packet.extend(context);report['kg_retrieval']=audit
            actions.pop('base_source');actions.pop('head_source')
            trace.append({'caller':'System One workflow','executor':'GraphSync structural KG','tool':'kg_context','arguments':'{}','start_ms':round((start-evidence.origin)*1000),'ms':round((perf_counter()-start)*1000),'status':'ok'})
            save();print('KG retrieval completed',flush=True)
        while actions:
            start=perf_counter()
            key=next(iter(actions))
            if len(actions)>1:
                try:
                    reply=evidence.provider.choice('Choose the next evidence action for verifying a PR fix, preserving base/head comparison.',
                           {key:name+' '+json.dumps(arguments) for key,(name,arguments) in actions.items()})
                    suggested=reply.value.get('choice')
                    if suggested in actions:key=suggested
                    evidence.helpers.append({'step':'select CLI action','model':reply.model,'input':reply.input_tokens,'output':reply.output_tokens,
                                             'ms':round((perf_counter()-start)*1000),'start_ms':round((start-evidence.origin)*1000)})
                except ModelUnavailable:
                    evidence.helpers.append({'step':'select CLI action','status':'fallback','ms':round((perf_counter()-start)*1000),'start_ms':round((start-evidence.origin)*1000)})
            name,arguments=actions.pop(key)
            start=perf_counter();value=evidence.dispatch(name,arguments);packet.append(value)
            trace.append({'caller':'System One workflow','executor':'GraphSync allowlisted Git/test dispatcher','tool':name,'arguments':json.dumps(arguments),
                          'start_ms':round((start-evidence.origin)*1000),'ms':round((perf_counter()-start)*1000),'status':'ok'})
            save();print('collected',key,flush=True)
        # Exactly one primary-model invocation; all command execution has already finished.
        client=CodexChat(out/'transport')
        start=perf_counter()
        result=client('codex',{'model':'gpt-6.1-sol','tools':[], 'messages':[
             {'role':'system','content':QUESTION+' All Git and test actions below were already executed by GraphSync. Return only the final diagnosis, with citations for each test result and the code change. No more tools are available.'},
             {'role':'user','content':json.dumps({'pr':evidence.meta,'evidence':packet})}]})
        trace.append({'caller':'GraphSync final review','target':'gpt-6.1-sol','start_ms':round((start-evidence.origin)*1000),'ms':round((perf_counter()-start)*1000),'usage':result['usage']})
        message=result['choices'][0]['message']
        if message.get('tool_calls'):raise RuntimeError('Final-only model requested a tool; no retry allowed')
        report.update(status='answered',answer=message.get('content'))
    except Exception as exc:
        report.update(status='failed',error=type(exc).__name__+': '+str(exc)[:500])
    finally:
        report['grade']=score(report.get('answer'),evidence.records,json.loads((root/'expected.json').read_text()));save()
    print(json.dumps({'status':report['status'],'grade':report['grade'],'elapsed_ms':report['elapsed_ms'],
                      'primary_calls':sum('usage' in t for t in trace),'primary_tokens':sum(t.get('usage',{}).get('total_tokens',0) for t in trace)},indent=2))
