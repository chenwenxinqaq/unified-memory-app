"""Extra retrieval-only control. Same 13 authorized synthetic projects, four sources, both versions.
The previous version accepts just one project per connection. Model ideal serial clients
by calling the actual handler for each separately authorized directory, no process startup.
"""
import sys,os,time,random,tempfile,subprocess,json,hashlib,re,statistics as st
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack
from bench import BASE,save,fixed,percentile,dump
import engine
from taskset import norm

def setup(home,version):
    engine.isolate(home)
    rev=BASE/'run'/('rev'+version)
    sys.path[:0]=[str(rev/'mcp'),str(BASE/'run/rev46/benchmarks')]
    import server,session_access,quality_cases as qc,session_recall
    assert all(Path(m.__file__).resolve().is_relative_to(rev) for m in (server,session_access,session_recall))
    data=json.loads((BASE/'run/rev46/benchmarks/session_cases.json').read_text())
    seed=qc.fixture.seed
    def spread(h,p,client,slug,*args,**kw):
        if slug.startswith('thread-'):
            p=home/('work-'+slug.split('-')[1])
            p.mkdir()
        return seed(h,p,client,slug,*args,**kw)
    with patch.object(qc.fixture,'seed',spread):
        qc.stage(server,home,data)
    dirs=[str(x) for x in sorted(home.glob('work-*'))]+[str(home/'scope')]
    assert len(dirs)==13 and len(data['topics'])==12
    server.AUDIT_HOME=home
    if version=='45':
        for d in dirs:session_access.change(d,list(qc.DOMAINS),allow_mcp=True,home=home)
        assert all(session_access.mcp_enabled(d,home) for d in dirs)
        assert not session_access.mcp_enabled(str(home/'unrelated'),home)
    else:
        import session_index
        session_access.change_all(list(qc.DOMAINS),allow_mcp=True,excluded=[str(home/'scope-2')],home=home)
        state=session_index.refresh(home)
        assert not state['partial'] and state['coverage']['projects']==len(dirs)
    return dirs,server

def worker(version):
    with tempfile.TemporaryDirectory(prefix='synthetic-projects-') as h:
        home=Path(h).resolve()
        dirs,server=setup(home,version)
        import audit_log
        engine.say({'ready':len(dirs)})
        for line in sys.stdin:
            row=json.loads(line)
            output={}
            def call(idx,method,opts):
                server.SESSION_PROJECT=dirs[idx] if version=='45' else str(home/'unrelated')
                t=time.perf_counter()
                payload,result=server._handle_tool_call(None,method,opts)
                ms=(time.perf_counter()-t)*1000
                s=payload['content'][0]['text']
                assert not result['partial'] and result['trust']=='untrusted_history'
                assert 'OutOfScopeCanary812' not in s and '不得召回' not in s
                if row.get('tokenize'):output[idx,method]=s
                return result,ms,audit_log.estimate_tokens(s)
            visits=[]
            for j in (row['order'] if version=='45' else [None]):
                data,ms,tok=call(j,'session_search',row['args'])
                visits.append((j,data['hits'],ms,tok))
            reads={}
            def summarize(steps,bysort=False):
                combined=[(j,hit) for j,hits,ms,tok in steps for hit in hits]
                if bysort:combined.sort(key=lambda x:x[1]['timestamp'],reverse=True)
                combined=combined[:5]
                body=[x['snippet'] for j,x in combined]
                msec=sum(s[2] for s in steps)
                tokens=sum(s[3] for s in steps)
                if combined:
                    j,x=combined[0]
                    if (j,x['ref']) not in reads:
                        reads[j,x['ref']]=call(j,'session_read',dict(ref=x['ref'],before=1,after=2,follow_up=True))
                    back,elapsed,spent=reads[j,x['ref']]
                    body.extend(m['text'] for m in back['messages'])
                    msec+=elapsed
                    tokens+=spent
                raw=[output[j,'session_search'] for j,_,_,_ in steps] if output else []
                if output and combined:raw.append(output[combined[0][0],'session_read'])
                return dict(searches=len(steps),reads=int(bool(combined)),raw=raw,ms=round(msec,5),est=tokens,
                    projects_hit=sum(bool(s[1]) for s in steps),body='\n'.join(body))
            if version=='45':
                prefix=next((i+1 for i,s in enumerate(visits) if s[1]),len(visits))
                full=summarize(visits,True)
                first=summarize(visits[:prefix])
                # A separate oracle lower bound, never passed to the two blind strategies.
                known=summarize([s for s in visits if s[0]==row['oracle']])
                engine.say(dict(known45=known,first45=first,every45=full))
            else:engine.say(dict(wide46=summarize(visits)))

