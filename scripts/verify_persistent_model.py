"""Actual GGUF checkpoint + explicit stop + Store restart + compaction + resume.
Forced tool selection is intentional; model generates actual tool arguments and summary.
Long 40/128-round behavior is covered separately by deterministic regression fixtures.
"""
import json,pathlib,sys,tempfile,time
from unittest.mock import patch
app=pathlib.Path(sys.argv[1]);model=str(pathlib.Path(sys.argv[2]).resolve())
sys.path.insert(0,str(app/'Contents/Resources/backend'))
from core import Store
from engines import LlamaAdapter
import persistent_tasks as tasks
original=LlamaAdapter.request
rounds=[];summaries=[]
def forced(self,settings,messages,tools):
 path,body=original(self,settings,messages,tools)
 if '_maxOutputTokens' in settings:
  summaries.append(len(messages));body['max_tokens']=384
 else:
  if tools:body['tool_choice']={'type':'function','function':{'name':'list_files'}} if len(rounds)<1 else 'none'
  body['max_tokens']=192;rounds.append(len(messages))
 return path,body

def wait(store,jid):
 deadline=time.monotonic()+240
 while store.jobs[jid]['status'] in ('running','queued') and time.monotonic()<deadline:time.sleep(.1)
 assert store.jobs[jid]['status'] not in ('running','queued'),store.jobs[jid]

with tempfile.TemporaryDirectory(prefix='inij-persistent-real-') as root:
 store=Store(root)
 try:
  store.update_settings({'provider':'local','model':model,'toolsEnabled':True,'contextLimit':8192,'temperature':0})
  p=store.data['projects'][0];c=p['chats'][0]
  pathlib.Path(p['workspace'],'verified.txt').write_text('durable evidence: SOURCE-741')
  execute=store.execute;effects=[]
  def stop_after_one(j,name,args,s):
   result=execute(j,name,args,s);effects.append(name)
   if len(effects)==1:j['stop'].set()
   return result
  with patch.object(LlamaAdapter,'request',forced),patch.object(store,'execute',side_effect=stop_after_one):
   jid=store.start(p['id'],c['id'],'List current project files, then state the filename. /no_think')
   wait(store,jid)
  assert store.jobs[jid]['status']=='stopped',store.jobs[jid]
  old=tasks.load(store.journal,jid);assert old['count']==1 and old['rounds']==1,old
  store.local.close()
  store=Store(root)
  assert tasks.load(store.journal,jid)['status']=='stopped'
  # Resume must apply current permissions, not silently restore the old tools setting.
  store.update_settings({'toolsEnabled':False})
  with patch.object(LlamaAdapter,'request',forced),patch.object(tasks,'CYCLE_ROUNDS',1),patch.object(store,'execute',wraps=store.execute) as resumed_execute:
   store.resume_task(jid);wait(store,jid)
   assert store.jobs[jid]['status']=='done',store.jobs[jid]
   assert resumed_execute.call_count==0,'Completed tool replayed'
  state=tasks.load(store.journal,jid)
  assert state['cycle']>=2 and state['summary'].strip(),state
  assert summaries,'No actual model compaction'
  chat=store.chat(p['id'],c['id'])
  assert sum(m['role']=='user' for m in chat['messages'])==1
  reply=chat['messages'][-1]['content'].strip()
  assert 'verified.txt' in reply and '<tool_call>' not in reply,reply
  print(json.dumps({'status':'passed','model':model,'modelRounds':len(rounds),'summaryCalls':len(summaries),
    'journalStatus':state['status'],'toolCalls':state['count'],'cycle':state['cycle'],'replayedTools':0,'resumeToolsEnabled':False,
    'reply':chat['messages'][-1]['content'],'scope':'real Qwen3 inference; forced selection; 1-round cycle for smoke, production cycle16; actual stop and Store restart, not physical app crash'},ensure_ascii=False))
 finally:store.stop();store.local.close()
