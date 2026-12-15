"""Exploratory stress case: a short code is reused, a second code occurs in the same or another turn.
All transcripts, workspaces and dates here are fictional.
"""
import tempfile,time,os,sys,random,json,statistics
from pathlib import Path
from bench import BASE,save
import engine

def make(home,fx,sources):
    cases=[]
    files=[]
    def seed(source,project,turns,date):
        i=len(files)
        p=fx.seed(home,home/project,source,f'case{i:05}',turns,day=date)
        # Deterministic file order, distinct from the message timestamps.
        stamp=1782000000+i
        os.utime(p,(stamp,stamp))
        files.append(p)
    for noise in (0,8,56):
        for shape in ('together','separate'):
            for source in sources:
                n=len(cases)
                a,b=f'EP{n+4}',f'CP{n+4}'
                old,new=f'初版{n+219}',f'定稿{n+831}'
                label=a+' '+b if shape=='together' else a
                project=f'制版组{n:02}'
                first=label+' 选用了'+old+'。'
                last=('印单 '+b+'，' if shape=='separate' else '')+'更正，交付用'+new+'。'
                seed(source,project,[('user',label+' 选哪个版次？'),('assistant',first),('user',last)],'2026-05-01')
                cases.append(dict(id=f'pair{n:02}',source=source,a=a,b=b,old=old,new=new,
                                  project=project,shape=shape,noise=noise))
                for j in range(noise):
                    # Real short multi-turn exchanges on the same first code. Only B is distinctive.
                    seed(sources[(n+j)%4],f'其它任务{j%11:02}',[
                        ('user',a+f' 的第{j+1}号展板怎么打印？'),('assistant',a+f' 用样稿{j+1}。'),
                        ('user','请留一份预览。')],'2026-06-03')
    while len(files)<720:
        i=len(files)
        seed(sources[i%4],f'装订组{i%5:02}',[('user',f'第{i}册正在核对书目。')],'2026-06-12')
    assert len(files)==720 and len(cases)==24
    return cases

def run(home):
    engine.isolate(home)
    sys.path[:0]=[str(BASE/'run/rev46/benchmarks'),str(BASE/'run/rev46/mcp')]
    import server,session_access,session_fixtures as fx
    cases=make(home,fx,list(session_access.SOURCES))
    session_access.change_all(list(session_access.SOURCES),allow_mcp=True,home=home)
    server.AUDIT_HOME=home
    server.SESSION_PROJECT=str(home/'unrelated')
    def call(name,**kw):
        start=time.perf_counter()
        payload,d=server._handle_tool_call(None,name,kw)
        ms=round((time.perf_counter()-start)*1000,3)
        assert d['trust']=='untrusted_history'
        return d,ms
    cold=[]
    for j in range(6):
        item=cases[0]
        d,ms=call('session_search',query=item['a']+' '+item['b'],role='all',limit=5)
        c=d['coverage']
        cold.append(dict(search=j+1,ms=ms,hits=len(d['hits']),partial=d['partial'],**c))
        if not c['pending']:break
    assert c['discovered']==c['checked']==720 and not d['partial'] and not c['skipped']
    samples=[]
    rng=random.Random(8412)
    order=[(case,method) for case in cases for method in ['single','joint','second']]
    rng.shuffle(order)
    for t,method in order:
        text={'single':t['a'],'joint':t['a']+' '+t['b'],'second':t['b']}[method]
        d,ms=call('session_search',query=text,role='all',limit=5)
        assert d['coverage']['checked']==720 and not d['coverage']['updated']
        hits=d['hits']
        body=[]
        read_ms=0
        if hits:
            r,read_ms=call('session_read',ref=hits[0]['ref'],before=1,after=2,follow_up=True)
            assert r['project_id']==hits[0]['project_id']
            body=[m['text'] for m in r['messages']]
        complete=bool(hits and hits[0]['project']==t['project'] and
                      all(term in '\n'.join(body) for term in (t['old'],t['new'])))
        samples.append(dict(**t,mode=method,query=text,hits=len(hits),more=d['has_more'],
                           partial=d['partial'],target5=any(x['project']==t['project'] for x in hits),
                           complete=complete,search_ms=ms,read_ms=read_ms))
    assert len(samples)==72
    summary=[]
    for shape in ('together','separate'):
        for n in (0,8,56):
            for mode in ('single','joint','second'):
                s=[r for r in samples if r['shape']==shape and r['noise']==n and r['mode']==mode]
                assert len(s)==4
                summary.append(dict(shape=shape,noise=n,mode=mode,n=len(s),
                    **{k:sum(int(r[k]) for r in s) for k in ('target5','complete','partial','more')},
                    empty=sum(r['hits']==0 for r in s),p50=round(statistics.median(r['search_ms'] for r in s),3)))
    return dict(cold=cold,summary=summary,rows=samples)
if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='topic-collision-') as root:
        result=run(Path(root).resolve())
    save(BASE/'experiments/collisions.json',result)
    print(result['cold'])
    for r in result['summary']:
        print(r['shape'],r['noise'],r['mode'],r['complete'],r['target5'],r['empty'],r['partial'])
