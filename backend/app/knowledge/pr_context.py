"""Revision-bound structural KG retrieval for changed-line evidence packets."""
from hashlib import sha256
import re
from uuid import NAMESPACE_URL, uuid5
from time import perf_counter
from app.contracts.domain import Project, Snapshot
from app.ingestion.indexer import StructuralIndexer
from app.knowledge.graph_projection import project_index
from app.integrations.ollama import ModelUnavailable


def changed_lines(diff):
    result={"base":{},"head":{}}
    path=None;old=new=0;inside=False
    for line in diff.splitlines():
        if line.startswith('diff --git '):inside=False
        elif line.startswith('+++ b/'):path=line[6:];inside=False
        elif line.startswith('@@ '):
            match=re.match(r'@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@',line)
            if match:old,new=map(int,match.groups());inside=True
        elif inside and path:
            if line.startswith('-'):
                result['base'].setdefault(path,set()).add(old);old+=1
            elif line.startswith('+'):
                result['head'].setdefault(path,set()).add(new);new+=1
            elif line.startswith(' '):old+=1;new+=1
    return result


def candidates(graph, changed):
    nodes={str(n.id):n for n in graph.nodes if n.kind!='file' and n.evidence and n.evidence.span}
    seeds=set()
    for path,lines in changed.items():
        for line in lines:
            covering=[n for n in nodes.values() if n.path==path and n.evidence.span.start_line<=line<=n.evidence.span.end_line]
            if covering:
                n=min(covering,key=lambda n:n.evidence.span.end_line-n.evidence.span.start_line)
                seeds.add(str(n.id))
    neighbors=set(seeds)
    for _ in range(2):
        frontier=set(neighbors)
        neighbors.update(str(e.target_id) for e in graph.edges if str(e.source_id) in frontier and e.target_id and e.kind in ('call','test','import','export'))
        neighbors.update(str(e.source_id) for e in graph.edges if e.target_id and str(e.target_id) in seeds and e.kind in ('call','test'))
    selected=[n for key,n in nodes.items() if key in neighbors]
    selected.sort(key=lambda n:(str(n.id) not in seeds,n.evidence.span.end_line-n.evidence.span.start_line,n.path,n.name))
    return selected[:24],seeds


def retrieve_pr_context(evidence,diff,output,*,max_choices=4):
    """Use existing AST/Tree-sitter KG; only D1-selected metadata enters model selection."""
    output.mkdir(parents=True,exist_ok=True)
    changed=changed_lines(diff);packets=[];audit=[]
    allowed={'index.js','test.js','index.d.ts'}
    project_id=uuid5(NAMESPACE_URL,str(evidence.root))
    for revision in ('base','head'):
        sha=evidence.meta[revision+'_sha'];ref='refs/heads/benchmark-'+revision
        project=Project(id=project_id,repo_root=str(evidence.root/revision),integration_ref=ref,goal='Pinned PR knowledge retrieval',policy_version=1)
        snapshot=Snapshot(id=uuid5(project_id,sha),project_id=project_id,ref=ref,commit_sha=sha,graph_revision=1,state='ready')
        start=perf_counter()
        index=StructuralIndexer(project).index(snapshot,paths=tuple(sorted(allowed)))
        graph=project_index(index)
        (output/(revision+'-graph.json')).write_text(graph.model_dump_json(indent=2),encoding='utf-8')
        pool,seeds=candidates(graph,changed[revision]);options={f'n{i}':n for i,n in enumerate(pool)}
        chosen=[]
        for _ in range(min(max_choices,len(options))):
            started=perf_counter()
            criteria={key:f'{node.kind} {node.path}:{node.evidence.span.start_line}-{node.evidence.span.end_line} {node.name} '+('changed' if str(node.id) in seeds else 'related') for key,node in options.items()}
            criteria['finish']='No more useful code context; changed lines are retained automatically'
            try:
                reply=evidence.provider.choice('Choose context needed to review a detached map fix and its concurrency impact.',criteria)
                key=reply.value.get('choice')
                evidence.helpers.append({'step':'select KG node','model':reply.model,'input':reply.input_tokens,'output':reply.output_tokens,'ms':round((perf_counter()-started)*1000),'start_ms':round((started-evidence.origin)*1000)})
                if key=='finish':break
                if key not in options:key=next(iter(options))
            except ModelUnavailable:key=next(iter(options))
            chosen.append(options.pop(key))
        files={f.path:f for f in index.files}
        paths=set(changed[revision])|{n.path for n in chosen}
        gaps=[]
        for path in sorted(paths):
            if path not in allowed:raise ValueError('KG path outside allowlist')
            file=files.get(path)
            if file is None or file.content_hash is None or file.state!='indexed':
                packets.append(evidence.dispatch('read_source',{'revision':revision,'path':path}));gaps.append(path);continue
            record=evidence.command([evidence.git,'show',sha+':'+path],evidence.root/revision)
            if record['exit_code']!=0 or sha256(record['stdout'].encode()).hexdigest()!=file.content_hash:
                raise ValueError('KG source does not match its pinned evidence hash')
            lines=record['stdout'].splitlines();numbers=set()
            for line in changed[revision].get(path,()):numbers.update(range(max(1,line-2),min(len(lines),line+2)+1))
            selected_nodes=[n for n in chosen if n.path==path]
            truncated=[]
            for node in selected_nodes:
                span=node.evidence.span;end=min(span.end_line,span.start_line+39)
                numbers.update(range(span.start_line,end+1))
                if end<span.end_line:truncated.append(str(node.id))
            artifact=revision+'_source_'+path
            raw=record['stdout']
            evidence.records[artifact]={'text':raw,'sha256':file.content_hash,'command_index':len(evidence.commands)-1,'snapshot_id':str(snapshot.id),'commit_sha':sha,'retrieval':'structural KG'}
            ids={str(n.id) for n in selected_nodes}
            edges=[e.model_dump(mode='json') for e in graph.edges if str(e.source_id) in ids and e.kind!='contains'][:20]
            packets.append({'artifact':artifact,'commit_sha':sha,'snapshot_id':str(snapshot.id),'sha256':file.content_hash,
                            'retrieval':'GraphSync structural KG','selected_nodes':[{'id':str(n.id),'name':n.name,'kind':n.kind,'span':n.evidence.span.model_dump(mode='json')} for n in selected_nodes],
                            'relationships':edges,'truncated_nodes':truncated,'lines':[{'line':i,'text':lines[i-1]} for i in sorted(numbers)]})
        audit.append({'revision':revision,'commit_sha':sha,'snapshot_id':str(snapshot.id),'nodes':len(graph.nodes),'edges':len(graph.edges),'partial':graph.truncated,
                      'seed_ids':sorted(seeds),'selected_node_ids':[str(n.id) for n in chosen],'candidates':len(pool),'fallback_paths':gaps})
        evidence.helpers.append({'step':'build and retrieve KG','ms':round((perf_counter()-start)*1000),'start_ms':round((start-evidence.origin)*1000),'status':'ok'})
    import json
    (output/'retrieval.json').write_text(json.dumps(audit,indent=2),encoding='utf-8')
    return packets,audit
