"""Fixed scoring summaries. Report paired differences, not pooled counts across tasks."""
from collections import Counter
from statistics import median,mean
from pathlib import Path
import itertools, json,random,math,unicodedata,hashlib
from bench import BASE,SRC,percentile,save,dump
from taskset import grade,norm,unknown
from run_model import ELIGIBLE,fingerprint
P=BASE/'experiments/model'
Q=json.loads((BASE/'data/tasks.json').read_text())
TASKS={q['id']:q for q in Q}
assert len(TASKS)==len(Q)
def lines(p):
    return [json.loads(s) for s in p.read_text().splitlines() if s.strip()]
def rd(x,n=2):
    return round(x,n) if x is not None else None
def fract(v,n,k=100):
    return rd(k*v/n) if n else None
def frac_mean(items,key):
    return rd(mean(x[key] for x in items)) if items else None
def keymed(items,key):
    return rd(median(x[key] for x in items)) if items else None
def groups(rows):
    t={}
    for r in rows:t.setdefault(r['method'],[]).append(r)
    return t
def trim(s):
    return unicodedata.normalize('NFKC',s).strip().strip('|,;。 \n\t').strip()
def supplement(r):
    t=TASKS[r['id']]
    r['canonical']=bool(r['verified'] and norm(r['answer'])==norm('|'.join(t['gold']) or '资料不足'))
    y=grade(t,trim(r['answer']),'')
    r['relaxed']=bool(y['correct'] and (not t['gold'] or r['complete']))
    # Secondary sensitivity check. Exclude blank or non-answer padding only
    # for one-part answers. Never drop competing values or repair missing slots.
    content=trim(r['answer'])
    if len(t['gold'])==1:
        values=[p.strip() for p in content.split('|') if p.strip() and not unknown(p)]
        if len(values)==1: content=values[0]
    r['substance']=bool(grade(t,content,'')['correct'] and (not t['gold'] or r['complete']))
    assert not r['verified'] or r['substance'], (r['id'],r['answer'])
    return r
def calc(rows):
    n=len(rows)
    pos=[r for r in rows if r['answerable']]
    neg=[r for r in rows if not r['answerable']]
    yes=sum(r['verified'] for r in pos)
    abstain=sum(r['decline'] for r in neg)
    abst_yes=sum(r['decline'] for r in pos)
    ok=sum(r['verified'] for r in rows)
    facts=sum(r['substance'] for r in rows)
    complete=sum(bool(r.get('complete')) for r in pos)
    assert ok==yes+abstain
    ms=[r['wall_ms'] for r in rows]
    costs=[r['tokens'] for r in rows]
    return dict(n=n,pos=len(pos),neg=len(neg),v=ok,accuracy=fract(ok,n),correct=sum(r["correct"] for r in rows),
        canonical=sum(r['canonical'] for r in rows),
        relaxed=sum(r['relaxed'] for r in rows),substance=sum(r['substance'] for r in rows),content_pos=sum(r['substance'] for r in pos),evidence=complete,yes=yes,answered=fract(yes,len(pos)),
        empty=len(pos)-complete,wrong_pos=len(pos)-yes-abst_yes,miss_pos=abst_yes,
        given=n-abstain-abst_yes,precision=fract(yes,n-abstain-abst_yes),
        abstain=abstain,wronge=len(neg)-abstain,declined=fract(abstain,len(neg)),
        ignored=complete-yes,conversion=fract(yes,complete),stale=sum(r['stale'] for r in rows),
        partial=sum(r['partial'] for r in rows),stop=sum(r["stop"]!='stop' for r in rows),
        items=sum(r["n_slots"] for r in rows),got=sum(r['slots'] for r in rows),
        total=sum(costs),input=sum(r['input'] for r in rows),output=sum(r['output'] for r in rows),
        inavg=frac_mean(rows,'input'),outavg=frac_mean(rows,'output'),avg=rd(mean(costs)),t50=median(costs),t95=percentile(costs,.95),
        plan_tokens=frac_mean(rows,'planning_tokens'),material=frac_mean(rows,'material_tokens'),est=frac_mean(rows,'mcp_est'),
        tokens_per_pass=fract(sum(costs),ok,1),positive_cost=fract(sum(r['tokens'] for r in pos),yes,1),
        tokens_per_content=fract(sum(costs),facts,1),seconds_per_pass=fract(sum(ms),1000*ok,1),
        p50=rd(median(ms),3),p95=rd(percentile(ms,.95),3),mean=rd(mean(ms),3),
        plan_ms=frac_mean(rows,'planning_ms'),mcp=frac_mean(rows,'mcp_ms'),ipc=frac_mean(rows,'transport_ms'),
        gen=frac_mean(rows,'generation_ms'),ttft=keymed(rows,'ttft'),ttft_total=rd(median(r['planning_ms']+r['transport_ms']+r['ttft'] for r in rows)),
        seconds=rd(sum(ms)/1000),calls=sum(len(r['tools']) for r in rows),per_call=rd(mean(len(r['tools']) for r in rows)),
        invalid_plan=sum(not r['plan_ok'] for r in rows))
