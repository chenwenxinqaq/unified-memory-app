"""Post-hoc control after observing over-answering on the first-batch question.
The twelve original items diagnose the failure. The independent examples are separately scored.
The two policies only differ when a question asks for an initial answer alone.
"""
import sys,os,re,random,time,tempfile,contextlib,hashlib,json,subprocess
from pathlib import Path
from bench import BASE,SRC,dump,save
from taskset import norm,grade
from infer import ANSWER,Model
import engine
# Phone-sized fictional records with the target named only at the start.
NEW=[
('柳湾寄送','运单号','RW-17','RW-46'),
('银滩展牌','物料编码','BC-203','BB-102'),
('茶山访客','集合地点','东二厅','西四厅'),
('飞燕导航','路线名称','西支线','湖心线'),
('竹溪定稿','交接人','林杨','叶可'),
('塔影排班','签到时刻','09:20','08:35'),
('云岸插画','纸型','A4','A3'),
('青莲备件','托盘编号','B13','X91'),
('雁湖茶单','套餐名','霞光','初月'),
('春砚样机','固件号','2.4.9','2.5.1'),
('联峰车站','站台号','七号台','五号台'),
('峰景馆藏','书架号','HS-9','KT-3')]
def first_only(question):
    return bool(re.search(r'第一次|最早|起初|首批|最开始|当初|原来|初始|第一版',question) and
                not re.search(r'最终|后来|最新|更正|修改|改为|调整|现在|分别|各是|修订|目前',question))
def follow(plan,question):
    if plan=='adapt' and first_only(question):
        return dict(before=1,after=1,follow_up=False)
    return dict(before=1,after=2,follow_up=True)
RULE='''\n只按问题指定的时间作答。问第一次时不要附后续更正。问最终时不要附初始值。只有明确问两个值，才允许用 |。'''
def fixtures(home):
    engine.isolate(home)
    sys.path[:0]=[str(BASE/'run/rev46/benchmarks'),str(BASE/'run/rev46/mcp')]
    import server,session_access,session_index,session_fixtures as fixture,session_cross as cross
    sources=list(session_access.SOURCES)
    cases=cross.make_cases(home,sources)
    tasks=list(t for t in engine.taskset.crossing(cases,cross.TOPICS) if t['kind']=='source')
    for i,(topic,item,first,last) in enumerate(NEW):
        a=[f'{topic} 原来登记的{item}是什么？',f'{topic} 第一版记录里的{item}是什么？',
           f'{topic} 最开始用的{item}是什么？',f'{topic} 起初的{item}是什么？'][i%4]
        b=f'{topic} 的{item}最终改为什么？'
        c=f'{topic} 的{item}原来和更正后分别是什么？'
        if i%2:
            turns=[('user',topic+'的'+item+'当时是什么？'),('assistant','记录中写的是'+first+'。')]
        else:
            turns=[('user',topic+'的'+item+'暂定为'+first+'。'),('assistant','我已收好。')]
        if i%3: turns+=[('user','再看看排版。'),('assistant','已经看过。'),('user','顺便核对标题。'),('assistant','好的。')]
        turns+=[('user','上一版已经作废，最后改为'+last+'。','2026-06-19')]
        fixture.seed(home,home/f'新项目{i:02}',sources[i%4],f'new{i:02}',turns)
        for kind,question,gold in [('initial',a,[first]),('final',b,[last]),('both',c,[first,last])]:
            assert not any(norm(g) in norm(question) for g in gold)
            tasks.append(dict(id=kind+'-'+str(i),kind=kind,ask=question,gold=gold,params=dict(query=topic)))
    session_access.change_all(sources,allow_mcp=True,excluded=[str(home/'忽略')],home=home)
    assert not session_index.refresh(home)['partial']
    server.AUDIT_HOME=home
    server.SESSION_PROJECT=str(home/'unrelated')
    return tasks,server
def worker():
    with tempfile.TemporaryDirectory(prefix='impact-temporal-') as h:
        tasks,server=fixtures(Path(h).resolve())
        engine.say(tasks)
        def call(name,**kw):
            raw,d=server._handle_tool_call(None,name,kw)
            assert not d['partial'] and d['trust']=='untrusted_history'
            s=raw['content'][0]['text']
            assert '不得召回' not in s
            return d,name+' '+s
        for line in sys.stdin:
            job=json.loads(line)
            data,s=call('session_search',**job['params'])
            assert data['hits']
            read,r=call('session_read',ref=data['hits'][0]['ref'],**job['options'])
            engine.say(dict(material=s+'\n'+r,body='\n'.join([x['snippet'] for x in data['hits']]+[x['text'] for x in read['messages']])))
def validate():
    with tempfile.TemporaryDirectory(prefix='impact-guard-') as h:
        tasks,_=fixtures(Path(h).resolve())
        assert len(tasks)==48
        results={k:sum(first_only(t["ask"]) for t in tasks if t['kind']==k) for k in ('source','initial','final','both')}
        print(results)
        assert results==dict(source=12,initial=12,final=0,both=0)
def run(out):
    model=Model()
    rng=random.Random(62336)
    filename=out/'temporal1.jsonl'
    assert not filename.exists()
    with subprocess.Popen([os.environ['BENCH_PY'],'-B',str(SRC/'temporal.py'),'--worker'],text=True,bufsize=1,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as p,filename.open('w',buffering=1) as f:
        try:
            tasks=json.loads(p.stdout.readline())
            save(out/'temporal-Q.json',tasks)
            rng.shuffle(tasks)
            for i,t in enumerate(tasks):
                condition=first_only(t['ask'])
                # Unchanged requests are measured once and re-used for identical arms only.
                order=['always','adapt','clarify'] if condition else ['always','clarify']
                rng.shuffle(order)
                for policy in order:
                    t0=time.perf_counter()
                    options=follow(policy,t['ask'])
                    p.stdin.write(dump({'options':options,'params':t['params']})+'\n')
                    p.stdin.flush()
                    info=json.loads(p.stdout.readline())
                    body=info['material']
                    prompt=ANSWER+(RULE if policy=='clarify' else '')
                    from infer import answer_input
                    a=model.generate(prompt,answer_input(t['ask'],body))
                    wall=(time.perf_counter()-t0)*1000
                    row=dict(id=t['id'],kind=t['kind'],method=policy,answer=a['text'],wall_ms=round(wall,3),
                             hash=hashlib.sha256(body.encode()).hexdigest(),tokens=a['input']+a['output'],input=a['input'],output=a['output'],
                             stop=a['stop'],**grade(t,a['text'],info['body']))
                    f.write(dump(row)+'\n')
                if (i+1)%6==0:print('time-scope',i+1,'/',len(tasks),flush=True)
        finally:
            p.stdin.close();p.wait(timeout=20)
if __name__=='__main__':
    if '--worker' in sys.argv:worker()
    elif '--validate' in sys.argv:validate()
    else:run(BASE/'experiments/model')
