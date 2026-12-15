"""Build an offline dashboard and CSV containing synthetic fixtures only."""
from pathlib import Path
import json,os,sys,re,csv,hashlib,collections,shutil,zipfile,math
from bench import BASE,SRC,save
from stats import *
from taskset import grade
from extended import assess
DEST=BASE/'report'
EXP=BASE/'experiments'
def read(path):return json.loads(path.read_text())
def tool_controls():
    old,cur=(read(EXP/f/'results.json') for f in ('prior','ref'))
    assert len(cur['memory'])+len(cur['sessions'])==299
    paired=read(EXP/'paired.json')
    by={}
    for k in sorted({r['mode']+'-'+r['lane'] for r in paired}):
        items=[r for r in paired if r['mode']+'-'+r['lane']==k]
        runs=sorted(set(r['repeat'] for r in items))
        first=[r for r in items if r['repeat']==0]
        by[k]=dict(n=len(first),rounds=len(runs),p50=rd(median(r['ms'] for r in items),3),
                 p95=rd(percentile([r['ms'] for r in items],.95),3),tokens=sum(r['tokens'] for r in first),
                 calls=sum(r['calls'] for r in first),evidence=sum(r['complete'] for r in first),
                 runs=[rd(median(r['ms'] for r in items if r['repeat']==i),3) for i in runs])
    versions=read(EXP/'revisions.json') if (EXP/'revisions.json').exists() else [
        '709a5fa7f3c996895e4e78a0f9fb00ebf8144507','b8c39dad4d0bedeb65010a3b7d8a189ba14a4909']
    cal=read(EXP/'calibration.json')
    detail=read(EXP/'details.json')
    cross=read(EXP/'cross/results.json')
    snap=[read(EXP/d/'candidate.json')['cases'] for d in ['prior','ref']]
    assert all(cur['isolation'].values()) and not cur['regressions'] and cross['passed']
    return dict(revisions=versions,versions=[old['version'],cur['version']],same=snap[0]==snap[1],
                guards=len(cur['isolation']),n_memory=len(cur['memory']),memory=cur['summary']['memory'],
                n_sessions=len(cur['sessions']),session=cur['summary']['sessions']['all'],
                prior=old['summary']['sessions']['all'],paired=by,measurements=len(paired),cross=cross['quality']['summary'],
                stress=cross['adversarial']['summary'],speed=cross['speed'],matched=detail['totals'],
                cal=cal['totals'],fields=detail['tokens'])
def csv_rows(path,rs):
    header=list(dict.fromkeys(k for r in rs for k in r))
    def norm_cell(s):
        if type(s) in (dict,list):s=dump(s)
        if type(s)==str and s.lstrip().startswith(('=','+','-','@','\t','\r')):s="'"+s
        return s
    with path.open('w',newline='',encoding='utf-8-sig') as output:
        w=csv.DictWriter(output,fieldnames=header)
        w.writeheader()
        for row in rs:w.writerow({k:norm_cell(v) for k,v in row.items()})
def compact(r):
    keys='id method verified correct relaxed substance complete decline stale slots answer tokens wall_ms input output planning_tokens planning_ms route mcp_est mcp_ms hits stop peek'.split()
    return {k:r[k] for k in keys if k in r}|dict(calls=len(r['tools']))
def phase_results(phase):
    rows=lines(P/(phase+'1.jsonl'))
    metrics=phase_stats(phase,rows)
    for r in rows:
        assert r['correct']==grade(TASKS[r['id']],r['answer'],'')['correct']
        assert r['verified']==bool(r['correct'] and (not r['answerable'] or r['complete']))
        assert r['tokens']==r['output']+r['input']
    return rows,metrics
