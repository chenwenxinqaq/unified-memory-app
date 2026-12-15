"""Compare a per-character proxy with two actual tokenizers, without model calls."""
import os,json,re,sys
from pathlib import Path
from bench import BASE,workers,fixed,save
def split(raw):
    return [x.split(' ',1) for x in re.split(r'\n(?=(?:memory|session)_(?:search|read) )',raw)]
def canonical(raw):
    # Mask only the synthetic store bookkeeping dates and randomly signed locators.
    # Leave message text, session dates, order, JSON keys, and all other metadata intact.
    raw=re.sub(r'("(?:updated_at|created_at)":\s*")[^"]+(")',r'\1DATE\2',raw)
    raw=re.sub(r'((?:updated_at|created_at): \\")[^"\\]+(\\")',r'\1DATE\2',raw)
    raw=re.sub(r'("ref":\s*")s[12]_[A-Za-z0-9_-]{60,92}(")',r'\1REF\2',raw)
    return raw
def main():
    os.environ.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",TOKENIZERS_PARALLELISM="false")
    os.environ.setdefault('TIKTOKEN_CACHE_DIR',str(BASE/'run/tk'))
    from transformers import AutoTokenizer
    tok=AutoTokenizer.from_pretrained(str(Path(os.environ.get('MODEL',BASE/'run/qwen')).resolve()),local_files_only=True,trust_remote_code=False)
    tokenizers={'qwen':lambda x:len(tok.encode(x,add_special_tokens=False))}
    if '--o200k' in sys.argv:
        import tiktoken
        bpe=tiktoken.get_encoding("o200k_base")
        tokenizers["o200k"]=lambda x:len(bpe.encode_ordinary(x))
    allrows=[];checks=[]
    with workers(['old','local','wide','cross']) as pool:
        for panel,mode,lanes in [('base','local',[('old','both'),('local','both'),('wide','both'),('local','memory'),('local','history')]),
                                  ('cross','cross',[('cross','ranked'),('cross','literal')])]:
            for qid,task in pool[mode].tasks.items():
                store={}
                for m,lane in lanes:
                    sample=pool[m].request(fixed(task,lane))
                    segments=split(sample['raw'])
                    assert [t for t,s in segments]==sample['calls']
                    data={k:sum(fn(v) for t,v in segments) for k,fn in tokenizers.items()}
                    brief={k:fn(sample['brief']) for k,fn in tokenizers.items()}
                    if lane=='both':
                        store[m]=sample
                    allrows.append(dict(lane=m+'-'+lane,id=qid,estimated=sample['est'],**data,brief=brief))
                if panel=='base':
                    a,b=store['old'],store['local']
                    same=canonical(a['raw'])==canonical(b['raw'])
                    checks.append(dict(id=qid,same_text=a['evidence']==b['evidence'],
                         same_brief=a['brief']==b['brief'],same_normalized=same,
                         same_estimate=a['est']==b['est'],same_calls=a['calls']==b['calls'],
                         wide_same_text=store['wide']['evidence']==b['evidence']))
    s={k:sum(v[k] for v in checks) for k in checks[0] if k!='id'}
    by={}
    for lane in dict.fromkeys(x['lane'] for x in allrows):
        rows=[r for r in allrows if r['lane']==lane]
        by[lane]={k:sum(r[k] for r in rows) for k in ('estimated',*tokenizers.keys())}
    assert len(checks)==96 and len(allrows)==672
    print(s,by,flush=True)
    save(BASE/'experiments/calibration.json',dict(stats=s,totals=by,rows=allrows,checks=checks))
if __name__=='__main__':main()
