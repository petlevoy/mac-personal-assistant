import json,pathlib,subprocess,sys,tempfile,threading,unittest,time
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'backend'))
import persistent_tasks as tasks
from core import Store,context_size

class PersistentTaskTests(unittest.TestCase):
 def setup_store(self,root,limit=8192):
  st=Store(root);p=st.data['projects'][0];c=p['chats'][0]
  st.data['settings'].update(model='fixture',provider='openai',baseURL='http://127.0.0.1:12345',contextLimit=limit)
  j={'id':'task','projectID':p['id'],'chatID':c['id'],'stop':threading.Event(),'compact':False,'error':'','status':'running'}
  st.jobs[j['id']]=j
  messages=[{'role':'system','content':'Follow the task; sources only.'},{'role':'user','content':'ORIGINAL: collect all 40 records. Preserve SOURCE-A. Do not send emails.'}]
  c['messages'].append(messages[-1].copy());st.save()
  return st,p,c,j,messages
 def test_forty_tool_rounds_cross_two_cycles_and_keep_objective(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);n=[0];summaries=[0]
   def model(s,msg,stop,append,tools=True):
    if tools is False:summaries[0]+=1;return 'SOURCE-A; completed prior reads; next collect remaining records. No email.',[]
    self.assertIn('ORIGINAL:',json.dumps(msg));self.assertIn('Do not send emails',json.dumps(msg))
    if n[0]==40:append('All 40 records collected.');return 'All 40 records collected.',[]
    n[0]+=1;return '',[{'id':'provider-reuses-id','function':{'name':'read_file','arguments':json.dumps({'path':str(n[0])+'.txt'})}}]
   with patch.object(st,'stream_model',side_effect=model),patch.object(st,'execute',return_value={'text':'SOURCE-A verified record'}) as execute:
    st.run('task',st.data['settings'],m)
   self.assertEqual(j['status'],'done');self.assertEqual(execute.call_count,40);self.assertEqual(n[0],40)
   state=tasks.load(st.journal,'task');self.assertEqual(state['rounds'],41);self.assertGreaterEqual(state['cycle'],3)
   self.assertEqual(state['count'],40);self.assertGreaterEqual(summaries[0],2)
   evidence=pathlib.Path(p['workspace'],'.inij-tasks/task/transcript.json')
   self.assertEqual(sum(x['role']=='tool' for x in json.loads(evidence.read_text())),40)
 def test_context_pressure_compacts_before_full_and_no_tool_chains_break(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root,4096);n=[0];sizes=[]
   def model(s,msg,stop,append,tools=True):
    sizes.append(context_size(msg,s));self.assertLessEqual(sizes[-1],4096-512)
    if tools is False:return 'SOURCE-A. All prior results stored; continue remaining records.',[]
    pending=set()
    for x in msg:
     for call in x.get('tool_calls',[]):pending.add(call['id'])
     if x['role']=='tool':pending.remove(x['tool_call_id'])
    self.assertFalse(pending)
    n[0]+=1
    if n[0]>8:append('done');return 'done',[]
    return '',[{'id':str(n[0]),'function':{'name':'read_file','arguments':json.dumps({'path':str(n[0])})}}]
   with patch.object(st,'stream_model',side_effect=model),patch.object(st,'execute',return_value={'text':'evidence '*450}):st.run('task',st.data['settings'],m)
   self.assertEqual(j['status'],'done',j['error']);self.assertGreater(tasks.load(st.journal,'task')['cycle'],1)
 def test_completed_side_effect_not_repeated_across_cycles(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);n=[0]
   def model(s,msg,stop,append,tools=True):
    if tools is False:return 'Continue. File has been written.',[]
    n[0]+=1
    if n[0]>18:return 'done',[]
    name='write_file' if n[0] in (1,18) else 'read_file'
    args={'path':'result.txt','text':'only once'} if name=='write_file' else {'path':str(n[0])}
    return '',[{'id':str(n[0]),'function':{'name':name,'arguments':json.dumps(args)}}]
   effects=[]
   def execute(j,name,args,s):effects.append(name);return {'written':args['path']} if name=='write_file' else {'text':'ok'}
   with patch.object(st,'stream_model',side_effect=model),patch.object(st,'execute',side_effect=execute):st.run('task',st.data['settings'],m)
   self.assertEqual(j['status'],'done');self.assertEqual(effects.count('write_file'),1)
 def crash_fixture(self,root,complete=True):
  code='''import sys,pathlib,threading,json,os
sys.path.insert(0,sys.argv[1])
from core import Store
st=Store(sys.argv[2]);p=st.data['projects'][0];c=p['chats'][0]
st.data['settings'].update(model='fixture',provider='openai',baseURL='http://127.0.0.1:12345',contextLimit=8192)
st.data['permissions']['all']=True
msg=[{'role':'system','content':'rules'},{'role':'user','content':'ORIGINAL create result.txt once and report'}]
c['messages'].append(msg[-1]);st.save()
j={'id':'task','projectID':p['id'],'chatID':c['id'],'stop':threading.Event(),'compact':False,'error':'','status':'running'};st.jobs['task']=j
st.stream_model=lambda *a:('',[{'id':'one','function':{'name':'write_file','arguments':json.dumps({'path':'result.txt','text':'effect'})}}])
finish=st.journal.finish
def crash(*a):
 if sys.argv[3]=='complete':finish(*a)
 os._exit(73)
st.journal.finish=crash
st.run('task',st.data['settings'],msg)
'''
  result=subprocess.run([sys.executable,'-c',code,str(pathlib.Path(__file__).resolve().parents[1]/'backend'),root,'complete' if complete else 'uncertain'],capture_output=True,text=True)
  self.assertEqual(result.returncode,73,result.stderr)
 def test_real_process_crash_after_effect_and_commit_resumes_without_replay(self):
  with tempfile.TemporaryDirectory() as root:
   self.crash_fixture(root)
   st=Store(root);state=tasks.load(st.journal,'task');self.assertEqual(state['status'],'interrupted')
   self.assertEqual(pathlib.Path(st.project(state['projectID'])['workspace'],'result.txt').read_text(),'effect')
   observed=[]
   def model(s,msg,stop,append,*args):
    observed.extend(msg);append('Recovered completed write');return 'Recovered completed write',[]
   with patch.object(st,'stream_model',side_effect=model),patch.object(st,'execute') as execute:
    st.resume_task('task');st.worker.join(10)
   execute.assert_not_called();self.assertEqual(tasks.load(st.journal,'task')['status'],'done')
   self.assertIn('ORIGINAL',json.dumps(observed));self.assertTrue(any(x.get('role')=='tool' and 'written' in x['content'] for x in observed))
 def test_real_crash_before_commit_never_replays_uncertain_action(self):
  with tempfile.TemporaryDirectory() as root:
   self.crash_fixture(root,False);st=Store(root);seen=[]
   def model(s,msg,stop,append,*a):seen.extend(msg);return 'Effect needs inspection',[]
   with patch.object(st,'stream_model',side_effect=model),patch.object(st,'execute') as execute:
    st.resume_task('task');st.worker.join(10)
   execute.assert_not_called();self.assertIn('неизвестен',json.dumps(seen,ensure_ascii=False))
 def test_explicit_stop_stays_stopped_after_restart_then_button_resumes(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root)
   def model(s,msg,stop,append,*a):stop.set();raise InterruptedError()
   with patch.object(st,'stream_model',side_effect=model):st.run('task',st.data['settings'],m)
   self.assertEqual(j['status'],'stopped');again=Store(root)
   self.assertEqual(tasks.load(again.journal,'task')['status'],'stopped');self.assertIsNone(again.worker)
   with patch.object(again,'stream_model',return_value=('resumed',[])):
    again.resume_task('task');again.worker.join(10)
   self.assertEqual(tasks.load(again.journal,'task')['status'],'done')
 def test_global_round_budget_not_reset_on_cycle_or_resume(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);n=[0]
   def model(s,msg,stop,append,tools=True):
    if tools is False:return 'Continue source checks',[]
    n[0]+=1;return '',[{'id':str(n[0]),'function':{'name':'read_file','arguments':json.dumps({'path':str(n[0])})}}]
   with patch.object(st,'stream_model',side_effect=model),patch.object(st,'execute',return_value={'text':'ok'}):st.run('task',st.data['settings'],m)
   self.assertEqual(j['status'],'paused');self.assertEqual(n[0],128)
   with self.assertRaisesRegex(ValueError,'бюджет'):st.resume_task('task')
 def test_cannot_fit_objective_pauses_without_truncating_it(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root,4096);m[-1]['content']='x'*40000
   with patch.object(st,'stream_model') as model:st.run('task',st.data['settings'],m)
   self.assertEqual(j['status'],'paused');model.assert_not_called()
   self.assertEqual(tasks.load(st.journal,'task')['objective'],'x'*40000)
 def test_snapshot_does_not_expose_internal_checkpoint_payload(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);j['_task']={'messages':['secret enormous state']}
   snap=st.snapshot();self.assertNotIn('_task',snap['jobs'][0])
 def test_no_concurrent_resume_and_no_completed_resume(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);st.create_task(j,m)
   with self.assertRaisesRegex(ValueError,'выполняется'):st.resume_task('task')
   j['status']='done';state=tasks.load(st.journal,'task');tasks.save(st.journal,state,'done')
   with self.assertRaisesRegex(ValueError,'завершена'):st.resume_task('task')

 def test_truncated_summary_is_marked_and_continuation_keeps_original(self):
  from documents import GenerationLimit
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);n=[0]
   def model(s,msg,stop,append,tools=True):
    if tools is False:raise GenerationLimit('SOURCE-A: partial verified progress')
    n[0]+=1
    if n[0]>2:
     self.assertIn('Сводка неполная',json.dumps(msg,ensure_ascii=False));return 'done',[]
    return '',[{'id':str(n[0]),'function':{'name':'read_file','arguments':json.dumps({'path':str(n[0])})}}]
   with patch.object(tasks,'CYCLE_ROUNDS',2),patch.object(st,'stream_model',side_effect=model),patch.object(st,'execute',return_value={'text':'ok'}):st.run('task',st.data['settings'],m)
   self.assertEqual(j['status'],'done');self.assertIn('ORIGINAL',tasks.load(st.journal,'task')['objective'])
 def test_preprocessing_of_queued_prompt_survives_initial_checkpoint(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);st.create_task(j,m)
   m[-1]['content']+=' VISION_RESULT_741'
   def model(s,msg,*args):self.assertIn('VISION_RESULT_741',json.dumps(msg));return 'done',[]
   with patch.object(st,'stream_model',side_effect=model):st.run('task',st.data['settings'],m)
   self.assertEqual(j['status'],'done');state=tasks.load(st.journal,'task')
   self.assertIn('VISION_RESULT_741',state['original'][0]['content']);self.assertNotIn('VISION_RESULT_741',state['objective'])

 def test_preprocessing_failure_leaves_visible_resumable_checkpoint(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);st.create_task(j,m)
   with patch('vision.analyze_attachments',side_effect=ValueError('vision unavailable')):st.run('task',st.data['settings'],m)
   state=tasks.load(st.journal,'task');self.assertEqual(state['status'],'failed')
   self.assertEqual(state['error'],'vision unavailable');self.assertTrue(tasks.summaries(st.journal)[0]['resumable'])

 def test_resume_replaces_cancelled_queue_entry_instead_of_duplicating_it(self):
  from unittest.mock import Mock
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);st.create_task(j,m)
   j['status']='stopped';tasks.save(st.journal,tasks.load(st.journal,'task'),'stopped')
   st.queue=['other','task'];st.queued_inputs['task']=(st.data['settings'],m)
   st.worker=Mock();st.worker.is_alive.return_value=True
   st.resume_task('task');self.assertEqual(st.queue,['other','task'])
   self.assertEqual(st.jobs['task']['status'],'queued')

 def test_resume_cannot_reload_llm_while_direct_image_is_active_in_other_chat(self):
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);st.create_task(j,m)
   j['status']='stopped';tasks.save(st.journal,tasks.load(st.journal,'task'),'stopped')
   st.jobs['image']={'id':'image','chatID':'other','status':'running','directImage':True}
   with self.assertRaisesRegex(ValueError,'выполняется'):st.resume_task('task')
   self.assertEqual(st.queue,[])

 def test_compacted_context_ends_with_continuation_not_assistant_prefill(self):
  from harness import Guard
  with tempfile.TemporaryDirectory() as root:
   st,p,c,j,m=self.setup_store(root);state=st.create_task(j,m)
   with patch.object(st,'stream_model',return_value=('SOURCE-A checked; continue next source',[])):
    st.compact_task(j,st.data['settings'],state,m,Guard())
   self.assertEqual(m[-1]['role'],'user');self.assertIn('Продолжай',m[-1]['content'])
   self.assertEqual(sum(x['role']=='user' for x in c['messages']),1)
   self.assertEqual(state['original'][0]['content'],c['messages'][0]['content'])

if __name__=='__main__':unittest.main()
