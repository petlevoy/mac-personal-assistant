import json, pathlib, struct, time, threading, unittest
from unittest.mock import patch
import test_local_images
from core import Store
from image_models import model_arguments, model_file

class SequentialFluxTests(unittest.TestCase):
    setUp=test_local_images.LocalImageTests.setUp
    runner=test_local_images.LocalImageTests.runner
    write_tensors=test_local_images.LocalImageTests.write_tensors
    def flux_settings(self):
        files={}
        tensors={'imageLocalModel':['double_blocks.0.img_attn.qkv.weight','single_blocks.0.linear1.weight'],
          'imageClipL':['text_model.embeddings.token_embedding.weight','text_model.encoder.layers.0.self_attn.k_proj.weight'],
          'imageT5XXL':['shared.weight','encoder.block.23.layer.0.SelfAttention.k.weight'],
          'imageVAE':['encoder.conv_in.weight','decoder.conv_in.weight']}
        for key,names in tensors.items():
            p=self.root/(key+'.safetensors');self.write_tensors(p,names);files[key]=str(p)
        return {**self.settings,**files,'imageArchitecture':'flux','imageCFG':1,'imageGuidance':3.5}
    def test_flux_component_flags_and_missing_component_before_unload(self):
        settings=self.flux_settings()
        with self.runner(): result=self.store.execute(self.job,'generate_image',{'prompt':'snowy landscape'},settings)
        self.assertEqual(result['provider'],'local')
        command=self.commands[0]
        for flag in ('--diffusion-model','--clip_l','--t5xxl','--vae','--guidance','--offload-to-cpu'):self.assertIn(flag,command)
        self.assertNotIn('-m',command)
        self.assertTrue(self.store.data['imageLastRun']['processExited'])
        self.assertEqual(self.store.data['imageLastRun']['prompt'],'snowy landscape')
        with self.runner(),patch.object(self.store.local,'close') as close:
            with self.assertRaisesRegex(ValueError,'t5xxl'):self.store.execute(self.job,'generate_image',{'prompt':'x'},{**settings,'imageT5XXL':''})
            close.assert_not_called()
        with self.assertRaisesRegex(ValueError,'FLUX'):model_file(settings['imageLocalModel'])
        with self.assertRaisesRegex(ValueError,'CLIP-L'):model_arguments({**settings,'imageClipL':settings['imageVAE']})
    def test_draw_refines_persists_unloads_and_keeps_history(self):
        self.store.update_settings({**self.settings,'model':'/fixture/text.gguf','provider':'local','imageRefinePrompt':True})
        events=[]
        def stream(settings,messages,stop,callback,tools):
            self.assertFalse(tools);self.assertFalse(settings['toolsEnabled'])
            self.assertIn('REQUEST:\nнарисуй',messages[-1]['content'])
            events.append('prompt');return 'A red apple on a white table',[]
        def close():
            saved=json.loads(self.store.path.read_text())
            calls=saved['projects'][0]['chats'][0]['messages'][-1]['tool_calls']
            self.assertEqual(json.loads(calls[0]['function']['arguments'])['prompt'],'A red apple on a white table')
            events.append('unload')
        with self.runner(),patch.object(self.store,'stream_model',side_effect=stream),patch.object(self.store.local,'close',side_effect=close):
            jid=self.store.start_image(self.pid,self.cid,'нарисуй яблоко')
            self.wait_job(jid)
        self.assertEqual(events,['prompt','unload'])
        self.assertEqual(self.store.jobs[jid]['status'],'done',self.store.jobs[jid])
        again=Store(self.store.root);self.addCleanup(again.local.close)
        messages=again.prepare_messages(self.pid,self.cid)
        self.assertIn('нарисуй яблоко',str(messages));self.assertIn('A red apple',str(messages))
        self.assertEqual(messages[-1]['role'],'tool')
    def wait_job(self,jid):
        deadline=time.monotonic()+8
        while self.store.jobs[jid]['status']=='running' and time.monotonic()<deadline: time.sleep(.02)
        self.assertNotEqual(self.store.jobs[jid]['status'],'running')
    def test_chat_tool_does_not_reload_llm_to_explain_image(self):
        self.store.update_settings({**self.settings,'model':'/fixture/text.gguf','provider':'local'})
        self.store.data['permissions']['tools']=['generate_image']
        call={'id':'draw1','type':'function','function':{'name':'generate_image','arguments':json.dumps({'prompt':'a tree'})}}
        with self.runner(),patch.object(self.store,'stream_model',return_value=('',[call])) as stream:
            jid=self.store.start(self.pid,self.cid,'draw a tree');self.wait_job(jid)
            self.assertEqual(self.store.jobs[jid]['status'],'done',self.store.jobs[jid]);stream.assert_called_once()
        self.assertEqual(self.store.chat(self.pid,self.cid)['messages'][-1]['content'],'Изображение создано.')
    def test_cancel_during_refinement_never_launches_image(self):
        self.store.update_settings({**self.settings,'model':'/fixture/text.gguf','provider':'local'})
        def stream(settings,messages,stop,callback,tools):
            stop.set();raise InterruptedError('Остановлено')
        with self.runner(),patch.object(self.store,'stream_model',side_effect=stream):
            jid=self.store.start_image(self.pid,self.cid,'apple');self.wait_job(jid)
        self.assertEqual(self.store.jobs[jid]['status'],'stopped');self.assertEqual(self.children,[])
        self.assertFalse(any(m.get('tool_calls') for m in self.store.chat(self.pid,self.cid)['messages']))
    def test_component_settings_persist(self):
        settings=self.flux_settings();self.store.update_settings(settings)
        again=Store(self.store.root);self.addCleanup(again.local.close)
        self.assertEqual(again.data['settings']['imageArchitecture'],'flux')
        self.assertEqual(again.data['settings']['imageT5XXL'],settings['imageT5XXL'])
        for bad in ({'imageArchitecture':'sd3'},{'imageGuidance':100}):
            with self.assertRaises(ValueError):self.store.update_settings(bad)

    def test_t5_quantized_gguf_tensor_names_and_malformed_header(self):
        path=self.root/'t5.gguf'
        names=['enc.blk.23.attn_k.weight','token_embd.weight']
        data=b'GGUF'+struct.pack('<IQQ',3,len(names),0)
        for name in names:
            raw=name.encode();data+=struct.pack('<Q',len(raw))+raw+struct.pack('<IQIQ',1,1,0,0)
        path.write_bytes(data+b'\0'*32)
        self.assertEqual(model_file(str(path),'t5xxl'),path.resolve())
        path.write_bytes(data[:30])
        with self.assertRaises(ValueError):model_file(str(path),'t5xxl')
