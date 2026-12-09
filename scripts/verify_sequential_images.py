"""Actual bundled Qwen3 -> SD fixture -> Qwen3 reload; NOT a FLUX/36 GB capacity test."""
import json,pathlib,subprocess,sys,threading,time,tempfile
app=pathlib.Path(sys.argv[1]).resolve(); model=pathlib.Path(sys.argv[2]).resolve(); image=pathlib.Path(sys.argv[3]).resolve(); out=pathlib.Path(sys.argv[4]).resolve()
out.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(app/'Contents/Resources/backend'))
from core import Store
from engines import rss_bytes
s=Store(tempfile.mkdtemp(prefix='data-',dir=out)); checks=[]
def wait(jid,limit=300):
    until=time.monotonic()+limit
    while s.jobs[jid]['status'] in ('running','queued') and time.monotonic()<until:time.sleep(.2)
    assert s.jobs[jid]['status']=='done',s.jobs[jid]
try:
    s.update_settings({'provider':'local','mode':'offline','model':str(model),'contextLimit':8192,'temperature':0,'toolsEnabled':False,'imageEnabled':True,'imageProvider':'local','imageLocalModel':str(image),'imageArchitecture':'sd','imageRefinePrompt':True,'imageWidth':256,'imageHeight':256,'imageSteps':1,'imageCFG':1,'imageCompute':'cpu'})
    pid=s.data['projects'][0]['id'];cid=s.project(pid)['chats'][0]['id']
    s.local.endpoint(str(model),8192,threading.Event());old=s.local.process;text_rss=rss_bytes(old)
    jid=s.start_image(pid,cid,'Нарисуй красное яблоко на белом столе.');wait(jid)
    assert old.poll() is not None and s.local.process is None;checks.append('owned text process exited before image, remains unloaded after image')
    run=s.data['imageLastRun'].copy();assert run['processExited'] and run['status']=='done'
    assert run['prompt']!='Нарисуй красное яблоко на белом столе.' and len(run['prompt'])>10;checks.append('real Qwen3 produced and persisted a detailed image prompt')
    messages=s.chat(pid,cid)['messages'];call=next(m for m in messages if m.get('tool_calls'))
    assert json.loads(call['tool_calls'][0]['function']['arguments'])['prompt']==run['prompt']
    result=json.loads(messages[-1]['content']);artifact=pathlib.Path(s.artifact_path(pid,result['path']))
    subprocess.run(['/usr/bin/sips','-g','pixelWidth','-g','pixelHeight',str(artifact)],check=True)
    checks.append('real bundled SD generated a decodable PNG, one-shot image process exited')
    jid=s.start(pid,cid,'Какой фрукт я просил нарисовать? Ответь одним словом. /no_think');wait(jid)
    assert s.local.process is not None and s.local.process.pid!=old.pid
    reply=s.chat(pid,cid)['messages'][-1]['content'];assert any(x in reply.lower() for x in ('яблок','apple')),reply
    checks.append('next text request reloads Qwen3 and recalls user request from saved conversation')
    s.save();again=Store(s.root);again.local.close()
    assert any('tool_calls' in m for m in again.chat(pid,cid)['messages']);checks.append('prompt, tool result and conversation survive Store restart')
    report={'status':'passed','checks':checks,'scope':'Qwen3-0.6B + SD test checkpoint; no FLUX inference or 36GB memory test',
      'vmMemoryBytes':int(subprocess.check_output(['/usr/sbin/sysctl','-n','hw.memsize'])),'textRSSBeforeBytes':text_rss,'imageRun':run,'replyAfterReload':reply,'artifact':str(artifact)}
    (out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
finally:s.stop();s.local.close()
