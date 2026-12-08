"""Real retained GGUF -> streamed tool -> journal -> execution -> final response."""
import json,pathlib,sys,tempfile,time
from unittest.mock import patch
app=pathlib.Path(sys.argv[1]);model=str(pathlib.Path(sys.argv[2]).resolve())
sys.path.insert(0,str(app/'Contents/Resources/backend'))
from core import Store
from engines import LlamaAdapter
original=LlamaAdapter.request
rounds=[]
def forced(self,settings,messages,tools):
 path,body=original(self,settings,messages,tools)
 body['tool_choice']={'type':'function','function':{'name':'list_files'}} if not rounds else 'none'
 body['max_tokens']=128;rounds.append(len(messages))
 return path,body
with tempfile.TemporaryDirectory(prefix='inij-harness-real-') as root:
 store=Store(root)
 try:
  store.update_settings({'provider':'local','model':model,'toolsEnabled':True,'contextLimit':8192,'temperature':0})
  p=store.data['projects'][0];c=p['chats'][0]
  pathlib.Path(p['workspace'],'verified.txt').write_text('real tool fixture')
  with patch.object(LlamaAdapter,'request',forced):
   jid=store.start(p['id'],c['id'],'List current project files, then state the filename. /no_think')
   deadline=time.monotonic()+180
   while store.jobs[jid]['status'] in ('running','queued') and time.monotonic()<deadline:time.sleep(.1)
   assert store.jobs[jid]['status']=='done',store.jobs[jid]
  result=next(m for m in c['messages'] if m.get('role')=='tool' and m.get('name')=='list_files')
  assert 'verified.txt' in result['content'],result
  with store.journal.connect() as db:
   assert db.execute('SELECT status FROM calls WHERE job=?',(jid,)).fetchone()[0]=='completed'
   assert db.execute('SELECT status FROM jobs WHERE id=?',(jid,)).fetchone()[0]=='done'
  assert c['messages'][-1]['content'].strip()
  print(json.dumps({'status':'passed','model':model,'rounds':len(rounds),'tool':'list_files','journal':'completed','reply':c['messages'][-1]['content'],'scope':'forced tool selection, actual streamed Qwen3 tool arguments and execution; not Qwen4'},ensure_ascii=False))
 finally:store.stop();store.local.close()
