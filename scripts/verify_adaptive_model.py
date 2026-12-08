"""Local real-engine document smoke; 120 short synthetic page records, not 120 dense pages."""
import json,pathlib,sys,tempfile,threading
app=pathlib.Path(sys.argv[1]);model=sys.argv[2];out=pathlib.Path(sys.argv[3]);out.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(app/'Contents/Resources/backend'))
from core import Store
from documents import analyse,brief
with tempfile.TemporaryDirectory(prefix='inij-adaptive-real-') as tmp:
 store=Store(pathlib.Path(tmp))
 try:
  s={**store.data['settings'],'model':model,'contextLimit':8192,'temperature':0,'toolsEnabled':False,'mode':'offline','provider':'local'}
  text='Write exactly three short bullets: deadline, budget, main risk. Combine duplicates. Do not list pages.\n[Файл: synthetic-120-pages.txt]\n'+'\n'.join(f'[Page {n}] Synthetic project: deadline March 2027; budget 20 million; main risk: delayed equipment deliveries.' for n in range(1,121))+'\n[Конец файла]'
  job={'stop':threading.Event()}
  task,notes,count=analyse(store,job,s,text,out)
  answer=brief(store,job,s,task,notes,out)
  assert answer.count('March 2027')==1,answer
  assert answer.lower().count('20 million')==1,answer
  assert 'delayed equipment deliveries' in answer.lower(),answer
  assert answer.strip() and json.loads((out/'coverage.json').read_text())['briefComplete']
  assert store.usage['networkRequests']==0
  print(json.dumps({'status':'passed','model':model,'pageRecords':120,'characters':len(text),'parts':count,'brief':answer,'networkRequests':store.usage['networkRequests'],'scope':'real Qwen3 0.6B; 120 short synthetic records, not dense pages or Qwen4'},ensure_ascii=False))
 finally:store.local.close()
