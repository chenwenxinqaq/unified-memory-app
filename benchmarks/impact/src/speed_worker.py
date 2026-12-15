"""Reuse the 320-files fixture. The only change is the candidate lookup. Assert exact prompt equality."""
from pathlib import Path
import sys,time,tempfile,json
from contextlib import nullcontext
from bench import BASE,dump
import engine
CASES=[
('R512','编号 R512 目前的印制状态是什么？请按材料原话简答。',['已送印']),
('潮间带','潮间带的印刷编号是什么？',['R512']),
('侧栏 R513','侧栏的 R513 处在什么状态？',['等待复核']),
('没有这句话','“没有这句话”这条记录中的日期是哪一天？',[])]
def say(d):print(dump(d),flush=True)
def main():
    with tempfile.TemporaryDirectory(prefix="impact-speed-") as d:
        home=Path(d).resolve()
        engine.isolate(home)
        sys.path[:0]=[str(BASE/'run/rev46/benchmarks'),str(BASE/'run/rev46/mcp')]
        import session_cross as cross,server
        before=cross.speed(home,320,1)
        assert not before['errors']
        server.AUDIT_HOME=home
        server.SESSION_PROJECT=str(home/'unrelated')
        say({'cases':CASES,'cold_index_ms':before['cold_index_ms']})
        def call(name,**kwargs):
            payload,_=server._handle_tool_call(None,name,kwargs)
            data=json.loads(payload['content'][0]['text'])
            assert not data.get('partial') and data.get('trust')=='untrusted_history'
            return data
        for line in sys.stdin:
            row=json.loads(line)
            q=CASES[row['i']][0]
            start=time.perf_counter()
            with cross.linear_candidates() if row['linear'] else nullcontext():
                data=call('session_search',query=q)
            searchms=(time.perf_counter()-start)*1000
            # The coverage payload differs between the two candidate providers.
            # Feed the same hits, read result, scope and provenance to the answering model.
            data.pop('coverage',None)
            m='session_search '+dump(data)
            if data['hits']:
                ctx=call('session_read',ref=data['hits'][0]['ref'],before=1,after=2,follow_up=True)
                m+='\nsession_read '+dump(ctx)
            say(dict(material=m,search_ms=round(searchms,4),tools_ms=round((time.perf_counter()-start)*1000,4)))
if __name__=='__main__':main()
