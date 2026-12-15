"""Second synthetic control run. Measure how much evidence, references and presentation consume."""
from pathlib import Path
import os,json,re,sys,statistics
from collections import defaultdict
from bench import BASE,workers,fixed,save,dump
from calibrate import split,canonical
def no_overhead(s):
    # Keep all real test dates, only mask synthetic store timestamps.
    return re.sub(r'(?m)^((?:updated_at|created_at): )".+"$',r'\1"DATE"',s)
def project_refs(s):
    # A hypothetical local-only rendering. Not a proposal to drop signed refs on the wire.
    return re.sub(r'("(?:ref|project_id)"\s*:\s*")(?:s[12]_[A-Za-z0-9_-]{60,92}|[a-f0-9]{16})(")',
                  r'\1X\2',s)
def main():
    os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false')
    os.environ.setdefault('TIKTOKEN_CACHE_DIR',str(BASE/'run/tk'))
    from transformers import AutoTokenizer
    tok=AutoTokenizer.from_pretrained(str(Path(os.environ.get('MODEL',BASE/'run/qwen')).resolve()),local_files_only=True,trust_remote_code=False)
    tokenizers={'qwen':lambda x:len(tok.encode(x,add_special_tokens=False))}
    if '--o200k' in sys.argv:
        import tiktoken
        bpe=tiktoken.get_encoding('o200k_base')
        tokenizers['o200k']=lambda s:len(bpe.encode_ordinary(s))
    matches=[]
    by={}
    with workers(['old','local','wide','cross']) as pool:
        for mode,lanes in [('local',[('old','both'),('local','both'),('wide','both')]),('cross',[('cross','ranked'),('cross','literal')])]:
            for qid,task in pool[mode].tasks.items():
                store={}
                for m,lane in lanes:
                    sample=pool[m].request(fixed(task,lane))
                    store[m]=sample
                    if m=='local':continue
                    code=m+'-'+lane
                    for tokenizer,fn in tokenizers.items():
                        counts=by.setdefault(code,{}).setdefault(tokenizer,defaultdict(int))
                        for tool,s in split(sample['raw']):
                            num=fn(s)
                            counts[tool]+=num
                            counts['total']+=num
                            counts['ref_cost']+=num-fn(project_refs(s))
                            counts['pretty_cost']+=num-fn(dump(json.loads(s)))
                        counts['rendered']+=fn(sample['brief'])
                if mode=='local':
                    a,b,c=[store[k] for k in ('old','local','wide')]
                    text=lambda d:no_overhead(d['evidence'])
                    matches.append(dict(id=qid,eq=text(a)==text(b),eqwide=text(b)==text(c),
                          same_results=canonical(a['raw'])==canonical(b['raw']),full_fields=[v in c['brief'] for v in task['need']]))
    totals={k:sum(r[k] for r in matches) for k in ('eq','eqwide','same_results')}
    print(totals, {k:dict(v['qwen']) for k,v in by.items()})
    save(BASE/'experiments/details.json',dict(totals=totals,rows=matches,tokens=by))
if __name__=='__main__':main()
