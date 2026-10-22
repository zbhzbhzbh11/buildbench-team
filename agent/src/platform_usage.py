"""Platform-managed usage journal; no personal CNY limits or fabricated prices."""
from copy import deepcopy
import uuid
from .budget import _Store,_usage,STAGES
from .common import BudgetError


class PlatformLedger:
    def __init__(self,path):
        self.store=_Store(path)
        with self.store.lock():
            data=self.store.read()
            if data is None:self.store.write({'schema_version':'platform-usage.1','ledger_id':uuid.uuid4().hex,'records':[]})
            else:self._validate(data)

    @property
    def identity(self):
        with self.store.lock():return self._validate(self.store.read())['ledger_id']

    @staticmethod
    def _validate(data):
        if not isinstance(data,dict) or data.get('schema_version')!='platform-usage.1' or not isinstance(data.get('records'),list):
            raise BudgetError('platform_usage_corrupt')
        seen=set()
        for r in data['records']:
            if (not isinstance(r,dict) or not isinstance(r.get('id'),str) or r['id'] in seen or
                    r.get('provider')!='organizer' or r.get('stage') not in STAGES or type(r.get('settled')) is not bool or
                    r.get('usage') is not None and _usage(r['usage']) is None):raise BudgetError('platform_usage_corrupt')
            seen.add(r['id'])
        return data

    def preview(self,provider,stage,input_bytes,max_output,*_):
        if provider!='organizer' or stage not in STAGES or type(input_bytes) is not int or input_bytes<0:
            raise ValueError('invalid_platform_reservation')
        return {'fits':True,'code':None,'reserved_cny':None,'remaining_cny':None}

    def reserve(self,provider,stage,input_bytes,max_output,*args):
        self.preview(provider,stage,input_bytes,max_output,*args)
        with self.store.lock():
            data=self._validate(self.store.read());ident=uuid.uuid4().hex
            data['records'].append({'id':ident,'provider':provider,'stage':stage,'input_bytes':input_bytes,
                'max_output':max_output,'settled':False,'usage':None,'error':None})
            self.store.write(data);return ident

    def cancel_unsent(self,ident):
        with self.store.lock():
            data=self._validate(self.store.read());r=next((r for r in data['records'] if r['id']==ident),None)
            if r is None or r['settled']:raise BudgetError('unknown_or_settled_attempt')
            data['records'].remove(r);self.store.write(data)

    def settle(self,ident,usage=None,error=None):
        with self.store.lock():
            data=self._validate(self.store.read());r=next((r for r in data['records'] if r['id']==ident),None)
            if r is None or r['settled']:raise BudgetError('unknown_or_settled_attempt')
            r.update(settled=True,usage=_usage(usage),error='model_access_failed' if error else None)
            self.store.write(data);return deepcopy(r)

    def summary(self):
        with self.store.lock():data=self._validate(self.store.read())
        return {'attempts':len(data['records']),'cost_cny':None,'accounting':'platform_managed',
                'unknown_attempts':sum(r['usage'] is None for r in data['records']),
                'budget_exhausted':False,'records':deepcopy(data['records'])}
