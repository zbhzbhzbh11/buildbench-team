import contextlib, decimal, json, os, pathlib, tempfile, uuid
D=decimal.Decimal
class BudgetExceeded(Exception):pass
class Ledger:
    def __init__(self,path,limit=30):
        self.path=pathlib.Path(path);self.limit=D(str(limit));self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.lock():
            if not self.path.exists():self.save({'schema':'evident.budget.v1','limit_cny':float(self.limit),'records':[]})
            self.load()
    @contextlib.contextmanager
    def lock(self):
        with open(str(self.path)+'.lock','a+b') as f:
            if os.name=='nt':
                import msvcrt
                f.seek(0);f.write(b'0');f.flush();f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_LOCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX)
            try:yield
            finally:
                if os.name=='nt':f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
                else:fcntl.flock(f,fcntl.LOCK_UN)
    def load(self):
        v=json.loads(self.path.read_text())
        if D(str(v['limit_cny']))!=self.limit:raise ValueError('ledger_limit_mismatch')
        return v
    def save(self,v):
        fd,p=tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(v,f,ensure_ascii=False,indent=2,allow_nan=False);f.flush();os.fsync(f.fileno())
            os.replace(p,self.path)
        finally:
            if os.path.exists(p):os.unlink(p)
    def summary(self):
        v=self.load();spent=sum((D(str(x['cost_cny'])) for x in v['records'] if x['status']=='settled'),D(0))
        reserved=sum((D(str(x['reservation_cny'])) for x in v['records'] if x['status']!='settled'),D(0))
        unpriced=[x for x in v['records'] if x['status']=='unpriced']
        return {'spent_cny':float(spent),'reserved_cny':float(reserved),'remaining_cny':float(self.limit-spent-reserved),'http_calls':len(v['records']),
                'unpriced_http_calls':len(unpriced),'cost_complete':all(x['status']=='settled' for x in v['records'])}
    def record_unpriced(self,stage,model):
        with self.lock():
            v=self.load();ticket=uuid.uuid4().hex
            v['records'].append({'id':ticket,'stage':stage,'model':model,'status':'unpriced',
                                 'reservation_cny':0,'cost_cny':None,'usage':None})
            self.save(v);return ticket
    def attach_unpriced_usage(self,ticket,usage):
        with self.lock():
            v=self.load();row=next(x for x in v['records'] if x['id']==ticket)
            if row['status']!='unpriced':raise ValueError('not_unpriced_request')
            if isinstance(usage,dict) and all(type(usage.get(k))==int and usage[k]>=0 for k in ('input_tokens','output_tokens')):
                row['usage']=usage
            self.save(v)
    def attach_usage_facts(self,ticket,facts):
        with self.lock():
            v=self.load();row=next(x for x in v['records'] if x['id']==ticket)
            if row.get('usage_facts') is not None and row['usage_facts']!=facts:raise ValueError('usage_facts_conflict')
            row['usage_facts']=facts
            self.save(v)
    def reserve(self,amount,stage):
        amount=D(str(amount))
        if not amount.is_finite() or amount<=0:raise ValueError('invalid_reservation')
        with self.lock():
            if amount>D(str(self.summary()['remaining_cny'])):raise BudgetExceeded('model_budget_insufficient')
            v=self.load();ticket=uuid.uuid4().hex
            v['records'].append({'id':ticket,'stage':stage,'reservation_cny':float(amount),'status':'unsettled'})
            self.save(v);return ticket
    def settle(self,ticket,cost,usage):
        cost=D(str(cost))
        with self.lock():
            v=self.load();row=next(x for x in v['records'] if x['id']==ticket)
            if row['status']=='settled':raise ValueError('already_settled')
            if not cost.is_finite() or cost<0 or cost>D(str(row['reservation_cny'])):raise ValueError('usage_exceeds_reservation')
            row.update(status='settled',cost_cny=float(cost),usage=usage);self.save(v)