def build_data():
    exp=dict(meta=read(P/'setup.json'),control=tool_controls(),phases={},questions={},records={})
    assert exp['meta']['code']==fingerprint()
    collision=read(EXP/'collisions.json')
    exp['collisions']=dict(cold=collision['cold'],summary=collision['summary'])
    csv_rows(DEST/'query-terms.csv',collision['rows'])
    project=read(EXP/'project-comparison.json')
    exp['projects']=project['summary']
    matched=read(EXP/'project-calibration.json')
    for lane,cost in matched['totals'].items():exp['projects'][lane].update(cost)
    assert len(project['rows'])==len(matched['rows'])
    for a,b in zip(project['rows'],matched['rows']):
        assert all(a[k]==b[k] for k in ['id','rep','lane','body_hash','searches','reads','complete'])
        a.update({k:b[k] for k in matched['totals'][a['lane']]})
    csv_rows(DEST/'project-lookup.csv',project['rows'])
    rows=[]
    for phase in ELIGIBLE:
        items,stats=phase_results(phase)
        exp['phases'][phase]=stats
        exp['records'][phase]=[compact(r) for r in items]
        for item in items:
            q=TASKS[item['id']]
            rows.append(dict(phase=phase,id=q['id'],question=q['ask'],reference=q['gold'],**{k:v for k,v in item.items() if k not in ('peek','id')},
                              evidence_preview=item['peek']))
    for task in Q:
        exp['questions'][task['id']]={k:task[k] for k in ['kind','topic','split','ask','gold']}
    assert len(rows)==1200
    from attribution import analyze
    exp['diagnosis']=analyze(rows)
    planners=lines(P/'plans1.jsonl')
    assert len(planners)==96 and len({r['id'] for r in planners})==96
    def route(r):
        if not r['plan']:return 'invalid'
        return 'both' if len(r['plan'])==2 else 'memory' if 'memory' in r['plan'] else 'history'
    matrix={}
    for r in planners:
        matrix.setdefault(TASKS[r['id']]['kind'],Counter())[route(r)]+=1
    exp['routing']=dict(n=len(planners),modes=Counter(map(route,planners)),matrix=matrix,
        avg_tokens=rd(mean(r['input']+r['output'] for r in planners)),p50=keymed(planners,'wall_ms'))
    forms=[*lines(P/'forms1.jsonl')]
    fqs={q['id']:q for q in read(P/'forms.json')}
    assert len(forms)==48
    for r in forms:
        check=assess(fqs[r['id']],r['answer'],r['peek'])
        for k,v in check.items():assert v==r[k]
    speed=lines(P/'constant1.jsonl')
    exp.update(forms=forms_stats(forms),speed=speed_stats(speed),form_questions=fqs,
               form_cases=[{k:v for k,v in r.items() if k!='peek'} for r in forms],speed_questions=read(P/'constant-Q.json'),
               invocations=len(rows)+len(planners)+len(forms)+len(speed))
    extra=lines(P/'temporal1.jsonl')
    exp['temporal']=temporal_stats(extra)
    exp['invocations']+=len(extra)
    csv_rows(DEST/'temporal.csv',extra)
    save(DEST/'temporal-questions.json',read(P/'temporal-Q.json'))
    both=groups([supplement(r) for r in lines(P/'plan1.jsonl')+lines(P/'main1.jsonl')])
    exp['crossphase']=[compare(both,*pair) for pair in [('wide','planwide'),('both45','plan45'),('brief','planbrief')]]
    csv_rows(DEST/'trials.csv',rows)
    csv_rows(DEST/'plans.csv',planners)
    csv_rows(DEST/'handoffs.csv',[dict(question=fqs[r['id']]['ask'],**r) for r in forms])
    csv_rows(DEST/'speed.csv',speed)
    csv_rows(DEST/'tool-pairs.csv',read(EXP/'paired.json'))
    csv_rows(DEST/'token-check.csv',read(EXP/'calibration.json')['rows'])
    return exp
def html(data,folder=DEST):
    def text(f):return (SRC/f).read_text()
    template=text('view.html')
    s=template.replace('<!--style-->',text('view.css')).replace('<!--script-->',text('view.js'))
    encoded=json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('&','\\u0026').replace('>','\\u003e').replace('<','\\u003c')
    page=s.replace('<!--data-->',encoded)
    (folder/'index.html').write_text(page)
def make_zip():
    from replay import SNAPSHOT
    from io import BytesIO
    readme=SRC/'README.md'
    if not readme.exists():readme=BASE/'README.md'
    assets=[*SRC.glob('*.py'),*SRC.glob('view.*'),SRC/'requirements.lock',readme,
            BASE/'run/model.json',BASE/'data/locked.sha256',BASE/'data/extended.sha256',BASE/'data/temporal.sha256',
            BASE/'data/projects.sha256',BASE/'data/collisions.sha256']
    with zipfile.ZipFile(DEST/'benchmark-kit.zip','w',zipfile.ZIP_DEFLATED,compresslevel=8) as z:
        for path in sorted(assets):
            name=str(path.relative_to(BASE)) if path.name!='README.md' else 'README.md'
            z.write(path,'benchmark-kit/'+name)
        if all((BASE/name).is_file() for name in SNAPSHOT):
            blob=BytesIO()
            with zipfile.ZipFile(blob,'w',zipfile.ZIP_DEFLATED,compresslevel=7) as snap:
                for name in SNAPSHOT:
                    raw=(BASE/name).read_text()
                    assert not re.search(r'/Users/[^/]+/|/private/var/folders/|OutOfScopeCanary812|s[12]_[A-Za-z0-9_-]{60,92}',raw),name
                    snap.writestr(name,raw)
            z.writestr('benchmark-kit/snapshot.zip',blob.getvalue(),compress_type=zipfile.ZIP_STORED)
    with zipfile.ZipFile(DEST/'benchmark-kit.zip') as z: assert not z.testzip()
def main():
    DEST.mkdir(parents=True,exist_ok=True)
    d=build_data()
    save(DEST/'results.json',d)
    html(d)
    make_zip()
    for phase,stats in d['phases'].items():
        for k,v in stats['methods'].items():
            print(phase,k,v['v'],v['n'],v['yes'],v['abstain'],v['p50'],v['avg'])
    print('record count',d['invocations'])
if __name__=='__main__':main()
