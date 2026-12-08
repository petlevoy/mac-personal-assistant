"""Deterministic execution controls. No model output is executable without validation."""
import collections, copy, hashlib, json, pathlib, sqlite3, threading, time

class HarnessLimit(ValueError): pass

def validate(value, schema, where='arguments'):
    kind=schema.get('type')
    types={'object':dict,'string':str,'boolean':bool,'array':list,'integer':int,'number':(int,float)}
    if kind in types and (not isinstance(value,types[kind]) or (kind in ('integer','number') and isinstance(value,bool))):
        raise ValueError(where+': expected '+kind)
    if kind=='object':
        props=schema.get('properties',{})
        for key in schema.get('required',[]):
            if key not in value: raise ValueError(where+': missing '+key)
        for key,item in value.items():
            if key in props: validate(item,props[key],where+'.'+key)
            elif schema.get('additionalProperties') is False: raise ValueError(where+': unknown '+key)
            elif isinstance(schema.get('additionalProperties'),dict): validate(item,schema['additionalProperties'],where+'.'+key)
    if kind=='array':
        for item in value: validate(item,schema.get('items',{}),where+'[]')

def validate_call(name,args,tools):
    spec=next((x['function'] for x in tools if x['function']['name']==name),None)
    if spec is None: raise ValueError('Инструмент недоступен: '+str(name))
    validate(args,spec['parameters'])

class Guard:
    def __init__(self,max_calls=32,max_repeats=3):
        self.count=0; self.seen=collections.Counter(); self.max_calls=max_calls; self.max_repeats=max_repeats
    def check(self,name,args):
        key=json.dumps([name,args],sort_keys=True,ensure_ascii=False)
        self.count+=1; self.seen[key]+=1
        if self.count>self.max_calls: raise HarnessLimit('Достигнут лимит вызовов инструментов; результат задачи не подтверждён.')
        if self.seen[key]>self.max_repeats: raise HarnessLimit('Остановлен повтор одинакового вызова инструмента; проверь предыдущие результаты.')

class Journal:
    """Commit intent BEFORE execution. Unfinished actions become uncertain, never replayed."""
    def __init__(self,root):
        self.path=pathlib.Path(root)/'harness.sqlite3'; self.lock=threading.RLock()
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, project TEXT, chat TEXT, status TEXT, updated REAL, error TEXT);
CREATE TABLE IF NOT EXISTS calls(job TEXT, callid TEXT, name TEXT, digest TEXT, status TEXT, result TEXT, PRIMARY KEY(job,callid));''')
            db.execute("UPDATE jobs SET status='interrupted', error='Приложение было закрыто; продолжение только по запросу пользователя', updated=? WHERE status IN ('running','queued','waiting')",(time.time(),))
            db.execute("UPDATE calls SET status='uncertain' WHERE status='started'")
    def connect(self): return sqlite3.connect(self.path,timeout=10)
    def backup(self,path):
        with self.lock,self.connect() as source,sqlite3.connect(path) as target: source.backup(target)
    def job(self,j,status,error=''):
        with self.lock,self.connect() as db:
            db.execute('INSERT OR REPLACE INTO jobs VALUES(?,?,?,?,?,?)',(j['id'],j['projectID'],j['chatID'],status,time.time(),error))
    def begin(self,j,callid,name,args):
        digest=hashlib.sha256(json.dumps(args,sort_keys=True).encode()).hexdigest()
        with self.lock,self.connect() as db:
            db.execute('INSERT INTO calls VALUES(?,?,?,?,?,?)',(j,callid,name,digest,'started',''))
    def finish(self,j,callid,result):
        with self.lock,self.connect() as db:
            db.execute("UPDATE calls SET status=?,result=? WHERE job=? AND callid=?",('uncertain' if isinstance(result,dict) and result.get('error') else 'completed',json.dumps(result,ensure_ascii=False),j,callid))
    def uncertain(self,chat,name,args):
        digest=hashlib.sha256(json.dumps(args,sort_keys=True).encode()).hexdigest()
        with self.lock,self.connect() as db:
            return [x[0] for x in db.execute("SELECT calls.callid FROM calls JOIN jobs ON calls.job=jobs.id WHERE jobs.chat=? AND calls.name=? AND calls.digest=? AND calls.status IN ('uncertain','started')",(chat,name,digest))]
    def recoveries(self,chat=None):
        with self.lock,self.connect() as db:
            db.row_factory=sqlite3.Row
            sql="SELECT * FROM jobs WHERE (status='interrupted' OR id IN (SELECT job FROM calls WHERE status='uncertain'))"; args=()
            if chat: sql+=' AND chat=?'; args=(chat,)
            rows=[dict(x) for x in db.execute(sql+' ORDER BY updated DESC LIMIT 20',args)]
            for row in rows:
                row['calls']=[dict(x) for x in db.execute('SELECT callid,name,status,result FROM calls WHERE job=?',(row['id'],))]
            return rows

def fit_context(messages,limit,size):
    """Drop only whole old user turns, never part of a tool-call/result chain.
    Full transcript stays in Store; explicit notice avoids pretending omitted facts survived.
    Current user request and all its actions are mandatory. Fail closed if they don't fit.
    """
    out=copy.deepcopy(messages)
    if size(out)<=limit:return out,0
    users=[i for i,m in enumerate(out) if m.get('role')=='user']
    if len(users)<2: raise HarnessLimit('Текущая задача и инструменты не помещаются в контекст. Сократи запрос или увеличь проверенный лимит; история сохранена.')
    removed=0
    while len(users)>1:
        end=users[1]; removed+=end-1
        out=out[:1]+out[end:]
        notice={'role':'system','content':'Часть ранней истории исключена из контекста; полный текст сохранён в чате. Не выдумывай пропущенные решения и факты. Если они нужны, попроси уточнение.'}
        candidate=copy.deepcopy(out)
        candidate[0]['content']+='\n'+notice['content']
        if size(candidate)<=limit:return candidate,removed
        users=[i for i,m in enumerate(out) if m.get('role')=='user']
    raise HarnessLimit('Текущая задача и результаты не помещаются в контекст; история сохранена. Начни новый чат со сводкой.')


def runtime_profile(value=None):
    value=value or {}
    if not isinstance(value,dict) or set(value)-{'contextCap','batch','ubatch','gpuLayers'}: raise ValueError('Invalid local runtime profile')
    out={'batch':128,'ubatch':64,'gpuLayers':None,'contextCap':None,**value}
    for key,low,high in [('batch',1,2048),('ubatch',1,512),('contextCap',1024,262144),('gpuLayers',0,999)]:
        item=out[key]
        if item is None and key in ('contextCap','gpuLayers'):continue
        if isinstance(item,bool) or not isinstance(item,int) or not low<=item<=high:raise ValueError('Invalid runtime profile '+key)
    if out['ubatch']>out['batch']:raise ValueError('ubatch must not exceed batch')
    return out
