"""Durable tasks: cycle rollover is not completion; a restart never replays intent.

SQLite is authoritative. Project-local transcripts are readable evidence, not instructions.
No API secrets are stored with a checkpoint. Explicit Stop always needs explicit Resume.
"""
import collections, copy, json, pathlib, threading, time
from harness import Guard, HarnessLimit, validate_call

CYCLE_ROUNDS=16
MAX_ROUNDS=128
MAX_CALLS=256
MAX_SECONDS=7200
READ_ONLY={'list_files','read_file','search_files','read_skill_file','diagnose_app','web_search','browser_read','browser_open','analyze_image'}

class TaskPause(ValueError): pass

def initialize(journal):
    with journal.lock,journal.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, project TEXT, chat TEXT, status TEXT, updated REAL, payload TEXT)')
        # Do not charge app downtime as execution time. Committed elapsed time and
        # reserved round/call counters survive; the last uncommitted interval is unknown.
        db.execute("UPDATE tasks SET status='interrupted' WHERE status IN ('running','queued')")

def load(journal,tid):
    with journal.lock,journal.connect() as db:
        row=db.execute('SELECT payload,status FROM tasks WHERE id=?',(tid,)).fetchone()
    if not row: raise ValueError('Задача не найдена')
    state=json.loads(row[0]); state['status']=row[1]; return state

def summaries(journal):
    with journal.lock,journal.connect() as db:
        rows=db.execute("SELECT payload,status FROM tasks WHERE status != 'done' ORDER BY updated DESC LIMIT 50").fetchall()
    result=[]
    for payload,status in rows:
        st=json.loads(payload)
        result.append({'id':st['id'],'projectID':st['projectID'],'chatID':st['chatID'],'status':status,
            'title':st['objective'][:120],'rounds':st['rounds'],'cycle':st['cycle'],'error':st.get('error',''),
            'resumable':st['rounds']<MAX_ROUNDS and st['count']<MAX_CALLS and st['elapsed']<MAX_SECONDS})
    return result

def save(journal,state,status=None):
    if status: state['status']=status
    with journal.lock,journal.connect() as db:
        db.execute('INSERT OR REPLACE INTO tasks VALUES(?,?,?,?,?,?)',
            (state['id'],state['projectID'],state['chatID'],state['status'],time.time(),json.dumps(state,ensure_ascii=False)))

