"""Controllers for isolated paired evidence/answer measurements. No user content is loaded."""
import sys, os, subprocess, json, contextlib, time, random, statistics, math, hashlib
from pathlib import Path
from taskset import grade,norm
BASE=Path(__file__).resolve().parent.parent
SRC=BASE/'src'
def dump(d):
    return json.dumps(d,ensure_ascii=False,separators=(',',':'))
def save(path,d):
    tmp=path.with_suffix(path.suffix+'.new')
    tmp.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
    tmp.replace(path)
def percentile(vals,p):
    return sorted(vals)[max(0,math.ceil(p*len(vals))-1)]
def fixed(task,lane):
    if task['panel']!='base':
        return dict(session=task['params'],literal=lane=='literal')
    query={}
    if lane!='history':query["memory"]=task['mq']
    if lane=='history' or (lane!='memory' and task['trace']):
        query['session']=dict(query=task['query'],role=task['role'],until=task['until'],limit=5)
    return query
class Worker:
    def __init__(self,mode):
        self.mode=mode
        self.proc=subprocess.Popen([os.environ.get("BENCH_PY",sys.executable),"-B",str(SRC/'engine.py'),mode],
                         stdin=subprocess.PIPE,stdout=subprocess.PIPE,cwd=BASE,text=True,bufsize=1)
    def load(self):
        ready=json.loads(self.proc.stdout.readline())
        self.tasks={r['id']:r for r in ready["tasks"]}
        assert len(self.tasks)==(24 if self.mode=='stress' else 96)
        self.coverage=ready['coverage']
        self.version=ready['version']
        return self
    def request(self,q):
        start=time.perf_counter()
        self.proc.stdin.write(dump(q)+'\n')
        self.proc.stdin.flush()
        r=json.loads(self.proc.stdout.readline())
        r['roundtrip_ms']=round((time.perf_counter()-start)*1000,4)
        return r
    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=15)
        if self.proc.returncode:raise RuntimeError('tool worker exited unexpectedly')
@contextlib.contextmanager
def workers(modes):
    instances={}
    try:
        for mode in modes:instances[mode]=Worker(mode)
        for w in instances.values():w.load()
        yield instances
    finally:
        for w in instances.values():w.close()
def probe(n):
    samples=[]; golds={}
    prior=json.loads((BASE/'experiments/prior/results.json').read_text())
    refs=json.loads((BASE/'experiments/ref/results.json').read_text())
    cross=json.loads((BASE/'experiments/cross/results.json').read_text())
    with workers(['old','local','wide','cross','stress']) as pool:
        for k in ('local','old','wide'): assert pool[k].tasks==pool['local'].tasks
        for k,w in pool.items():
            print(k,w.coverage,flush=True)
            for key,t in w.tasks.items():golds[t['panel']+'/'+key]=t
        save(BASE/'data/tasks.json',list(golds.values()))
        for key in pool:
            a=next(iter(pool[key].tasks.values()))
            pool[key].request(fixed(a,'both'))
        for rep in range(n):
            rnd=random.Random(16091+rep)
            for mode,lanes in [('local',[('old','both'),('local','both'),('wide','both'),('local','memory'),('local','history')]),
                               ('cross',[('cross','ranked'),('cross','literal')]),('stress',[('stress','ranked'),('stress','literal')])]:
                if rep>=2 and mode=='stress':continue
                ids=list(pool[mode].tasks)
                rnd.shuffle(ids)
                for qid in ids:
                    trials=lanes[:]
                    rnd.shuffle(trials)
                    t=pool[mode].tasks[qid]
                    for client,lane in trials:
                        if rep>=2 and lane in ('memory','history'):continue
                        r=pool[client].request(fixed(t,lane))
                        if any(x in r['raw'] for x in t['forbidden']):raise RuntimeError('future leak '+qid)
                        complete=bool(t['need']) and all(s in r['evidence'] for s in t['need'])
                        if client in ('old','local'):
                            track='combined' if lane=='both' else lane
                            baseline=prior if client=='old' else refs
                            orig=next(row for row in baseline['sessions'] if row['id']==qid)['results'][track]
                            assert complete==orig['complete'] and orig['calls']==r['calls'],(qid,lane,client)
                        if client=='cross':
                            orig=next(row for row in cross['quality']['cases'] if row['id']==qid)[lane]
                            ok=r['top']==t['project'] and all(s in r['first'] for s in t['need'])
                            assert ok==orig['correct'],(client,lane,qid)
                        samples.append(dict(id=qid,panel=t['panel'],version=pool[client].version,mode=client,lane=lane,
                            repeat=rep,complete=complete,top=r['top']==t.get('project') and all(s in r['first'] for s in t['need']),
                            calls=len(r['calls']),tokens=r['est'],ms=r['tool_ms'],wall=r['roundtrip_ms']))
            print('round',rep+1,len(samples),flush=True)
    save(BASE/'experiments/paired.json',samples)
    for tag in sorted({r['mode']+'-'+r['lane'] for r in samples}):
        rows=[r for r in samples if r['mode']+'-'+r['lane']==tag]
        print(tag,len(rows),sum(r['complete'] for r in rows if not r['repeat']),round(statistics.median(r['ms'] for r in rows),3),
              round(percentile([r['ms'] for r in rows],.95),3),round(statistics.mean(r['tokens'] for r in rows),1))
if __name__=='__main__':probe(int(sys.argv[1]) if len(sys.argv)>1 else 6)
