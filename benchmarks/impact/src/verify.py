"""Independent checks for report exports. No model, user data, or network needed."""
import hashlib,statistics as st,csv,zipfile,json,math,re
from collections import Counter,defaultdict
from pathlib import Path
from html.parser import HTMLParser
from bench import BASE
from replay import protocol
REPORT=BASE/'report'
def read(name):return json.loads((REPORT/name).read_text())
def get(name):
    with (REPORT/name).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))
def percentile(a):
    return round(sorted(a)[math.ceil(.95*len(a))-1],3)
class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags=set()
        self.hrefs=[]
        self.value=''
        self.save=False
    def handle_starttag(self,t,attrs):
        a=dict(attrs)
        if 'id' in a:
            assert a['id'] not in self.tags
            self.tags.add(a['id'])
        if t=='script' and a.get('id')=='data':self.save=True
        if t=='a':self.hrefs.append(a['href'])
        assert not a.get('src')
    def handle_endtag(self,tag):
        if tag=='script':self.save=False
    def handle_data(self,data):
        if self.save:self.value+=data
def run():
    if not __debug__:raise ValueError('assertions disabled')
    protocol(True)
    doc=read('results.json')
    assert doc['invocations']==1496
    assert len(doc['questions'])==216
    assert not doc['control']['speed']['errors']
    assert doc['control']['guards']>=11
    trials=get('trials.csv')
    routes=get('plans.csv')
    route={r['id']:r for r in routes}
    assert len(trials)==1200 and len(route)==len(routes)==96
    assert sum(doc['routing']['modes'].values())==96
    assert sum(sum(counts.values()) for counts in doc['routing']['matrix'].values())==96
    keys=[(r['phase'],r['method'],r['id']) for r in trials]
    assert len(keys)==len(set(keys))
    assert Counter(p for p,l,i in keys)==dict(main=672,plan=288,sort=192,stress=48)
    for method,counts in doc['diagnosis'].items():
        assert Counter(r['diagnosis'] for r in trials if r['method']==method)==counts
        v=doc['phases']['plan']['methods'][method]
        assert sum(counts.get(k,0) for k in ['pass','padding','answer'])==v['evidence']
        assert counts.get('pass',0)+counts.get('abstain',0)==v['v']
    g=defaultdict(list)
    for r in trials:
        tag=r['phase'],r['method']
        g[tag].append(r)
        assert doc['questions'][r['id']]['ask']==r['question']
        assert doc['questions'][r['id']]['gold']==json.loads(r['reference'])
        assert int(r['tokens'])==int(r['input'])+int(r['output'])
        assert int(r['input'])>0 and int(r['output'])>0
        assert float(r['wall_ms'])+0.1>=sum(float(r[k]) for k in ['generation_ms','planning_ms','transport_ms'])
        assert float(r['transport_ms'])+.01>=float(r['mcp_ms'])
        if tag[0]=='plan':
            rr=route[r['id']]
            assert rr['text']==r['route'] and rr['wall_ms']==r['planning_ms']
            assert int(r['planning_tokens'])==int(rr['input'])+int(rr['output'])
        else:assert int(r['planning_tokens'])==0
        if r['verified']=='True':
            assert r['correct']==r['substance']=='True'
            assert (r['complete']=='True') if r['answerable']=='True' else (r['decline']=='True')
    for (phase,lane),rows in g.items():
        d=doc['phases'][phase]['methods'][lane]
        n=len(rows)
        assert d['n']==n and d['v']==sum(r['verified']=='True' for r in rows)
        assert d['substance']==sum(r['substance']=='True' for r in rows)
        assert d['canonical']==sum(r['canonical']=='True' for r in rows) and d['canonical']<=d['v']
        assert d['evidence']==sum(r['complete']=='True' for r in rows)
        assert d['abstain']==sum(r['decline']=='True' and r['answerable']=='False' for r in rows)
        assert d['calls']==sum(len(json.loads(r['tools'])) for r in rows)
        assert d['total']==sum(int(r['tokens']) for r in rows)
        ms=[float(r['wall_ms']) for r in rows]
        assert d['p50']==round(st.median(ms),3) and d['p95']==percentile(ms)
        assert math.isclose(d['mean'],sum(ms)/n,abs_tol=.00051)
        assert math.isclose(d['avg'],d['total']/n,abs_tol=.00501)
    for panel in doc['phases'].values():
        for pair in panel['pairs']:
            a,b=[panel['methods'][pair[k]] for k in ['reference','candidate']]
            assert pair['up']-pair['down']==b['v']-a['v']
            assert pair['fact_wins']-pair['fact_losses']==b['substance']-a['substance']
            assert pair['content_shared']['n']==b['substance']-pair['fact_wins']
            assert pair['strict_shared']['n']==b['v']-pair['up']
    paired=get('tool-pairs.csv')
    assert len(paired)==doc['control']['measurements']
    assert len(set((r['mode'],r['lane'],r['id'],r['repeat']) for r in paired))==len(paired)
    proj=get('project-lookup.csv')
    terms=get('query-terms.csv')
    assert len(terms)==72 and len({(r['id'],r['mode']) for r in terms})==72
    for row in doc['collisions']['summary']:
        chosen=[r for r in terms if all(str(row[k])==r[k] for k in ('mode','shape','noise'))]
        assert len(chosen)==4
        for k in ('complete','target5','partial','more'):
            assert sum(r[k]=='True' for r in chosen)==row[k]
    assert len(proj)==4*4*84
    for k,v in doc['projects'].items():
        z=[r for r in proj if r['lane']==k]
        assert len(z)==4*84 and len({(r['rep'],r['id']) for r in z})==len(z)
        assert v['calls']==sum(int(r['searches'])+int(r['reads']) for r in z)/4
        assert v['evidence']==sum(r['complete']=='True' for r in z)/4
        for col in ('qwen','o200k'):
            if col in v:assert v[col]==sum(int(r[col]) for r in z)/4
    cal=get('token-check.csv')
    assert len(cal)==672
    for k,tab in doc['control']['cal'].items():
        assert all(v==sum(int(r[col]) for r in cal if r['lane']==k) for col,v in tab.items())
    forms=get('handoffs.csv')
    assert len(forms)==48
    for k,d in doc['forms'].items():
        f=[r for r in forms if r['method']==k]
        assert len(f)==12 and d['slots']==sum(int(r['slots']) for r in f)
        assert d['verified']==sum(r['verified']=='True' for r in f)
    timings=get('speed.csv')
    assert len(timings)==32
    for i in range(4):
        for rep in range(4):
            s=[r for r in timings if r['id']==str(i) and r['rep']==str(rep)]
            assert len(s)==2 and {r['method'] for r in s}=={'linear','indexed'}
            assert s[0]['prompt_hash']==s[1]['prompt_hash']
    aux=get('temporal.csv')
    assert len(aux)==120 and len(read('temporal-questions.json'))==48
    for rows in [forms,timings,aux]:
        for r in rows:assert int(r['tokens'])==int(r['input'])+int(r['output'])
    markup=(REPORT/'index.html').read_text()
    p=Page();p.feed(markup);p.close()
    assert json.loads(p.value)==doc
    for h in p.hrefs:
        if h.startswith('#'):
            if len(h)>1:assert h[1:] in p.tags
        else:assert '/' not in h and (REPORT/h).is_file()
    with zipfile.ZipFile(REPORT/'benchmark-kit.zip') as z:
        assert z.testzip() is None
        assert all(n.startswith('benchmark-kit/') and '..' not in n and not n.endswith(('.bin','.safetensors','.dylib')) for n in z.namelist())
        assert all(('benchmark-kit/'+name) in z.namelist() for name in ['README.md','src/replay.py','src/export.py','src/verify.py','run/model.json','snapshot.zip'])
    for name in REPORT.iterdir():
        if name.suffix in ('.html','.csv','.json','.md'):
            raw=name.read_text(encoding='utf-8-sig')
            assert not re.search(r'/Users/[^/]+/|/private/var/folders/|OutOfScopeCanary812|s[12]_[A-Za-z0-9_-]{60,92}',raw),name
    print('OK | 1,496 model calls | 216 QA tasks | 1,200 answers |',len(paired),'paired tool rows | 1,344 project rows | HTML and kit')
def manifest():
    files=sorted(f for f in REPORT.iterdir() if f.is_file() and not f.name.startswith('.') and f.name!='SHA256SUMS')
    lines=[hashlib.sha256(f.read_bytes()).hexdigest()+'  '+f.name+'\n' for f in files]
    (REPORT/'SHA256SUMS').write_text(''.join(lines))
if __name__=='__main__':
    run()
    manifest()
