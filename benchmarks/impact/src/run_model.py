"""Randomized, within-question, single-client evaluation of answer quality, cost and completion time."""
from time import perf_counter
from collections import defaultdict
import argparse, sys, json, os, random, hashlib, statistics, re
from pathlib import Path
from bench import BASE,SRC,save,dump,workers,fixed
from infer import Model
from taskset import grade,norm
ELIGIBLE={
'main':('base',[('none','local'),('memory','local'),('history','local'),('both45','old'),('both46','local'),('wide','wide'),('brief','wide')]),
'plan':('base',[('plan45','old'),('planwide','wide'),('planbrief','wide')]),
'sort':('cross',[('literal','cross'),('ranked','cross')]),
'stress':('stress',[('literal','stress'),('ranked','stress')])}
def fingerprint():
    return {k.name:hashlib.sha256(k.read_bytes()).hexdigest() for k in sorted(SRC.glob('*.py')) if k.name in ('bench.py','engine.py','taskset.py','run_model.py','infer.py')}
def run_trial(model,task,w,lane,planner):
    if planner is not None:plan=planner['plan'] or {}
    elif lane=='none':plan={}
    else:plan=fixed(task,lane)
    start=perf_counter()
    if plan:
        result=w.request(plan)
    else:result=dict(evidence='',brief='未找到相关材料。',raw='未找到相关材料。',calls=[],est=0,roundtrip_ms=0,tool_ms=0,num=0)
    style='brief' if lane.endswith('brief') else 'raw'
    materials=result[style]
    pred=model.answer(task["ask"],materials)
    wall=(perf_counter()-start)*1000
    if planner is not None:
        wall+=planner["wall_ms"]
    if any(s in result['raw'] for s in task['forbidden']):raise RuntimeError('future leaked into materials '+task['id'])
    aux=planner or {}
    # Evidence is checked against the actual short values, never title, question or grader labels.
    verification={**task,'need':task['gold']}
    marks=grade(verification,pred['text'],result['evidence'] if style=='raw' else materials)
    return dict(id=task['id'],topic=task['topic'],kind=task['kind'],split=task['split'],panel=task['panel'],method=lane,
        version=w.version if lane!='none' else '',answerable=bool(task['gold']),n_slots=len(task['gold']),**marks,
        answer=pred['text'],stop=pred['stop'],input=pred['input']+aux.get('input',0),output=pred['output']+aux.get('output',0),
        tokens=pred['input']+pred['output']+aux.get('input',0)+aux.get('output',0),
        planning_ms=aux.get('wall_ms',0),generation_ms=pred['ms'],ttft=pred['ttft'],wall_ms=round(wall,3),
        mcp_est=result['est'],mcp_ms=result['tool_ms'],transport_ms=result['roundtrip_ms'],tools=result['calls'],hits=result['num'],
        material_tokens=len(model.tok.encode(materials,add_special_tokens=False)),prompt_hash=pred['hash'],
        route=aux.get('text',''),plan_ok=aux.get('plan') is not None if planner else True,
        planning_tokens=aux.get('input',0)+aux.get('output',0),peek=result['brief'][:1700] if lane!='none' else '')
def run(model,exper,phase,rep,limit):
    panel,lanes=ELIGIBLE[phase];dest=exper/(phase+str(rep)+'.jsonl')
    planned=exper/('plans'+str(rep)+'.jsonl')
    planners={r['id']:r for r in map(json.loads,planned.read_text().splitlines())} if phase=='plan' and planned.exists() else {}
    finished=[json.loads(line) for line in dest.read_text().splitlines()] if dest.exists() else []
    seen={(r['id'],r['method']) for r in finished}
    assert len(seen)==len(finished)
    assert not seen or all(l in dict(lanes) for i,l in seen)
    targets=[q for q in json.loads((BASE/'data/tasks.json').read_text()) if q['panel']==panel]
    rnd=random.Random(20261215+rep*27)
    rnd.shuffle(targets)
    if limit: targets=targets[:limit]
    if len(seen)==len(targets)*len(lanes):return
    print('start',phase,rep,len(targets),len(lanes),flush=True)
    start=perf_counter()
    with workers(sorted({m for l,m in lanes})) as pool, dest.open('a',buffering=1) as log:
        for j,task in enumerate(targets):
            qid=task['id']
            assert all(w.tasks[qid]==task for w in pool.values())
            order=lanes[:];rnd.shuffle(order)
            planner=None
            if phase=='plan':
                if qid not in planners:
                    planners[qid]=dict(id=qid,**model.plan(task['ask']))
                    with planned.open('a') as f:f.write(dump(planners[qid])+'\n')
                planner=planners[qid]
            for lane,mode in order:
                if (qid,lane) in seen: continue
                r=run_trial(model,task,pool[mode],lane,planner)
                log.write(dump(r)+'\n')
                finished.append(r)
                seen.add((qid,lane))
            if (j+1)%6==0 or j==0 or j==len(targets)-1:
                print(phase,rep,j+1,'/',len(targets),'observations',len(finished),'seconds',round(perf_counter()-start,1),flush=True)
    assert len(seen)==len(targets)*len(lanes)
    for lane,_ in lanes:
        items=[r for r in finished if r['method']==lane]
        print(lane,len(items),'ok',sum(r['verified'] for r in items),'tokens',round(statistics.mean(r['tokens'] for r in items),1),'ms',round(statistics.median(r['wall_ms'] for r in items),1),'maxlen',sum(r['stop']!='stop' for r in items),flush=True)
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--phases',nargs='+',choices=list(ELIGIBLE),default=['sort','main','plan','stress'])
    p.add_argument('--rep',type=int,default=1)
    p.add_argument('--limit',type=int)
    p.add_argument('--output',type=Path,default=BASE/'experiments/model')
    args=p.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    start=perf_counter()
    model=Model()
    meta=args.output/'setup.json'
    if meta.exists():
        info=json.loads(meta.read_text())
        assert info['code']==fingerprint() and info['model']['sha']==model.meta['sha']
    else:save(meta,dict(model=model.meta,code=fingerprint()))
    print("ready",model.meta,'startup_s',round(perf_counter()-start,2),flush=True)
    for phase in args.phases:run(model,args.output,phase,args.rep,args.limit)
if __name__=="__main__":main()