def bootstrap(l,r):
    # Cluster bootstrap by the twelve topics, never by twenty copies of a repeated turn.
    topics=sorted(set(t['topic'] for t in l))
    sums=[]
    for topic in topics:
        a=[i for i,x in enumerate(l) if x['topic']==topic]
        sums.append([len(a),sum(int(r[i]['verified'])-int(l[i]['verified']) for i in a),
            *[sum(ss[i][k] for i in a) for k in ['tokens','wall_ms'] for ss in [l,r]]])
    rng=random.Random(157103)
    rep=[[],[],[]]
    for _ in range(5000):
        s=[sum(val) for val in zip(*rng.choices(sums,k=len(topics)))]
        rep[0].append(s[1]*100/s[0])
        rep[1].append(100*(s[3]/s[2]-1))
        rep[2].append(100*(s[5]/s[4]-1))
    def ci(col):return [rd(percentile(col,.025)),rd(percentile(col,.975))]
    return dict(pp=ci(rep[0]),tokens=ci(rep[1]),mean=ci(rep[2]),topics=len(topics),
                wins=sum(row[1]>0 for row in sums),losses=sum(row[1]<0 for row in sums))
def compare(g,k1,k2):
    a,b=sorted(g[k1],key=lambda r:r['id']),sorted(g[k2],key=lambda r:r['id'])
    assert [r['id'] for r in a]==[r['id'] for r in b]
    p,q=calc(a),calc(b)
    delta=lambda k:rd((q[k]/p[k]-1)*100)
    def matched(flag):
        pairs=[(x,y) for x,y in zip(a,b) if x[flag] and y[flag]]
        if not pairs:return {'n':0}
        l,r=zip(*pairs)
        return dict(n=len(l),p50=[keymed(s,'wall_ms') for s in (l,r)],
                    avg_tokens=[frac_mean(s,'tokens') for s in (l,r)],
                    paired_ms=rd(median(y['wall_ms']-x['wall_ms'] for x,y in pairs)))
    return dict(reference=k1,candidate=k2,pp=rd((q['v']-p['v'])*100/p['n']),n=p['n'],content_pp=rd((q['substance']-p['substance'])*100/p['n']),
        fact_wins=sum(r['substance'] and not l['substance'] for l,r in zip(a,b)),
        fact_losses=sum(not r['substance'] and l['substance'] for l,r in zip(a,b)),
        strict_shared=matched('verified'),content_shared=matched('substance'),
        up=sum(r['verified'] and not l['verified'] for l,r in zip(a,b)),
        down=sum(not r['verified'] and l['verified'] for l,r in zip(a,b)),
        shorter=sum(r['wall_ms']<l['wall_ms'] for l,r in zip(a,b)),changed_answer=sum(norm(l['answer'])!=norm(r['answer']) for l,r in zip(a,b)),
        median_diff_ms=rd(median(r['wall_ms']-l['wall_ms'] for l,r in zip(a,b))),
        p50=delta('p50'),p95=delta('p95'),mean=delta('mean'),tokens=delta('total'),
        same_coverage=sum(l['complete']==r['complete'] for l,r in zip(a,b)),ci=bootstrap(a,b))
PAIRS={'main':[('both45','both46'),('both45','wide'),('both46','wide'),('memory','wide'),('history','wide'),
               ('wide','brief'),('memory','both46'),('none','memory')],
       'plan':[('plan45','planwide'),('planwide','planbrief')],
       'sort':[('literal','ranked')],'stress':[('literal','ranked')]}
