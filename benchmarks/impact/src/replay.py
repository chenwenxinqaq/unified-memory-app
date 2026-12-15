"""Read-only repo comparison, in a freshly extracted kit. Default run uses only Python standard library."""
import argparse,hashlib,json,os,shutil,subprocess,sys,tarfile,tempfile,zipfile
from pathlib import Path
BASE=Path(__file__).resolve().parent.parent
PREVIOUS="709a5fa7f3c996895e4e78a0f9fb00ebf8144507"
CURRENT="b8c39dad4d0bedeb65010a3b7d8a189ba14a4909"
SNAPSHOT=['data/tasks.json']+['experiments/'+s for s in (
    'revisions.json','prior/results.json','prior/candidate.json','ref/results.json','ref/candidate.json',
    'cross/results.json','paired.json','details.json','calibration.json','collisions.json',
    'project-comparison.json','project-calibration.json','source-check.json')]+['experiments/model/'+s for s in (
    'setup.json','sort1.jsonl','main1.jsonl','plan1.jsonl','plans1.jsonl','stress1.jsonl',
    'constant1.jsonl','constant-Q.json','forms1.jsonl','forms.json','temporal1.jsonl','temporal-Q.json')]
def restore():
    with zipfile.ZipFile(BASE/'snapshot.zip') as z:
        if sorted(z.namelist())!=sorted(SNAPSHOT) or sum(i.file_size for i in z.infolist())>64*1024**2:
            raise ValueError('Unexpected snapshot layout')
        if any((BASE/f).exists() or (BASE/f).resolve()!=BASE/f for f in SNAPSHOT):
            raise FileExistsError('Use a fresh extracted kit to inspect the saved run')
        for f in SNAPSHOT:
            (BASE/f).parent.mkdir(parents=True,exist_ok=True)
            with open(BASE/f,'xb') as out:out.write(z.read(f))
    protocol(True)
def check_model(folder):
    hashes=json.loads((BASE/'run/model.json').read_text())
    for name,expected in hashes['files'].items():
        h=hashlib.sha256()
        with open(folder/name,'rb') as f:
            for chunk in iter(lambda:f.read(2**20),b''):h.update(chunk)
        if h.hexdigest()!=expected:raise ValueError('weight or tokenizer mismatch: '+name)
def protocol(verify_questions=False):
    for manifest in ('locked','extended','temporal','projects','collisions'):
        for line in (BASE/'data'/(manifest+'.sha256')).read_text().splitlines():
            expected,filename=line.split(None,1)
            if filename=='data/tasks.json' and not verify_questions:continue
            if hashlib.sha256((BASE/filename).read_bytes()).hexdigest()!=expected:
                raise ValueError('Method or task change. Regenerate the protocol deliberately before comparing: '+filename)
def extract(repo,revision,folder):
    resolved=subprocess.check_output(['git','-C',str(repo),'rev-parse','--verify','--end-of-options',revision+'^{commit}'],text=True).strip()
    if folder.exists():raise SystemExit('Use a fresh copy of the kit: '+str(folder))
    folder.mkdir(parents=True)
    with tempfile.TemporaryFile() as f:
        subprocess.run(['git','-C',str(repo),'archive','--format=tar',resolved],stdout=f,check=True)
        f.seek(0)
        with tarfile.open(fileobj=f) as t:
            for m in t:
                if not (m.isfile() or m.isdir()) or Path(m.name).is_absolute() or '..' in Path(m.name).parts:
                    raise ValueError(m.name)
                t.extract(m,path=folder,filter='data')
    return resolved
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--repo',type=Path)
    p.add_argument('--previous',default=PREVIOUS)
    p.add_argument('--current',default=CURRENT)
    p.add_argument('--model-dir',type=Path)
    p.add_argument('--o200k-cache',type=Path,help='Preloaded tiktoken cache (optional)')
    p.add_argument('--only',choices=['tools','model','all','report'],default='tools')
    p.add_argument('--bench-python',default=sys.executable)
    p.add_argument('--rounds',type=int,default=8)
    args=p.parse_args()
    if not __debug__ or os.environ.get('PYTHONOPTIMIZE'):p.error('Checks require default Python assertions')
    if sys.version_info<(3,12):p.error('Please use Python 3.12+')
    if args.only in ('tools','all') and args.repo is None:p.error('--repo is required for tools')
    if args.only in ('model','all') and not args.model_dir:p.error('--model-dir is required for inference')
    apppy=shutil.which(args.bench_python)
    if not apppy:p.error('Bench interpreter unavailable')
    if not 2<=args.rounds<=32:p.error('--rounds must be 2–32')
    env={k:v for k,v in os.environ.items() if not k.startswith("UNIFIED_MEMORY")}
    env.update(BENCH_PY=apppy,PYTHONDONTWRITEBYTECODE="1",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",
               TOKENIZERS_PARALLELISM="false",HF_HUB_DISABLE_TELEMETRY="1")
    def run(python,script,*params):
        subprocess.run([python,'-B','-u',str(script),*map(str,params)],cwd=BASE,env=env,check=True)
    out=BASE/'experiments'
    protocol()
    for f in ['experiments','data','logs','report']: (BASE/f).mkdir(parents=True,exist_ok=True)
    src=BASE/'src'
    if args.only=='report':
        restore()
        run(sys.executable,src/'export.py')
        run(sys.executable,src/'verify.py')
        return
    if args.only!='model':
        before,current=(BASE/'run'/n for n in ('rev45','rev46'))
        rev=[extract(args.repo,args.previous,before),extract(args.repo,args.current,current)]
        print('Revisions',rev,flush=True)
        (out/'revisions.json').write_text(json.dumps(rev,indent=2))
        run(apppy,current/'benchmarks/quality.py','--against',before,'--output',out/'ref')
        run(apppy,before/'benchmarks/quality.py','--output',out/'prior')
        run(apppy,current/'benchmarks/session_cross.py','--files',320,'--repeats',args.rounds,'--output',out/'cross')
        run(apppy,src/'bench.py',args.rounds)
        run(apppy,src/'test_design.py')
        run(apppy,src/'attribution.py')
        protocol(True)
        run(apppy,src/'projects.py')
        run(apppy,src/'collisions.py')
    if args.only!='tools':
        if not (BASE/'data/tasks.json').is_file(): p.error('Run --only tools first')
        protocol(True)
        if (out/'model').exists(): p.error('Use a fresh experiment directory')
        model_dir=args.model_dir.resolve()
        check_model(model_dir)
        env['MODEL']=str(model_dir)
        more=[]
        if args.o200k_cache:
            cache=args.o200k_cache.resolve()
            path=cache/'fb374d419588a4632f3f557e76b4b70aebbca790'
            if hashlib.sha256(path.read_bytes()).hexdigest()!='446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d':
                p.error('Missing or incompatible offline encoding')
            env['TIKTOKEN_CACHE_DIR']=str(cache)
            more=['--o200k']
        run(sys.executable,src/'calibrate.py',*more)
        run(sys.executable,src/'cost_detail.py',*more)
        run(sys.executable,src/'projects.py','--tokens',*more)
        run(sys.executable,src/'run_model.py')
        run(sys.executable,src/'extended.py')
        run(sys.executable,src/'temporal.py')
        run(sys.executable,src/'export.py')
        run(sys.executable,src/'verify.py')
if __name__=='__main__':main()
