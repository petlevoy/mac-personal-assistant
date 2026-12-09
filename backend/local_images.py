"""One-shot bundled stable-diffusion.cpp. No cloud or executable/model downloads."""
import atexit, json, os, pathlib, platform, re, signal, struct, subprocess, tempfile, threading, time
from core import MAX_FILE, safe_path, uid

TIMEOUT = 1800
_ACTIVE = set()
_LOCK = threading.Lock()

def terminate(process):
    if process.poll() is not None: return
    try: os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError: return
    try: process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try: os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        process.wait(timeout=3)

def shutdown():
    with _LOCK: children = list(_ACTIVE)
    for child in children: terminate(child)
atexit.register(shutdown)

from image_models import model_file, model_arguments

def runtime_binary():
    return pathlib.Path(__file__).resolve().parent.parent/'stable-diffusion'/'sd-cli'

def generate(store, job, args, settings):
    prompt = str(args.get('prompt','')).strip()
    if not prompt or len(prompt) > 16000: raise ValueError('Нужен запрос длиной от 1 до 16000 символов')
    model_args = model_arguments(settings)
    model = pathlib.Path(model_args[1])
    binary = runtime_binary()
    if not binary.is_file(): raise ValueError('Встроенный движок изображений отсутствует. Установи полный DMG Inij.')
    if platform.system() != 'Darwin' or int(platform.mac_ver()[0].split('.')[0] or 0) < 26:
        raise ValueError('Встроенный движок изображений этой сборки требует macOS 26 или новее')
    if not pathlib.Path('/usr/bin/sandbox-exec').is_file(): raise ValueError('Недоступен защищённый локальный запуск без сети')
    width = int(settings.get('imageWidth',512)); height = int(settings.get('imageHeight',512))
    steps = int(settings.get('imageSteps',20)); cfg = float(settings.get('imageCFG',7))
    if width not in (256,512,768,1024) or height not in (256,512,768,1024) or not 1 <= steps <= 50 or not 1 <= cfg <= 15:
        raise ValueError('Проверь размер, шаги и CFG в настройках изображений')
    root = store.project(job['projectID'])['workspace']
    if not job.get('directImage'):
        approval=store.await_action(job,'approval',{'tool':'generate_image','arguments':{'prompt':prompt,'model':str(model),'provider':'Локально · без сети'},'workspace':root})
        if not approval.get('approved'): return {'status':'rejected'}
    if job['stop'].is_set(): raise InterruptedError('Остановлено')
    # This is only this Store's owned llama process, never another app/user process.
    # The text model reloads automatically on the next chat inference.
    job['detail']='Переключение: выгружаю текстовую модель…'
    store.save()  # The generated prompt/tool call is durable before releasing its runtime.
    store.local.close()
    if job['stop'].is_set(): raise InterruptedError('Остановлено')
    with tempfile.TemporaryDirectory(prefix='.inij-image-',dir=root) as temp:
        output = pathlib.Path(temp)/'result.png'
        prompt_file = pathlib.Path(temp)/'prompt.txt'; prompt_file.write_text(prompt,encoding='utf-8'); os.chmod(prompt_file,0o600)
        command = ['/usr/bin/sandbox-exec','-p','(version 1)(allow default)(deny network*)',str(binary)] + model_args + ['--prompt-file',str(prompt_file),'-o',str(output),'-W',str(width),'-H',str(height),
                   '--steps',str(steps),'--cfg-scale',str(cfg),'--sampling-method','euler','--seed','-1',
                   '--vae-tiling','--mmap','--log-level','warn']
        if settings.get('imageArchitecture','sd')=='flux':
            command += ['--guidance',str(float(settings.get('imageGuidance',3.5))),'--offload-to-cpu']
        compute=settings.get('imageCompute','auto')
        if compute=='auto':
            # Parallels Metal advertises a device but cannot execute this SD graph.
            # Select CPU explicitly on VirtualMac; physical Macs keep Metal auto.
            try:
                if subprocess.check_output(['/usr/sbin/sysctl','-n','hw.model'],timeout=3).decode().strip().startswith('VirtualMac'): compute='cpu'
            except (OSError,subprocess.SubprocessError): pass
        if compute=='cpu': command += ['--backend','cpu']
        env={k:v for k,v in os.environ.items() if k in ('HOME','TMPDIR','LANG','LC_ALL','PATH')}
        job['detail']='Локальная генерация ('+('CPU' if compute=='cpu' else 'авто / Metal')+'): загрузка модели и создание изображения…'
        tail=bytearray()
        store.data['imageLastRun']={'model':str(model),'command':command[3:],'compute':compute,'status':'running','prompt':prompt,'architecture':settings.get('imageArchitecture','sd'),
            'peakProcessRSSBytes':None,'metricNotice':'Sampled child RSS, not total unified memory or a 36 GB capacity guarantee',
            'logPath':str(store.root/'image-runtime.log'),'logTruncated':False}; store.save()
        started=time.monotonic()
        try: process=subprocess.Popen(command,cwd=temp,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True)
        except OSError as error:
            store.data['imageLastRun'].update(status='failed',error=str(error),processExited=True); store.save()
            job.pop('detail',None)
            raise
        with _LOCK: _ACTIVE.add(process)
        def consume():
            # Keep the actual engine log for diagnostics, not only a file:line or a guessed cause.
            from diagnostics import redact
            written=0
            with (store.root/'image-runtime.log').open('w',encoding='utf-8') as log:
                os.chmod(log.name,0o600)
                while True:
                    data=process.stdout.read(1024)
                    if not data: break
                    tail.extend(data)
                    if len(tail)>64000: del tail[:-64000]
                    if written<16*1024*1024:
                        log.write(redact(data.decode('utf-8',errors='replace'),store.secrets.values())); written+=len(data)
                    else: store.data['imageLastRun']['logTruncated']=True
        reader=threading.Thread(target=consume,daemon=True); reader.start()
        try:
            deadline=time.monotonic()+TIMEOUT
            next_sample=0
            while process.poll() is None:
                if time.monotonic()>=next_sample:
                    from engines import rss_bytes
                    rss=rss_bytes(process)
                    if rss is not None: store.data['imageLastRun']['peakProcessRSSBytes']=max(rss,store.data['imageLastRun']['peakProcessRSSBytes'] or 0)
                    next_sample=time.monotonic()+1
                if job['stop'].wait(.2): raise InterruptedError('Остановлено')
                if time.monotonic()>deadline: raise TimeoutError('Генерация превысила 30 минут. Попробуй меньше шагов/размер или другую модель.')
            reader.join(timeout=3)
            if job['stop'].is_set(): raise InterruptedError('Остановлено')
            if process.returncode != 0 or not output.is_file():
                from diagnostics import redact
                detail=redact(tail.decode('utf-8',errors='replace'),store.secrets.values())
                lines=detail.splitlines(); error_lines=[]
                for index,line in enumerate(lines):
                    if re.search(r'error|failed|assert|cannot|unsupported|invalid|exception',line,re.I): error_lines.extend(lines[index:index+3])
                summary='\n'.join(dict.fromkeys(error_lines))[-3000:] or detail[-3000:]
                store.data['imageLastRun'].update(status='failed',exitCode=process.returncode,stderr=detail); store.save()
                store.log(job['projectID'],'Локальный генератор: ошибка',detail)
                raise ValueError('Локальная генерация не завершилась (код '+str(process.returncode)+'). '+(summary or 'No diagnostic output returned; cause unknown.')+'\nПолный лог: '+str(store.root/'image-runtime.log'))
            if output.is_symlink() or not 0 < output.stat().st_size <= MAX_FILE: raise ValueError('Генератор вернул недопустимый размер изображения')
            image=output.read_bytes()
            if not image.startswith(b'\x89PNG\r\n\x1a\n'): raise ValueError('Генератор не вернул PNG')
            relative='generated-'+uid()+'.png'; destination=safe_path(root,relative)
            with destination.open('xb') as f: f.write(image)
            os.chmod(destination,0o600)
            store.data['imageLastRun'].update(status='done',exitCode=0); store.save()
            return {'path':relative,'model':model.name,'bytes':len(image),'provider':'local','compute':compute}
        except BaseException as error:
            store.data['imageLastRun'].update(status='stopped' if isinstance(error,InterruptedError) else 'failed',error=str(error)[:1500])
            raise
        finally:
            terminate(process); reader.join(timeout=3)
            if process.stdout: process.stdout.close()
            with _LOCK: _ACTIVE.discard(process)
            store.data['imageLastRun'].update(elapsedSeconds=time.monotonic()-started,processExited=process.poll() is not None)
            store.save()
            job.pop('detail',None)