def phase_stats(phase,rows):
    panel,design=ELIGIBLE[phase]
    g=groups([supplement(r) for r in rows])
    assert set(g)==set(k for k,m in design)
    for k,rr in g.items():
        assert {r['id'] for r in rr}=={t['id'] for t in Q if t['panel']==panel}
        assert len(rr)==len(set(r['id'] for r in rr))
        assert all(r['tokens']==r['input']+r['output'] and r['wall_ms']>=r['planning_ms']+r['generation_ms']-.1 for r in rr)
        assert all(r['stop'] in ('stop','length') for r in rr)
    return dict(methods={k:calc(g[k]) for k,m in design}, pairs=[compare(g,*p) for p in PAIRS[phase]],
                kinds={x:{k:calc([r for r in g[k] if r['kind']==x]) for k,m in design}
                       for x in dict.fromkeys(t['kind'] for t in Q if t['panel']==panel)},
                split={x:{k:calc([r for r in g[k] if r['split']==x]) for k,m in design}
                       for x in dict.fromkeys(t['split'] for t in Q if t['panel']==panel)})
def forms_stats(samples):
    out={}
    for k,rows in groups(samples).items():
        assert len(rows)==len({r['id'] for r in rows})==12
        out[k]=dict(n=len(rows),shape=sum(r['shape'] for r in rows),verified=sum(r['verified'] for r in rows),
             slots=sum(r['slots'] for r in rows),fields={field:sum(r['scores'][field] for r in rows) for field in rows[0]['scores']},
             avg=frac_mean(rows,'tokens'),p50=keymed(rows,'wall_ms'),p95=rd(percentile([r['wall_ms'] for r in rows],.95)),
             output=frac_mean(rows,'output'),truncated=sum(r['stop']!='stop' for r in rows))
    return out
def speed_stats(rows):
    out={}
    g=groups(rows)
    for k,s in g.items():
        out[k]=dict(n=len(s),verified=sum(r['verified'] for r in s),tokens=sum(r['tokens'] for r in s),
                     avg=frac_mean(s,'tokens'),search=keymed(s,'search_ms'),total=rd(sum(r['wall_ms'] for r in s)/1000,3),
                     tools=keymed(s,'tools_ms'),p50=keymed(s,'wall_ms'),mean=frac_mean(s,'wall_ms'),
                     p95=rd(percentile([r['wall_ms'] for r in s],.95)),gen=keymed(s,'generation_ms'))
    get=lambda k:sorted(g[k],key=lambda r:(r['id'],r['rep']))
    pairs=list(zip(get('linear'),get('indexed')))
    assert len(g['linear'])==len(g['indexed'])>=16 and all(a['prompt_hash']==b['prompt_hash'] for a,b in pairs)
    out['matched']=dict(count=len(pairs),identical=sum(a['answer']==b['answer'] for a,b in pairs),
               faster=sum(a['wall_ms']>b['wall_ms'] for a,b in pairs),savings=rd(median(a['wall_ms']-b['wall_ms'] for a,b in pairs)),
               same_tokens=sum(a['tokens']==b['tokens'] for a,b in pairs))
    return out

def temporal_stats(rows):
    tasks={t['id']:t for t in json.loads((P/'temporal-Q.json').read_text())}
    keyed={(r['id'],r['method']):r for r in rows}
    assert len(keyed)==len(rows)==120 and len(tasks)==48
    out={}
    for kind in ('source','initial','final','both'):
        qs=[t for t in tasks.values() if t['kind']==kind]
        assert len(qs)==12
        out[kind]={}
        for method in ('always','adapt','clarify'):
            copied=method=='adapt' and kind in ('final','both')
            items=[keyed[t['id'],'always' if copied else method] for t in qs]
            assert all(r['stop']=='stop' for r in items)
            if method=='clarify':
                assert all(r['hash']==keyed[r['id'],'always']['hash'] for r in items)
            out[kind][method]=dict(n=len(items),ok=sum(r['verified'] for r in items),copied=copied,
                                   evidence=sum(r['complete'] for r in items),avg=frac_mean(items,'tokens'),
                                   p50=keymed(items,'wall_ms'))
    return out
