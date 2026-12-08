import json,pathlib,sys,tempfile,threading,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'backend'))
from harness import Journal,Guard,HarnessLimit,fit_context,validate_call,runtime_profile
from core import Store,TOOLS
from local_models import LocalModels,model_load_error

class HarnessTests(unittest.TestCase):
 def test_schema_rejects_missing_extra_and_bool_integer(self):
  for args in ({},{'path':'a','surprise':'execute'},{'path':'a','offset':True},{'path':3}):
   with self.assertRaises(ValueError):validate_call('read_file',args,TOOLS)
  with self.assertRaises(ValueError):validate_call('fake',{},TOOLS)
  validate_call('read_file',{'path':'a','offset':3},TOOLS)
 def test_nested_schema(self):
  with self.assertRaises(ValueError):validate_call('create_document',{'template':'x','output':'y','values':{'a':False}},TOOLS)
 def test_repeat_and_total_limit(self):
  guard=Guard(max_calls=5,max_repeats=2)
  guard.check('read',{'x':1});guard.check('read',{'x':1})
  with self.assertRaises(HarnessLimit):guard.check('read',{'x':1})
  guard=Guard(max_calls=2)
  guard.check('a',{});guard.check('b',{})
  with self.assertRaises(HarnessLimit):guard.check('c',{})
 def test_context_drops_only_complete_old_turn(self):
  messages=[{'role':'system','content':'rules'},{'role':'user','content':'old'*1000},{'role':'assistant','tool_calls':[{'id':'one'}]},{'role':'tool','tool_call_id':'one','content':'done'},{'role':'user','content':'new'},{'role':'assistant','tool_calls':[{'id':'two'}]},{'role':'tool','tool_call_id':'two','content':'value'}]
  fit,n=fit_context(messages,800,lambda x:len(json.dumps(x,ensure_ascii=False)))
  self.assertGreater(n,0);self.assertEqual(fit[-3:],messages[-3:]);self.assertEqual(len(messages),7)
  self.assertNotIn('one',json.dumps(fit));self.assertIn('исключена',fit[0]['content']);self.assertEqual(sum(m['role']=='system' for m in fit),1)
 def test_current_task_cannot_be_silently_truncated(self):
  with self.assertRaises(HarnessLimit):fit_context([{'role':'system','content':'rules'},{'role':'user','content':'x'*1000}],10,lambda x:len(json.dumps(x,ensure_ascii=False)))
 def test_journal_crash_does_not_replay(self):
  with tempfile.TemporaryDirectory() as root:
   journal=Journal(root);j={'id':'j','projectID':'p','chatID':'c'};journal.job(j,'running')
   journal.begin('j','one','write_file',{'text':'secret source'})
   journal.begin('j','two','read_file',{'path':'p'});journal.finish('j','two',{'text':'checked'})
   after=Journal(root).recoveries('c')[0]
   self.assertEqual(after['status'],'interrupted');self.assertEqual(after['calls'][0]['status'],'uncertain')
   self.assertEqual(after['calls'][1]['status'],'completed');self.assertNotIn('secret source',json.dumps(after))
   with self.assertRaises(Exception):journal.begin('j','one','write_file',{})
 def test_runtime_profile_bounds_and_no_forced_gpu_default(self):
  self.assertIsNone(runtime_profile()['gpuLayers']);self.assertEqual(runtime_profile()['ubatch'],64)
  for x in ({'batch':False},{'batch':1,'ubatch':2},{'gpuLayers':-1},{'arbitraryFlag':'x'}):
   with self.assertRaises(ValueError):runtime_profile(x)
 def test_failed_runtime_drops_ready(self):
  with tempfile.TemporaryDirectory() as root:
   engine=LocalModels(root);engine.state={'status':'ready','path':'x'};engine.fail('Compute error')
   self.assertEqual(engine.state['status'],'error');self.assertFalse(engine.state['generationVerified'])
  self.assertIn('память',model_load_error('Insufficient Memory (kIOGPUCommandBufferCallbackErrorOutOfMemory)'))
 def test_end_to_end_invalid_tool_never_executes(self):
  with tempfile.TemporaryDirectory() as root:
   store=Store(root);p=store.data['projects'][0];c=p['chats'][0]
   job={'id':'j','projectID':p['id'],'chatID':c['id'],'stop':threading.Event(),'compact':False,'error':'','status':'running'};store.jobs['j']=job
   calls=[{'id':'one','function':{'name':'write_file','arguments':'{"path":"x"}'}}]
   with patch.object(store,'stream_model',side_effect=[('',calls),('Missing text',[])]),patch.object(store,'execute') as execute:
    store.run('j',{**store.data['settings'],'contextLimit':8192},[{'role':'system','content':'s'},{'role':'user','content':'go'}])
    execute.assert_not_called();self.assertEqual(job['status'],'done');self.assertIn('missing text',c['messages'][1]['content'])
 def test_end_to_end_repeat_stops_before_fourth_effect(self):
  with tempfile.TemporaryDirectory() as root:
   store=Store(root);p=store.data['projects'][0];c=p['chats'][0]
   job={'id':'j','projectID':p['id'],'chatID':c['id'],'stop':threading.Event(),'compact':False,'error':'','status':'running'};store.jobs['j']=job
   count=iter(range(20))
   def model(*args):return '',[{'id':str(next(count)),'function':{'name':'list_files','arguments':'{}'}}]
   with patch.object(store,'stream_model',side_effect=model),patch.object(store,'execute',return_value=[]) as execute:
    store.run('j',{**store.data['settings'],'contextLimit':8192},[{'role':'system','content':'s'},{'role':'user','content':'go'}])
    self.assertEqual(execute.call_count,3);self.assertEqual(job['status'],'failed');self.assertIn('повтор',job['error'])
 def test_paginated_tool_result_and_schema_gate(self):
  with tempfile.TemporaryDirectory() as root:
   store=Store(root);p=store.data['projects'][0];pathlib.Path(p['workspace'],'a.txt').write_text('abcdef')
   j={'id':'j','projectID':p['id']}
   result=store.execute(j,'read_file',{'path':'a.txt','offset':2,'limit':2},store.data['settings'])
   self.assertEqual(result['text'],'cd');self.assertEqual(result['nextOffset'],4)
   with self.assertRaises(ValueError):store.execute(j,'write_file',{'path':'a','text':4},store.data['settings'])

 def test_uncertain_action_requires_one_time_approval_even_with_global_permission(self):
  with tempfile.TemporaryDirectory() as root:
   store=Store(root);p=store.data['projects'][0];c=p['chats'][0];store.data['permissions']['all']=True
   old={'id':'old','projectID':p['id'],'chatID':c['id']};store.journal.job(old,'running')
   args={'path':'x','text':'y'};store.journal.begin('old','one','write_file',args);store.journal=Journal(root)
   job={'id':'j','projectID':p['id'],'chatID':c['id'],'stop':threading.Event(),'compact':False,'error':'','status':'running'};store.jobs['j']=job
   calls=[{'id':'two','function':{'name':'write_file','arguments':json.dumps(args)}}]
   with patch.object(store,'stream_model',return_value=('',calls)),patch.object(store,'execute') as execute,patch.object(store,'await_action',return_value={'approved':False}) as approval:
    store.run('j',{**store.data['settings'],'contextLimit':8192},[{'role':'system','content':'s'},{'role':'user','content':'continue'}])
    execute.assert_not_called();self.assertTrue(approval.call_args.args[2]['oneTimeOnly']);self.assertEqual(job['status'],'failed')
 def test_restore_legacy_archive_initializes_journal(self):
  import zipfile
  with tempfile.TemporaryDirectory() as root:
   store=Store(pathlib.Path(root)/'store');archive=pathlib.Path(root)/'legacy.zip'
   with zipfile.ZipFile(archive,'w') as z:z.writestr('state.json',json.dumps(store.data))
   store.restore_backup(archive)
   self.assertEqual(store.journal.recoveries(),[])
   store.journal.job({'id':'j','projectID':'p','chatID':'c'},'done')
 def test_journal_export_is_consistent_sqlite(self):
  import sqlite3,zipfile
  with tempfile.TemporaryDirectory() as root:
   store=Store(pathlib.Path(root)/'store');archive=pathlib.Path(root)/'backup.zip'
   store.journal.job({'id':'j','projectID':'p','chatID':'c'},'done');store.export(archive)
   with zipfile.ZipFile(archive) as z:z.extract('harness.sqlite3',pathlib.Path(root)/'extracted')
   with sqlite3.connect(pathlib.Path(root)/'extracted/harness.sqlite3') as db:self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
 def test_http_health_without_generation_does_not_mean_ready(self):
  from unittest.mock import MagicMock
  import time
  with tempfile.TemporaryDirectory() as root:
   engine=LocalModels(root);engine.load_started=time.monotonic()
   health=MagicMock();health.__enter__.return_value.status=200
   process=MagicMock();process.poll.return_value=None
   with patch('local_models.pathlib.Path.is_file',return_value=True),patch('local_models.subprocess.Popen',return_value=process) as launch,patch('local_models.urllib.request.urlopen',side_effect=[health,RuntimeError('Compute error')]):
    engine._load('/test.gguf',4096,engine.generation)
   self.assertEqual(engine.state['status'],'error');self.assertIn('проверка генерации',engine.state['error'])
   self.assertNotIn('-ngl',launch.call_args.args[0]);self.assertIn('128',launch.call_args.args[0]);process.terminate.assert_called_once()
