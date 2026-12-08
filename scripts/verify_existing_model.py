"""Real bundled engine load + inference gate using a retained local GGUF, no downloads."""
import json,pathlib,sys,tempfile,threading
app=pathlib.Path(sys.argv[1]);model=pathlib.Path(sys.argv[2]);assert model.is_file(),model
sys.path.insert(0,str(app/'Contents/Resources/backend'))
from local_models import LocalModels
from core import request_json
with tempfile.TemporaryDirectory(prefix='inij-engine-smoke-') as tmp:
 local=LocalModels(tmp)
 try:
  base,key=local.endpoint(str(model),4096,threading.Event())
  body={'model':'local-model','messages':[{'role':'user','content':'Say hello. /no_think'}],'temperature':0,'max_tokens':32,'chat_template_kwargs':{'enable_thinking':False}}
  with request_json(base+'/chat/completions',body,key,timeout=120) as r:reply=json.load(r)
  text=reply['choices'][0]['message']['content'];assert text and text.strip(),reply
  print(json.dumps({'status':'passed','model':str(model),'reply':text,'scope':'actual retained Qwen3 inference, not Qwen4 full-weight inference'},ensure_ascii=False))
 finally:local.close()