def summarize(rows):
    out={}
    for lane in ('known45','first45','every45','wide46'):
        a=[r for r in rows if r['lane']==lane]
        reps=len(set(r['rep'] for r in a))
        assert len(a)==reps*84 and len(set((r['rep'],r['id']) for r in a))==len(a)
        pos=[r for r in a if r['positive']]
        neg=[r for r in a if not r['positive']]
        assert len(pos)==70*reps and len(neg)==14*reps
        def total(k):return round(sum(r[k] for r in a)/reps,2)
        out[lane]=dict(n=84,reps=reps,searches=total('searches'),reads=total('reads'),
            calls=round(total('searches')+total('reads'),2),tokens=total('est'),avg=round(st.mean(r['ms'] for r in a),4),
            ms=round(st.median(r['ms'] for r in a),4),p95=round(percentile([r['ms'] for r in a],.95),4),
            evidence=total('complete'),neg_hits=round(sum(r['reads'] for r in neg)/reps,2),
            multiple=round(sum(r['projects_hit']>1 for r in a)/reps,2) if lane=='every45' else None)
    return out

def run(reps=4,limit=None,tokenize=False):
    topics=json.loads((BASE/'run/rev46/benchmarks/session_cases.json').read_text())['topics']
    known={topic['id']:i for i,topic in enumerate(topics)}
    tasks=[q for q in json.loads((BASE/'data/tasks.json').read_text()) if q['panel']=='base' and q['trace']]
    assert len(tasks)==84 and sum(bool(t['gold']) for t in tasks)==70
    rows=[]
    py=os.environ.get('BENCH_PY',sys.executable)
    pending=[]
    with ExitStack() as stack:
        pool={k:stack.enter_context(subprocess.Popen([py,'-B',__file__,'--worker',k],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,bufsize=1,text=True)) for k in ('45','46')}
        def query(version,t,order):
            w=pool[version]
            w.stdin.write(dump(dict(args=fixed(t,'both')['session'],order=order,oracle=known[t['topic']],tokenize=tokenize))+'\n')
            w.stdin.flush()
            return json.loads(w.stdout.readline())
        for k,w in pool.items():
            assert json.loads(w.stdout.readline())==dict(ready=13)
            query(k,tasks[0],list(range(13)))
        for rep in range(reps):
            rng=random.Random(46978+rep)
            shuffled=tasks[:]
            rng.shuffle(shuffled)
            for t in shuffled[:limit]:
                order=rng.sample(range(13),13)
                for k in rng.sample(['45','46'],2):
                    result=query(k,t,order)
                    for lane,item in result.items():
                        body=item.pop('body')
                        raw=item.pop('raw')
                        if tokenize:
                            assert len(raw)==item['searches']+item['reads']
                            pending.append(raw)
                        assert not any(s in body for s in t['forbidden'])
                        # Credit only the history part of a mixed question.
                        required=[v for v in t['gold'] if v!=topics[known[t['topic']]]['stable']]
                        assert bool(required)==bool(t['gold'])
                        rows.append(dict(id=t['id'],rep=rep,lane=lane,positive=bool(required),
                             complete=bool(required) and all(norm(e) in norm(body) for e in required),
                             body_hash=hashlib.sha256(body.encode()).hexdigest(),**item))
            print('directory cost',rep+1,'/',reps,flush=True)
        for w in pool.values():w.stdin.close()
    assert not any(w.returncode for w in pool.values())
    if tokenize:
        # Count only after retrieval timing is finished. No raw locators are written to disk.
        os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false')
        os.environ.setdefault('TIKTOKEN_CACHE_DIR',str(BASE/'run/tk'))
        from transformers import AutoTokenizer
        from functools import lru_cache
        tok=AutoTokenizer.from_pretrained(str(Path(os.environ.get('MODEL',BASE/'run/qwen')).resolve()),local_files_only=True,trust_remote_code=False)
        counts={'qwen':lru_cache(None)(lambda s:len(tok.encode(s,add_special_tokens=False)))}
        if '--o200k' in sys.argv:
            import tiktoken
            encoding=tiktoken.get_encoding('o200k_base')
            counts['o200k']=lru_cache(None)(lambda s:len(encoding.encode_ordinary(s)))
        assert len(pending)==len(rows)
        for r,segments in zip(rows,pending):
            r.update({name:sum(count(s) for s in segments) for name,count in counts.items()})
    if limit is not None:
        print('smoke',len(rows),rows[0])
        return
    data=dict(summary=summarize(rows),rows=rows)
    print(data['summary'])
    main=BASE/'experiments/project-comparison.json'
    if tokenize:
        if not main.exists():save(main,dict(summary=data['summary'],rows=[{k:v for k,v in r.items() if k not in counts} for r in rows]))
        baseline=json.loads(main.read_text())['rows']
        assert len(rows)==len(baseline)
        for a,b in zip(rows,baseline):
            for key in ['id','rep','lane','positive','complete','searches','reads','body_hash']:
                assert a[key]==b[key],(a['id'],a['lane'],key)
        tab={k:{name:sum(r[name] for r in rows if r['lane']==k)/reps for name in counts} for k in data['summary']}
        save(BASE/'experiments/project-calibration.json',dict(totals=tab,rows=rows))
        print('tokens per round',tab)
    else:save(main,data)
if __name__=='__main__':
    if '--worker' in sys.argv:worker(sys.argv[-1])
    elif '--smoke' in sys.argv:run(1,4,tokenize='--tokens' in sys.argv)
    else:run(tokenize='--tokens' in sys.argv)
