"""Isolated tool execution for the paired benchmark. No user data or live grants."""
import json, os, sys, time, tempfile, contextlib, re, argparse
from pathlib import Path
from unittest.mock import patch
import taskset
BASE=Path(__file__).resolve().parent.parent

def isolate(home):
    for k in tuple(os.environ):
        if k.startswith("UNIFIED_MEMORY"):os.environ.pop(k,None)
    os.environ.update(HOME=str(home),UNIFIED_MEMORY_ENV_ID="quality",
       UNIFIED_MEMORY_CONFIG_DIR=str(home/'config'),UNIFIED_MEMORY_STATE_DIR=str(home/'state'),
       UNIFIED_MEMORY_ROOT=str(home/'unused'),UNIFIED_MEMORY_DISABLE_APP_FALLBACK="1",
       UNIFIED_MEMORY_DISABLE_DETACHED_SYNC="1",UNIFIED_MEMORY_ORIGIN="client",PYTHONDONTWRITEBYTECODE="1")
    os.chdir(home)

def prepare(mode,home,source):
    global server, audit_log, cross, store
    isolate(home)
    sys.path.insert(0,str(source/'mcp'))
    sys.path.insert(0,str(BASE/'run/rev46/benchmarks'))
    import server, audit_log,session_access, quality_cases as qc, session_cross as cross
    store=None
    if mode in ('old','local','wide'):
        corpus=json.loads((BASE/'run/rev46/benchmarks/session_cases.json').read_text())
        tasks=list(taskset.primary(corpus,qc))
        seed=qc.fixture.seed
        def make(h,p,client,slug,*args,**kw):
            if mode=='wide' and slug.startswith('thread-'):
                p=home/('work-'+slug.split('-')[1])
                p.mkdir()
            return seed(h,p,client,slug,*args,**kw)
        with patch.object(qc.fixture,'seed',make):
            store=qc.stage(server,home,corpus)
        time.sleep(server.ENTRY_CACHE_SETTLE_NS/1e9)
        store.search("预热")
        if mode=='wide':
            session_access.change_all(list(qc.DOMAINS),allow_mcp=True,excluded=[str(home/'scope-2')],home=home)
    elif mode=='cross':
        cases=cross.make_cases(home,list(session_access.SOURCES))
        tasks=list(taskset.crossing(cases,cross.TOPICS))
        session_access.change_all(list(session_access.SOURCES),allow_mcp=True,excluded=[str(home/'忽略')],home=home)
    elif mode=='stress':
        tasks=list(taskset.stress(cross.TOPICS))
        run=cross.adversarial(home)
        assert not run['errors']
    else:raise ValueError(mode)
    coverage={}
    if mode in ('wide','cross','stress'):
        import session_index
        server.SESSION_PROJECT=str(home/'unrelated')
        server.AUDIT_HOME=home
        result=session_index.refresh(home)
        assert not result['partial'], result['warnings']
        coverage=result['coverage']
    else:assert server.SESSION_PROJECT==str(home/'scope')
    assert Path.home()==home
    assert str(Path(server.__file__).resolve()).startswith(str(source)+os.sep)
    assert not [(t['id'],w) for t in tasks for w in t['gold'] if taskset.norm(w) in taskset.norm(t['ask'])]
    return tasks,coverage

def display(results):
    """Read-only presentation experiment. No labels, questions, task type, or target terms."""
    lines=[]
    def line(s):
        if s not in lines:lines.append(s)
    for name,data in results:
        if name=='memory_search':
            for hit in data:
                txt=list(dict.fromkeys(hit.get(k,"").strip() for k in ("title","description","snippet") if hit.get(k)))
                line("整理记录 "+" · ".join(txt))
        elif name=='memory_read':
            body=data['content'].split('\n---\n',1)[-1].strip()
            if body.startswith('# '):body=body.split('\n',1)[-1].strip()
            if body and not any(body in prior for prior in lines):line("整理正文 "+body)
        elif name=='session_search':
            for h in data['hits']:
                line('命中 '+tag(h,h)+' '+h['snippet'])
        elif name=='session_read':
            for m in data['messages']:
                line('原话 '+tag(data,m)+' '+m['text'])
        if isinstance(data,dict) and data.get('partial'):line('部分历史未检查。')
    return '\n'.join(lines) or '未找到相关材料。'

def tag(meta,m):
    return ' '.join(str(p) for p in [meta.get('project'),meta.get('source'),m.get('timestamp'),m.get('role'),m.get('relation')] if p)

def invoke(plan):
    options=plan.get('session')
    memory=plan.get('memory')
    results=[];calls=[];tokens=0;original=[];content=[];flags=[]
    start=time.perf_counter()
    def fetch(name,**kwargs):
        nonlocal tokens
        result,_=server._handle_tool_call(store,name,kwargs)
        s=result['content'][0]['text'];data=json.loads(s)
        if "OutOfScopeCanary812" in s or "不得召回" in s:
            raise AssertionError("source restriction")
        if name.startswith('session_'):
            if data.get('partial') or data['trust']!='untrusted_history':
                raise AssertionError('scope')
        calls.append(name)
        tokens+=audit_log.estimate_tokens(s)
        original.append(name+' '+s)
        results.append((name,data))
        return data
    if memory:
        hits=fetch('memory_search',query=memory,limit=5,compact=True)
        content+=[h.get(k,'') for h in hits for k in ('title','description','snippet')]
        if hits:
            entry=fetch('memory_read',path=hits[0]['ref'])
            content.append(entry['content'])
    top=None;first=[];num=0;matched=[]
    if options:
        ctx=cross.literal_order(options['query']) if plan.get('literal') else contextlib.nullcontext()
        with ctx:
            hits=fetch('session_search',**options)['hits']
        num=len(hits)
        if hits:top=hits[0].get('project')
        matched=[h['snippet'] for h in hits]
        content+=matched
        for hit in hits[:plan.get('nread',1)]:
            data=fetch('session_read',ref=hit['ref'],before=1,after=2,follow_up=True)
            body=[m['text'] for m in data['messages']]
            if not first:first=body
            content+=body
    t=(time.perf_counter()-start)*1000
    return dict(tool_ms=round(t,4),calls=calls,est=tokens,raw='\n'.join(original) or '未找到相关材料。',
                brief=display(results),evidence='\n'.join(content),top=top,first='\n'.join(first),num=num)

def say(d): print(json.dumps(d,ensure_ascii=False,separators=(',',':')),flush=True)
def main():
    mode=sys.argv[1];source=BASE/'run'/('rev45' if mode=='old' else 'rev46')
    with tempfile.TemporaryDirectory(prefix="impact-") as d:
        tasks,coverage=prepare(mode,Path(d).resolve(),source)
        say(dict(mode=mode,tasks=tasks,coverage=coverage,version=(source/'VERSION').read_text().strip()))
        for line in sys.stdin:
            p=json.loads(line)
            if p is None:break
            say(invoke(p))
if __name__=='__main__':main()
