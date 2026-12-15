"""Offline error decomposition. Derive source requirements from full synthetic records after retrieval.
Never imported by the planner, model runner or retrieval workers. Cannot affect the prompts.
"""
import json
from collections import Counter
from bench import BASE,save
from taskset import norm

def source_map():
    corpus=json.loads((BASE/'run/rev46/benchmarks/session_cases.json').read_text())
    topics={t['id']:t for t in corpus['topics']}
    targets=json.loads((BASE/'data/tasks.json').read_text())
    lookup={}
    for q in targets:
        if q['panel']!='base':continue
        item=topics[q['topic']]
        materials={'memory_search': [item['subject'],item['summary']],
                   'session_search':[item['request'],item['reply'],item['change']]}
        sources=set()
        for v in q['gold']:
            matches=[k for k,turns in materials.items() if any(norm(v) in norm(x) for x in turns)]
            assert len(matches)==1,(q['id'],v,matches)
            sources.add(matches[0])
        lookup[q['id']]=sorted(sources)
    assert Counter(tuple(s) for s in lookup.values())=={():14,('memory_search',):12,('session_search',):57,
                                                       ('memory_search','session_search'):13}
    save(BASE/'experiments/source-check.json',lookup)
    print('verified sources',len(lookup))

def diagnose(row,want):
    used=set(row['tools'])
    if not want:return 'abstain' if row['verified'] else 'wrong_negative'
    if not row['plan_ok']:
        assert not used and not row['complete']
        return 'invalid'
    if not set(want).issubset(used):
        assert not row['complete'],row['id']
        return 'source'
    if not row['complete']:return 'retrieval'
    if not row['substance']:return 'answer'
    if not row['verified']:return 'padding'
    return 'pass'

def analyze(rows):
    req=json.loads((BASE/'experiments/source-check.json').read_text())
    out={}
    for r in rows:
        if r['method'] not in ('plan45','planwide','planbrief'):continue
        r['sources_needed']=req[r['id']]
        r['diagnosis']=diagnose(r,req[r['id']])
        c=out.setdefault(r['method'],Counter())
        c[r['diagnosis']]+=1
    for c in out.values():
        assert sum(c.values())==96 and c['abstain']+c['wrong_negative']==14
    assert len(out)==3
    return out
if __name__=='__main__':source_map()
