"""Bounded tensor-header inspection. Identifies component families, not inference readiness."""
import json, pathlib, struct

def tensor_names(path):
    with path.open('rb') as f:
        def read(n):
            if n < 0 or n > 16*1024*1024 or f.tell()+n > 64*1024*1024:
                raise ValueError('Заголовок модели слишком большой')
            b=f.read(n)
            if len(b)!=n: raise ValueError('Повреждённый заголовок модели')
            return b
        def num(fmt): return struct.unpack('<'+fmt,read(struct.calcsize('<'+fmt)))[0]
        def string(): return read(num('Q')).decode('utf-8')
        if path.suffix.lower()=='.safetensors':
            header=json.loads(read(num('Q')))
            if not isinstance(header,dict): raise ValueError('Некорректный заголовок safetensors')
            return set(header)-{'__metadata__'}
        if read(4)!=b'GGUF' or num('I') not in (2,3): raise ValueError('Некорректный GGUF v2/v3')
        count=num('Q'); metadata=num('Q')
        if not 0<count<=100000 or metadata>100000: raise ValueError('Некорректный каталог тензоров GGUF')
        formats={0:'B',1:'b',2:'H',3:'h',4:'I',5:'i',6:'f',7:'?',10:'Q',11:'q',12:'d'}
        def skip(t,depth=0):
            if t in formats: read(struct.calcsize('<'+formats[t])); return
            if t==8: string(); return
            if t==9 and depth<2:
                subtype=num('I'); length=num('Q')
                if length>1000000: raise ValueError('Слишком большой массив GGUF')
                for _ in range(length): skip(subtype,depth+1)
                return
            raise ValueError('Некорректные метаданные GGUF')
        for _ in range(metadata): string(); skip(num('I'))
        names=set()
        for _ in range(count):
            names.add(string()); dimensions=num('I')
            if not 1<=dimensions<=4: raise ValueError('Некорректный тензор GGUF')
            read(dimensions*8); num('I'); num('Q')
        return names

def model_file(value, role='sd'):
    if not str(value).strip(): raise ValueError('Выбери файл '+role+' в настройках изображений')
    path=pathlib.Path(str(value)).expanduser().resolve()
    if not path.is_file() or path.suffix.lower() not in ('.gguf','.safetensors'):
        raise ValueError('Нужен существующий файл '+role+': .gguf или .safetensors')
    try: names=tensor_names(path)
    except (UnicodeError,struct.error,json.JSONDecodeError) as e: raise ValueError('Повреждённый заголовок '+role) from e
    def has(fragment): return any(fragment in name for name in names)
    flux=has('double_blocks.0.') and has('single_blocks.0.') or has('transformer_blocks.0.attn.to_q.') and has('single_transformer_blocks.0.')
    if role=='sd':
        if has('token_embd.weight') or has('blk.0.attn_q.weight'): raise ValueError('Это текстовая GGUF-модель, не checkpoint изображений')
        if flux: raise ValueError('Это FLUX: выбери тип FLUX.1 и укажи CLIP-L, T5-XXL и VAE в настройках')
        if not (has('diffusion_model.') and (has('first_stage_model.') or has('vae.')) and (has('cond_stage_model.') or has('conditioner.'))):
            raise ValueError('Нужен полный SD checkpoint с текстовым энкодером и VAE, не отдельный UNet/LoRA')
    elif role=='flux':
        if not flux: raise ValueError('Не найдены тензоры FLUX.1 в выбранной diffusion-модели')
    elif role=='clip_l':
        if not (has('text_model.embeddings.token_embedding.weight') or has('token_embedding.weight')) or not (has('text_model.encoder.layers.0.') or has('transformer.resblocks.0.')):
            raise ValueError('Файл не распознан как CLIP-L')
        if has('encoder.layers.23.') or has('resblocks.23.'): raise ValueError('Нужен CLIP-L, не CLIP-G/H')
    elif role=='t5xxl':
        if not (has('encoder.block.23.') or has('enc.blk.23.')) or not (has('shared.weight') or has('token_embd.weight')):
            raise ValueError('Файл не распознан как T5-XXL для FLUX.1')
    elif role=='vae':
        if not has('decoder.conv_in.weight') or not has('encoder.conv_in.weight'): raise ValueError('Файл не распознан как VAE; выбери FLUX.1 ae.safetensors')
    else: raise ValueError('Неизвестный компонент модели')
    return path

def model_arguments(settings):
    family=settings.get('imageArchitecture','sd')
    if family=='sd': return ['-m',str(model_file(settings.get('imageLocalModel','')))]
    if family!='flux': raise ValueError('Неизвестный тип модели изображений')
    roles=[('imageLocalModel','flux','--diffusion-model'),('imageClipL','clip_l','--clip_l'),('imageT5XXL','t5xxl','--t5xxl'),('imageVAE','vae','--vae')]
    result=[]; paths=[]
    for key,role,flag in roles:
        path=model_file(settings.get(key,''),role)
        if path in paths: raise ValueError('Компоненты FLUX должны быть разными файлами')
        paths.append(path); result.extend([flag,str(path)])
    return result
