import base64,json,pathlib,struct,sys,tempfile,threading,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'backend'))
from core import Store,user_message,available_tools
from vision import import_attachment,analyze,analyze_attachments,image_path,image_data
PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0uUAAAAASUVORK5CYII=')
GGUF=b'GGUF'+struct.pack('<I',3)+b'\0'*24
class Vision(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=pathlib.Path(self.tmp.name).resolve();self.store=Store(self.root/'data')
  self.pid=self.store.data['projects'][0]['id'];self.cid=self.store.data['projects'][0]['chats'][0]['id']
  self.src=self.root/'photo.png';self.src.write_bytes(PNG)
  self.model=self.root/'vision.gguf';self.model.write_bytes(GGUF);self.proj=self.root/'mmproj.gguf';self.proj.write_bytes(GGUF)
  self.settings={**self.store.data['settings'],'visionEnabled':True,'visionModel':str(self.model),'visionProjector':str(self.proj),'visionContext':8192}
  self.job={'projectID':self.pid,'chatID':self.cid,'stop':threading.Event()}
 def tearDown(self):self.store.local.close();self.tmp.cleanup()
 def imported(self):return import_attachment(self.store,{'projectID':self.pid,'path':str(self.src),'extractedText':''})
 def test_no_ocr_image_preserved_and_path_survives_history(self):
  item=self.imported();self.assertEqual(pathlib.Path(item['imagePath']).read_bytes(),PNG)
  message=user_message('Что изображено?',[item]);self.store.chat(self.pid,self.cid)['messages'].append(message)
  self.assertIn(item['imagePath'],message['content']);self.assertEqual(message['attachments'][0]['imagePath'],item['imagePath'])
  self.assertIn('analyze_image',message['content']);self.assertTrue(self.src.exists())
 def test_source_disappearance_does_not_break_import(self):
  item=self.imported();self.src.unlink();self.assertIn('data:image/png;base64,',image_data(image_path(self.store,self.pid,item['imagePath'])))
 def test_foreign_project_and_traversal_denied(self):
  item=self.imported();other=self.store.create_project('other')
  with self.assertRaises(ValueError):image_path(self.store,other,item['imagePath'])
  with self.assertRaises(ValueError):image_path(self.store,self.pid,'../../../../photo.png')
  with self.assertRaises(ValueError):image_path(self.store,self.pid,str(self.src))
 def test_actual_multimodal_payload_not_ocr_and_sequential_unload(self):
  item=self.imported();seen=[]
  def fake(settings,messages,stop,callback,tools):
   self.assertEqual(settings['_visionProjector'],str(self.proj));self.assertEqual(settings['provider'],'local');self.assertFalse(tools)
   self.assertEqual(messages[1]['content'][1]['type'],'image_url');self.assertEqual(base64.b64decode(messages[1]['content'][1]['image_url']['url'].split(',')[1]),PNG)
   seen.append(messages);return 'A photograph with a visible object.',[]
  with patch.object(self.store,'stream_model',side_effect=fake),patch.object(self.store.local,'close') as close:
   result=analyze(self.store,self.job,{'path':item['imagePath'],'question':'Describe the photo'},self.settings)
   self.assertEqual(close.call_count,2);self.assertTrue(result['imageActuallySent'])
  self.assertEqual(len(seen),1);self.assertNotIn('analysis',self.store.data['visionLastRun'])
 def test_failure_unloads_and_is_not_reported_success(self):
  item=self.imported()
  with patch.object(self.store,'stream_model',side_effect=ValueError('bad projector')),patch.object(self.store.local,'close') as close:
   with self.assertRaisesRegex(ValueError,'bad projector'):analyze(self.store,self.job,{'path':item['imagePath'],'question':'What?'},self.settings)
   self.assertEqual(close.call_count,2);self.assertNotIn('visionLastRun',self.store.data)
 def test_missing_projector_fails_before_unload_and_cancel(self):
  item=self.imported()
  with patch.object(self.store.local,'close') as close:
   with self.assertRaises(ValueError):analyze(self.store,self.job,{'path':item['imagePath'],'question':'What?'},{**self.settings,'visionProjector':''})
   close.assert_not_called()
  self.job['stop'].set()
  with self.assertRaises(InterruptedError):analyze(self.store,self.job,{'path':item['imagePath'],'question':'What?'},self.settings)
 def test_automatic_analysis_works_without_text_tool_call(self):
  item=self.imported();message=user_message('Analyse this chart',[item]);self.store.chat(self.pid,self.cid)['messages'].append(message)
  messages=self.store.prepare_messages(self.pid,self.cid)
  with patch('vision.analyze',return_value={'analysis':'Visible rise; values approximate','imageActuallySent':True}) as fn:
   analyze_attachments(self.store,self.job,{**self.settings,'toolsEnabled':False},messages)
   fn.assert_called_once()
  self.assertIn('Visible rise',messages[-1]['content']);self.assertIn('visionResults',message)
  self.assertNotIn('base64',json.dumps(self.store.data))
 def test_disabled_has_no_automatic_inference(self):
  item=self.imported();self.store.chat(self.pid,self.cid)['messages'].append(user_message('What?',[item]))
  with patch('vision.analyze') as fn:analyze_attachments(self.store,self.job,{'visionEnabled':False},[]);fn.assert_not_called()
 def test_normalized_image_and_settings_persist(self):
  self.src=self.root/'photo.heic';self.src.write_bytes(b'original-heic-fixture')
  item=import_attachment(self.store,{'projectID':self.pid,'path':str(self.src),'imagePNG':base64.b64encode(PNG).decode(),'extractedText':''})
  self.assertEqual(pathlib.Path(item['storedPath']).read_bytes(),b'original-heic-fixture');self.assertEqual(pathlib.Path(item['imagePath']).read_bytes(),PNG)
  self.store.update_settings({k:v for k,v in self.settings.items() if k.startswith('vision')})
  self.assertEqual(json.loads(self.store.path.read_text())['settings']['visionProjector'],str(self.proj))
  self.assertIn('analyze_image',[t['function']['name'] for t in available_tools(self.settings)])
 def test_nonimage_empty_and_bad_image_rejected(self):
  empty=self.root/'empty.txt';empty.write_text('')
  with self.assertRaises(ValueError):import_attachment(self.store,{'projectID':self.pid,'path':str(empty)})
  self.src.write_bytes(b'not an image')
  with self.assertRaises(ValueError):self.imported()
  self.assertFalse(list((self.store.root/'projects'/self.pid/'files').glob('*')))
if __name__=='__main__':unittest.main()