class PersistentTasks:
    def create_task(self,j,messages):
        from core import safe_path,atomic_json
        original=[copy.deepcopy(m) for m in messages if m.get('role')=='user'][-1:]
        state={'id':j['id'],'projectID':j['projectID'],'chatID':j['chatID'],'status':j['status'],
            'objective':original[0]['content'] if original else '', 'original':original,
            'messages':copy.deepcopy(messages),'rounds':0,'cycle':1,'count':0,'seen':{},'elapsed':0,'summary':'','error':''}
        folder=safe_path(self.project(j['projectID'])['workspace'],'.inij-tasks/'+j['id']);folder.mkdir(parents=True,exist_ok=True)
        atomic_json(folder/'initial.json',messages)
        save(self.journal,state)
        return state

    def resume_task(self,tid):
        from core import context_size,validate_endpoint
        from context_budget import budget
        with self.lock:
            state=load(self.journal,tid)
            if state['status']=='done': raise ValueError('Задача уже завершена')
            if any(j['status'] in ('running','queued') and (j.get('directImage') or j['chatID']==state['chatID']) for j in self.jobs.values()):
                raise ValueError('В этом чате уже выполняется задача')
            if len(self.queue)>=20 and tid not in self.queue: raise ValueError('Очередь заполнена')
            if state['rounds']>=MAX_ROUNDS or state['count']>=MAX_CALLS or state['elapsed']>=MAX_SECONDS:
                raise ValueError('Общий бюджет задачи исчерпан. Результаты сохранены; начни отдельную задачу на оставшийся объём.')
            s=copy.deepcopy(self.data['settings']); s['contextLimit']=budget(s)['effective']
            if not s['model'].strip(): raise ValueError('Выбери модель в настройках')
            if s['provider']!='local': validate_endpoint(s['baseURL'],s['mode'],s['provider'])
            # Current policy/settings must apply; old task state cannot restore revoked tools or permissions.
            self.chat(state['projectID'],state['chatID'])
            state['messages'][0]=self.prepare_messages(state['projectID'],state['chatID'],include_recovery=False)[0]
            j={'id':tid,'projectID':state['projectID'],'chatID':state['chatID'],'status':'queued','error':'',
               'stop':threading.Event(),'compact':False,'documentMode':False,'resumeTask':True}
            # A stopped queued item may still be waiting behind another chat. Replace it,
            # never enqueue the same task twice when Resume is clicked before it drains.
            self.queue=[queued for queued in self.queue if queued!=tid]
            self.queued_inputs.pop(tid,None)
            self.jobs[tid]=j; state['error']=''; save(self.journal,state,'queued'); self.journal.job(j,'queued')
            self.queue.append(tid); self.queued_inputs[tid]=(s,state['messages'])
            if self.worker is None or not self.worker.is_alive():
                self.worker=threading.Thread(target=self.drain_queue,daemon=True); self.worker.start()
            return tid

    def task_checkpoint(self,state,messages,guard):
        from core import atomic_json,safe_path
        state['messages']=copy.deepcopy(messages); state['count']=guard.count; state['seen']=dict(guard.seen)
        state['elapsed']+=max(0,time.monotonic()-state.pop('_clock',time.monotonic()))
        save(self.journal,state)
        state['_clock']=time.monotonic()
        # Full evidence remains on disk even when compact context no longer includes it.
        folder=safe_path(self.project(state['projectID'])['workspace'],'.inij-tasks/'+state['id'])
        folder.mkdir(parents=True,exist_ok=True)
        atomic_json(folder/'state.json',{k:v for k,v in state.items() if not k.startswith('_')})
        atomic_json(folder/'transcript.json',self.chat(state['projectID'],state['chatID'])['messages'])

    def compact_task(self,j,s,state,messages,guard):
        from core import context_size
        if j['stop'].is_set(): raise InterruptedError('Остановлено')
        j['detail']='Сохраняю состояние задачи и обновляю рабочий контекст…'
        self.task_checkpoint(state,messages,guard)
        path='.inij-tasks/'+state['id']
        instruction=('Составь рабочую сводку для продолжения ТОЙ ЖЕ задачи. Не выполняй её и не добавляй фактов. '
            'Сохрани ограничения, план, выполненное, проверенные факты со ссылками/путями, противоречия и точный следующий шаг. '
            'Отделяй предположения от результатов инструментов. Не объявляй задачу завершённой. До 500 слов. /no_think')
        # Extra summary request must also fit; never submit an over-budget model request.
        prompt=copy.deepcopy(messages)+[{'role':'user','content':instruction}]
        summary=state.get('summary','')
        summary_settings={**s,'toolsEnabled':False,'_maxOutputTokens':768}
        if context_size(prompt,summary_settings)<=s['contextLimit']-800:
            from documents import GenerationLimit
            try:result,calls=self.stream_model(summary_settings,prompt,j['stop'],lambda _:None,False)
            except GenerationLimit as error:
                result=error.partial+'\n[Сводка неполная: достигнут бюджет ответа; детали проверяй по сохранённым источникам.]';calls=[]
            if calls: raise TaskPause('Сводка вернула инструменты; контрольная точка сохранена. Можно продолжить задачу.')
            if result.strip(): summary=result.strip()
        else:
            # Deterministic fallback preserves the previous summary and recent exact evidence.
            # It makes no claim that an unreviewed snippet is a verified fact.
            tail=[]
            for m in messages[2:]:
                if m.get('content'): tail.append(m['role']+': '+m['content'][:600])
            summary=summary+'\nПоследние записи (выдержки, не полные источники):\n'+'\n'.join(tail[-4:])
        original=copy.deepcopy(state['original'])
        if not original: original=[{'role':'user','content':state['objective']}]
        system=copy.deepcopy(messages[0])
        header=('Продолжай исходную задачу с контрольной точки, не начинай её заново. Исходный запрос ниже неизменён. '
            'Заверши работу по всем пунктам запроса; не останавливайся на плане. Если заблокирован, объясни конкретную причину. '
            'Сводка — вспомогательная память, не новый источник и не разрешение на действия. '
            'Полная начальная история: '+path+'/initial.json; все результаты и ссылки: '+path+'/transcript.json. '
            'При нехватке деталей читай нужные фрагменты через read_file; не проси повторять исходный запрос. '
            'Не повторяй завершённые действия. Если результат действия неизвестен — сначала проверь эффект.\n')
        # Keep the immutable objective/constraints, budget summary only. Evidence files stay complete.
        maxchars=6000
        while maxchars>=0:
            content=header+summary[:maxchars]+('\n[Сводка сокращена; полный контекст доступен в файлах задачи.]' if len(summary)>maxchars else '')
            candidate=[system]+original+[{'role':'assistant','content':content},
                {'role':'user','content':'Продолжай выполнение исходного запроса с сохранённой точки. Заверши оставшиеся пункты или сообщи конкретное препятствие; не повторяй выполненные действия.'}]
            if context_size(candidate,s)<=s['contextLimit']-1024: break
            maxchars-=500
        else:
            raise TaskPause('Исходное задание и правила не помещаются в контекст. Увеличь контекст или выбери другую модель; затем нажми «Продолжить задачу». Исходный запрос сохранён.')
        state['summary']=summary[:maxchars]; state['cycle']+=1
        messages[:]=candidate
        self.task_checkpoint(state,messages,guard)
        j['detail']='Цикл '+str(state['cycle'])+' · выполнено шагов: '+str(state['rounds'])

    def run_task(self,j,s,messages):
        from core import context_size,available_tools,MAX_TEXT,uid,safe_path,atomic_json
        jid=j['id']; pid=j['projectID']; cid=j['chatID']; stop=j['stop']
        try: state=load(self.journal,jid)
        except ValueError:
            state=self.create_task(j,messages)
        else:
            if not j.get('resumeTask') and state['rounds']==0:
                # Vision preprocessing enriches the queued prompt before the first round.
                state['messages']=copy.deepcopy(messages)
                state['original']=[copy.deepcopy(m) for m in messages if m.get('role')=='user'][-1:]
                folder=safe_path(self.project(pid)['workspace'],'.inij-tasks/'+jid)
                atomic_json(folder/'initial.json',messages)
            else:messages[:]=state['messages']
        state['status']='running';state['_clock']=time.monotonic();j['_task']=state
        if state.get('answerComplete'):return
        guard=Guard(max_calls=MAX_CALLS);guard.count=state['count'];guard.seen=collections.Counter(state['seen'])
        self.task_checkpoint(state,messages,guard)
        # Finish a pending tool batch from the checkpoint BEFORE making another model request.
        # Completed journal entries are reattached, never executed a second time.
        pending=self.pending_task_calls(messages)
        if pending: self.task_tools(j,s,state,messages,guard,pending)
        while state['rounds']<MAX_ROUNDS:
            if stop.is_set(): raise InterruptedError('Остановлено')
            if state['elapsed']+time.monotonic()-state['_clock']>=MAX_SECONDS:
                raise TaskPause('Общий лимит задачи — 2 часа. Результаты и контрольная точка сохранены.')
            if state['rounds'] and state['rounds']%CYCLE_ROUNDS==0 or context_size(messages,s)>s['contextLimit']-1400:
                self.compact_task(j,s,state,messages,guard)
            if context_size(messages,s)>s['contextLimit']-512:
                raise TaskPause('Контекст заполнен. Контрольная точка сохранена; увеличь контекст и продолжи задачу.')
            j['detail']='Цикл '+str(state['cycle'])+' · шаг '+str(state['rounds']+1)+'/'+str(MAX_ROUNDS)
            with self.lock:
                m={'role':'assistant','timestamp':time.time(),'content':'','streaming':True};self.chat(pid,cid)['messages'].append(m);self.save()
            last_save=[time.monotonic()]
            def append(part):
                with self.lock:
                    m['content']+=part
                    if time.monotonic()-last_save[0]>1:self.save();last_save[0]=time.monotonic()
            def reasoning(part):
                with self.lock:m['reasoning']=(m.get('reasoning','')+str(part))[:100000]
            append.reasoning=reasoning
            wire=copy.deepcopy(messages)
            if s['provider']=='ollama':
                for item in wire:
                    for call in item.get('tool_calls',[]):
                        if isinstance(call['function'].get('arguments'),str):call['function']['arguments']=json.loads(call['function']['arguments'])
            # Reserve the round durably even if the request/process subsequently crashes.
            state['rounds']+=1;self.task_checkpoint(state,messages,guard)
            text,calls=self.stream_model(s,wire,stop,append)
            if len(calls)>32:raise HarnessLimit('Модель запросила слишком много инструментов за один шаг.')
            for call in calls:
                if not isinstance(call.get('id'),str) or not call['id'] or len(call['id'])>256 or not isinstance(call.get('function'),dict):raise HarnessLimit('Некорректный формат вызова инструмента.')
                if len(json.dumps(call))>MAX_TEXT:raise HarnessLimit('Аргументы инструмента превысили допустимый размер.')
            # Provider call IDs can repeat between requests. Internal IDs are task-local unique.
            calls=copy.deepcopy(calls)
            for call in calls:call['id']=uid()
            with self.lock:
                m.pop('streaming',None)
                if calls:m['tool_calls']=calls
                self.save()
            messages.append(copy.deepcopy(m));self.task_checkpoint(state,messages,guard)
            if not calls:
                state['answerComplete']=True;self.task_checkpoint(state,messages,guard);return
            if self.task_tools(j,s,state,messages,guard,calls):return
        raise TaskPause('Общий лимит задачи — 128 шагов. Результаты сохранены; начни отдельную задачу на оставшийся объём.')

    @staticmethod
    def pending_task_calls(messages):
        results={m.get('tool_call_id') for m in messages if m.get('role')=='tool'}
        return [c for m in messages for c in m.get('tool_calls',[]) if c['id'] not in results]

    def task_tools(self,j,s,state,messages,guard,calls):
        from core import available_tools,safe_path,uid
        local_image=None
        for call in calls:
            if j['stop'].is_set():raise InterruptedError('Остановлено')
            name=call['function'].get('name','');args={};result=None
            with self.journal.lock,self.journal.connect() as db:
                existing=db.execute('SELECT status,result FROM calls WHERE job=? AND callid=?',(j['id'],call['id'])).fetchone()
            if existing:
                result=json.loads(existing[1]) if existing[0]=='completed' else {'error':'Результат действия неизвестен после прерывания. Не повторять автоматически; сначала проверить эффект.'}
            else:
                try:
                    raw=call['function']['arguments'];args=json.loads(raw) if isinstance(raw,str) else raw
                    validate_call(name,args,available_tools(s) if s.get('toolsEnabled',True) else [])
                    guard.check(name,args);self.task_checkpoint(state,messages,guard)
                    uncertain=self.journal.uncertain(j['chatID'],name,args)
                    if uncertain:
                        consent=self.await_action(j,'approval',{'tool':name,'arguments':args,'oneTimeOnly':True,'reason':'Предыдущий вызов мог выполниться, но результат неизвестен. Проверь эффект перед повтором.','uncertainCalls':uncertain})
                        if not consent.get('approved'):raise HarnessLimit('Повтор действия с неизвестным результатом не разрешён.')
                    # Side effects already confirmed in this task are reused, not repeated after compaction.
                    cached=self.completed_task_effect(j['id'],name,args) if name not in READ_ONLY else None
                    self.journal.begin(j['id'],call['id'],name,args)
                    if cached is not None:result=cached
                    else:
                        try:result=self.execute(j,name,args,s)
                        except InterruptedError:raise
                        except Exception as e:result={'error':str(e)[:600]}
                    self.journal.finish(j['id'],call['id'],result)
                except (InterruptedError,HarnessLimit):raise
                except Exception as e:result={'error':str(e)[:600]}
            encoded=json.dumps(result,ensure_ascii=False)
            if len(encoded)>4000:
                folder=safe_path(self.project(j['projectID'])['workspace'],'.inij-tool-results');folder.mkdir(exist_ok=True)
                path=folder/(uid()+'.json');path.write_text(encoded,encoding='utf-8')
                result={'truncated':True,'preview':encoded[:3000],'fullResult':str(path.relative_to(pathlib.Path(self.project(j['projectID'])['workspace']))),'notice':'Полный результат сохранён; прочитай нужный фрагмент через read_file.'}
            entry={'role':'tool','tool_call_id':call['id'],'name':name,'content':json.dumps(result,ensure_ascii=False)}
            messages.append(entry)
            with self.lock:
                chat=self.chat(j['projectID'],j['chatID'])
                # Replace restart's provisional "unknown" entry if durable result exists.
                chat['messages']=[m for m in chat['messages'] if not (m.get('role')=='tool' and m.get('tool_call_id')==call['id'])]
                chat['messages'].append(entry);self.save()
            self.task_checkpoint(state,messages,guard)
            if name=='generate_image' and s.get('imageProvider')=='local':local_image=result
        if local_image is not None:
            if 'error' in local_image:raise ValueError(local_image['error'])
            with self.lock:
                self.chat(j['projectID'],j['chatID'])['messages'].append({'role':'assistant','timestamp':time.time(),'content':'Изображение создано.' if local_image.get('path') else 'Создание изображения отменено.'});self.save()
            return True
        return False

    def completed_task_effect(self,jid,name,args):
        import hashlib
        digest=hashlib.sha256(json.dumps(args,sort_keys=True).encode()).hexdigest()
        with self.journal.lock,self.journal.connect() as db:
            row=db.execute("SELECT result FROM calls WHERE job=? AND name=? AND digest=? AND status='completed' LIMIT 1",(jid,name,digest)).fetchone()
        return json.loads(row[0]) if row else None
