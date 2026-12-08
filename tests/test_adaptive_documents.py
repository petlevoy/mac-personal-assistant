import json,pathlib,sys,tempfile,threading,unittest,re
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'backend'))
from documents import analyse,brief,complete,GenerationLimit,unique_brief_blocks
from core import Store
class AdaptiveDocuments(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.tmp.name)
  self.settings={'contextLimit':4096,'mode':'offline','provider':'local'}
  self.job={'stop':threading.Event()};self.store=SimpleNamespace(lock=threading.RLock())
 def tearDown(self):self.tmp.cleanup()
 def test_grows_within_context_and_preserves_partial(self):
  budgets=[]
  def stream(s,m,stop,cb,enabled):
   self.assertFalse(enabled);self.assertFalse(s['toolsEnabled'])
   used=sum(len(v['content'].encode())+32 for v in m)+256
   self.assertLessEqual(used+s['_maxOutputTokens'],s['contextLimit'])
   budgets.append(s['_maxOutputTokens'])
   if len(budgets)==1:raise GenerationLimit('unfinished')
   return 'complete',[]
  self.store.stream_model=stream
  self.assertEqual(complete(self.store,self.job,self.settings,[{'role':'user','content':'hello'}],self.root,'test'),'complete')
  self.assertGreater(budgets[1],budgets[0]);self.assertEqual(next(self.root.glob('*.partial.txt')).read_text(),'unfinished')
 def test_120_pages_all_covered_with_split_recovery_and_brief(self):
  self.settings['contextLimit']=8192
  pages=[f'PAGE-{n:03d}: marker{n:03d}. '+('ordinary text. '*65) for n in range(1,121)]
  text='Make a brief.\n[Файл: synthetic.txt]\n'+'\n'.join(pages)+'\n[Конец файла]'
  covered=[];limits=[]
  def stream(s,m,stop,cb,enabled):
   self.assertFalse(enabled);self.assertEqual(s['mode'],'offline')
   raw=m[-1]['content']
   self.assertLessEqual(sum(len(x['content'].encode())+32 for x in m)+256+s['_maxOutputTokens'],self.settings['contextLimit'])
   if '<данные>\n' in raw:
    part=raw.split('<данные>\n',1)[1].split('\n</данные>')[0]
    if raw.startswith('Чтение файла'):
     if len(part)>500:limits.append(len(part));raise GenerationLimit('partial-not-valid')
     covered.append(part)
    answer=' '.join(re.findall(r'marker\d{3}',part)) or '.'
   else:answer='BRIEF '+ ' '.join(re.findall(r'marker\d{3}',raw))
   return answer,[]
  self.store.stream_model=stream
  task,notes,count=analyse(self.store,self.job,self.settings,text,self.root)
  result=brief(self.store,self.job,self.settings,task,notes,self.root)
  self.assertEqual(''.join(covered),text);self.assertTrue(limits)
  for n in range(1,121):self.assertIn(f'marker{n:03d}',result)
  self.assertTrue(result.startswith('BRIEF'));self.assertNotIn('partial-not-valid',result)
  coverage=json.loads((self.root/'coverage.json').read_text());self.assertEqual(coverage['processedCharacters'],len(text));self.assertTrue(coverage['briefComplete'])
 def test_bounded_uncooperative_model_no_false_completion(self):
  calls=[]
  def stream(*args):calls.append(1);raise GenerationLimit('partial')
  self.store.stream_model=stream
  with self.assertRaisesRegex(ValueError,'не завершает'):
   analyse(self.store,self.job,self.settings,'abc '*2000,self.root)
  self.assertLess(len(calls),30);self.assertFalse((self.root/'coverage.json').exists())
 def test_final_exhaustion_not_marked_complete(self):
  (self.root/'coverage.json').write_text('{"complete":true,"briefComplete":false}')
  self.store.stream_model=lambda *a: (_ for _ in ()).throw(GenerationLimit('half brief'))
  with self.assertRaisesRegex(ValueError,'не завершила итоговый'):
   brief(self.store,self.job,self.settings,'brief','facts',self.root)
  self.assertFalse(json.loads((self.root/'coverage.json').read_text())['briefComplete']);self.assertFalse((self.root/'brief.txt').exists())
 def test_exact_repeated_brief_blocks_removed_without_rewriting(self):
  block='- Deadline: March 2027\n- Budget: 20 million\n- Main risk: delayed equipment deliveries'
  different=block.replace('20 million','21 million')
  self.assertEqual(unique_brief_blocks('\n\n'.join([block,block,different,block])),block+'\n\n'+different)
 def test_cancel_before_request(self):
  self.job['stop'].set();self.store.stream_model=lambda *a:self.fail('request after stop')
  with self.assertRaises(InterruptedError):analyse(self.store,self.job,self.settings,'a'*9000,self.root)
 def test_real_stream_parser_preserves_truncated_text(self):
  import io
  store=Store(self.root/'store')
  s={**store.data['settings'],'mode':'offline','provider':'openai','baseURL':'http://127.0.0.1:1234/v1','model':'fake','_maxOutputTokens':10}
  wire=b'data: {"choices":[{"delta":{"content":"first "}}]}\n\ndata: {"choices":[{"delta":{"content":"last"},"finish_reason":"length"}]}\n\n'
  try:
   with patch('core.request_json',return_value=io.BytesIO(wire)):
    with self.assertRaises(GenerationLimit) as caught:store.stream_model(s,[{'role':'user','content':'test'}],self.job['stop'],lambda _:None,False)
   self.assertEqual(caught.exception.partial,'first last')
  finally:store.local.close()
 def test_offline_remote_endpoint_blocked_before_network(self):
  store=Store(self.root/'store')
  s={**store.data['settings'],'mode':'offline','provider':'openai','baseURL':'https://example.com/v1','model':'fake'}
  try:
   with patch('core.request_json',side_effect=AssertionError('network leak')):
    with self.assertRaisesRegex(ValueError,'loopback'):complete(store,self.job,s,[{'role':'user','content':'SECRET'}],self.root,'private')
  finally:store.local.close()
if __name__=='__main__':unittest.main()
