"""Explicit independent fixed200 group on the original ReleaseBudget authority.

No network, credentials, Agent launch or separate financial ledger lives here.
Every state transition is performed under the original native file lease.
"""
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal
from datetime import timedelta
import json
import math
import os
from pathlib import Path
import stat
import sys
import time

SCHEMA='buildbench-old-route-group-authorization-v1'
CLAIM_SCHEMA='buildbench-old-route-claim-v1'
RATES={'cache_hit':'0.02','cache_miss':'1','output':'4'}
FP=('pid','proc_start_ticks','boot_id')


class AuthorityBlocked(RuntimeError):
    def __init__(self,code,*,retryable=False,wait_scope=None,details=None):
        self.code=code;self.retryable=retryable;self.wait_scope=wait_scope;self.details=details or {};super().__init__(code)
    def as_dict(self):
        value=dict(code=self.code,retryable=self.retryable)
        if self.wait_scope is not None:value['wait_scope']=self.wait_scope
        value.update(self.details)
        return value


def need(value,code):
    if not value:raise AuthorityBlocked(code)


class Authority:
    def __init__(self,budget,group_ref,process_resolver=None,*,clock=None):
        self.budget=budget
        self.n=sys.modules[type(budget).__module__]
        self.group_ref=deepcopy(group_ref)
        self.process=process_resolver or self.n.process_identity
        self.clock=clock or budget.clock
        self.drain=False
        # This context verifies historical receipts only. It never registers a
        # parallel scheduler, borrows a slot, or changes the native registration.
        group=self._json(group_ref)
        self._json(group['read_lineage_ref'])
        budget._parallel_authorization=deepcopy(group['read_lineage_ref'])

    def _json(self,ref):return self.n.read_json(self.n.checked_reference(ref))[1]
    def _digest(self,value):return self.n.sha(self.n.encoded(value))
    def _fp(self,value):
        need(isinstance(value,dict) and all(k in value for k in FP),'old_route_process_identity_invalid')
        result={k:value[k] for k in FP}
        need(type(result['pid']) is int and result['pid']>0 and type(result['proc_start_ticks']) is int
             and result['proc_start_ticks']>0 and isinstance(result['boot_id'],str) and result['boot_id'],
             'old_route_process_identity_invalid')
        return result
    def _alive(self,identity):
        try:return self._fp(self.process(identity['pid']))==self._fp(identity)
        except (OSError,KeyError,RuntimeError,ValueError):return False
    def _dead(self,identity):
        # Unknown/unreadable is never proof of death. Real native code checks
        # /proc and distinguishes a missing PID/zombie from an I/O failure.
        if self.process==self.n.process_identity:return self.n._process_finished(identity)
        try:return self._fp(self.process(identity['pid']))!=self._fp(identity)
        except (KeyError,ProcessLookupError,FileNotFoundError):return True
        except (OSError,RuntimeError,ValueError):return False
    def _caller(self,identity):
        need(self._fp(self.process())==self._fp(identity) and self._alive(identity),'old_route_actor_changed')
    def _child_of(self,worker,scheduler):
        try:
            words=(Path('/proc')/str(worker['pid'])/'stat').read_text().rsplit(')',1)[1].split()
            return int(words[1])==scheduler['pid']
        except (OSError,ValueError,IndexError):return False
    def _self_source(self,ref):
        need(self.n.checked_reference(ref)==Path(__file__).resolve(),'old_route_authority_source_changed')
    def _agent_identity(self,ref):
        self.n.checked_reference(ref);return ref['sha256']

    @contextmanager
    def lease(self,drain=False):
        need(type(drain) is bool,'old_route_lease_mode_invalid')
        group=self._json(self.group_ref)
        end=time.monotonic()+(120 if drain else 30)
        while True:
            context=self.budget.lease(self.n.RUNNER_OWNER,successor_authorization_sha256=group['successor_grant_sha256'],drain_only=drain)
            try:
                context.__enter__();break
            except self.n.ReleaseBudgetBlocked as error:
                if type(error) is self.n.ReleaseBudgetBlocked and str(error)=='budget lease held by another writer':
                    if time.monotonic()<end:
                        time.sleep(min(.05,max(0,end-time.monotonic())));continue
                    raise AuthorityBlocked('old_route_native_lease_wait_exhausted',retryable=True,wait_scope='native_authority') from None
                if type(error) is self.n.ReleaseBudgetBlocked and str(error)=='shared budget STOP is present' and not drain:
                    raise AuthorityBlocked('old_route_shared_stop') from None
                raise
        try:
            self.drain=drain
            try:
                self._context(self.budget._state(self.n.RUNNER_OWNER,allow_stop=drain))
                yield self
            finally:self.drain=False
        except BaseException:
            context.__exit__(*sys.exc_info());raise
        else:context.__exit__(None,None,None)

    def _context(self,state):
        g=self._json(self.group_ref);n=self.n
        expected=dict(schema=SCHEMA,scope='new_fixed200_R1_same_authority',explicit_human_authorization=True,
            allow_new_group_repeat_R1=True,fixed_denominator=200,max_workers=4,agent_total_seconds=1200,
            authority_id=n.AUTHORITY_ID,period_id=n.INCREMENTAL_PERIOD,authority_lock=str(self.budget.lock_path),
            successor_grant_sha256=state['handoff']['successor_authorization_sha256'],
            native_authorization_sha256=self.budget.identity['authorization_sha256'],effective_combined_cap_cny='200')
        need(not self.budget.legacy_project_gate and all(g.get(k)==v for k,v in expected.items())
             and g['explicit_human_authorization'] is True and g['allow_new_group_repeat_R1'] is True
             and type(g['max_workers']) is int and type(g['agent_total_seconds']) is int,
             'old_route_group_identity_invalid')
        need(isinstance(g.get('group_id'),str) and g['group_id'] and '/' not in g['group_id'] and '\\' not in g['group_id']
             and g['group_id'] not in ('.','..') and isinstance(g.get('experiment_id'),str) and g['experiment_id'],
             'old_route_group_namespace_invalid')
        need(self.budget.issued_at<=n.aware(g['issued_at'])<=n.aware(self.clock()),'old_route_authorization_time_invalid')
        need(n.checked_reference(g['native_writer'])==Path(n.__file__).resolve(),'old_route_native_source_changed')
        self._self_source(g['authority_module'])
        for k in ('gateway_module','runner_module','code_review','authorization_evidence'):n.checked_reference(g[k])
        need(g['budget_amendment']==state.get('budget_cap_amendment',{}).get('authorization')
             and g['legacy_opening_sha256']==self._digest(state['legacy_opening']),'old_route_financial_identity_changed')
        self.budget._parallel_authorization=deepcopy(g['read_lineage_ref'])
        lineage,sources=self.budget._parallel_policy(g['read_lineage_ref'],state)
        need(all(g[k]==lineage[k] for k in ('authority_id','period_id','authority_lock','successor_grant_sha256',
            'native_authorization_sha256','account_identity_sha256','model','budget_amendment','collection','native_writer')),
            'old_route_read_lineage_changed')
        config=self._json(g['config']);freeze=self._json(g['freeze']);collection=self._json(g['collection'])
        cases=config.get('cases',[]);ids=collection.get('fixed_case_ids')
        need(freeze.get('simulation') is False and freeze.get('config')==config and collection.get('fixed_denominator')==200
             and isinstance(ids,list) and len(set(ids))==len(ids)==200
             and len(cases)==200 and [c['case_id'] for c in cases]==ids
             and config.get('experiment_id')==g['experiment_id'] and config.get('model')==g['model'],
             'old_route_fixed200_freeze_changed')
        need(g.get('global_lock')==collection.get('single_dispatcher_lock'),'old_route_original_global_lock_changed')
        need(g['freeze'] not in lineage['freeze_set'] and g['experiment_id'] not in {v[1]['experiment_id'] for v in sources.values()},
             'old_route_not_a_new_experiment')
        agent=self._agent_identity(g['agent_zip'])
        need(agent==lineage['agent_zip_sha256']==config.get('agent',{}).get('zip',{}).get('sha256')
             and all(c.get('original_sha256')==sources[c['case_id']][2].get('original_sha256') for c in cases),
             'old_route_original_inputs_or_agent_changed')
        period=self._json(config['budget']['period_authorization'])
        need(all(period.get(k)==g[k] for k in ('authority_id','period_id','authority_lock','successor_grant_sha256','account_identity_sha256')),
             'old_route_original_period_changed')
        price=self._json(g['pricing'])
        need(price.get('model')==g['model'] and price.get('rates_cny_per_m')==RATES,'old_route_tariff_changed')
        n.aware(price['valid_until'])
        old=g.get('old_unknowns');need(isinstance(old,list) and len(old)==3,'old_route_old_unknown_set_invalid')
        seen=set()
        for target in old:
            key=target['intent_id'];row=state['runner_intents'].get(key,{})
            need(key not in seen and target.get('reservation_cny')==n.money(n.RESERVE_CNY)
                 and row.get('status')=='unknown' and row.get('reserve_cny')==target['reservation_cny']
                 and self._digest(row)==target.get('record_sha256'),'old_route_old_unknown_changed')
            request=self._json(target['stage_request'])
            need(request.get('case_id')==target['case_id'] and request.get('task_id')==target['task_id']
                 and self._digest(request)==target['request_sha256']==row.get('intent',{}).get('stage_sha256')
                 and request.get('experiment_id')!=g['experiment_id'],'old_route_old_unknown_binding_changed')
            for k in ('process_exit','closed_stage'):
                doc=self._json(target[k])
                need(doc.get('task_id')==target['task_id'] and doc.get('request_sha256')==target['request_sha256'],
                     'old_route_old_terminal_changed')
            seen.add(key)
        if 'cash_opening' in g:self._cash_opening_static(g)
        return g,config

    def _cash_opening_static(self,g):
        """Only hash-bound immutable evidence is cached, for this Native lease."""
        reference=g['cash_opening'];n=self.n
        cache_var=getattr(n,'_LEASE_EVIDENCE',None);cache=cache_var.get() if cache_var is not None else None
        policies=cache.setdefault('old_route_cash_openings',{}) if cache is not None else {}
        key=self._digest(dict(group=self.group_ref,opening=reference))
        if key in policies:
            item=policies[key]
            for ref in item['references']:n.checked_reference(ref)
            need(item['issued_at']<=n.aware(self.clock()),'old_route_cash_opening_time_invalid')
            return item
        opening=self._json(reference)
        fields=('group_id','experiment_id','config','freeze','authority_id','period_id','authority_lock',
            'native_authorization_sha256','successor_grant_sha256','account_identity_sha256','model',
            'native_writer','authority_module','authorization_evidence')
        need(opening.get('schema')=='buildbench-old-route-cash-opening-v1'
             and opening.get('scope')=='net_balance_opening_with_full_unresolved_holds'
             and opening.get('explicit_human_authorization') is True
             and all(opening.get(k)==g[k] for k in fields),'old_route_cash_opening_binding_invalid')
        references=[reference]+[opening[k] for k in ('native_snapshot','runner_settled_index','release_ledger','opening_balance')]
        snapshot=self._json(opening['native_snapshot']);index=self._json(opening['runner_settled_index'])
        balance=self._json(opening['opening_balance']);release=self._json(opening['release_ledger'])
        need(all(snapshot.get(k)==v for k,v in self.budget.identity.items())
             and snapshot.get('lock')==self.budget._binding(self.budget._fd)
             and snapshot.get('owner')==n.RUNNER_OWNER
             and snapshot.get('handoff',{}).get('successor_authorization_sha256')==g['successor_grant_sha256'],
             'old_route_cash_opening_snapshot_identity_changed')
        need(Path(n.checked_reference(opening['release_ledger']))==self.budget.release_ledger
             and opening['release_ledger']['sha256']==snapshot['handoff']['release_ledger_sha256'],
             'old_route_cash_opening_release_changed')
        snapshot_at=n.aware(opening['snapshot_observed_at']);observed=n.aware(balance['observed_at']);issued=n.aware(opening['issued_at'])
        need(self.budget.issued_at<=snapshot_at<=observed<=issued<=n.aware(g['issued_at'])<=n.aware(self.clock()),
             'old_route_cash_opening_time_invalid')
        need(balance.get('source')=='authenticated_read_only_provider_api' and balance.get('currency')=='CNY'
             and balance.get('account_identity_sha256')==g['account_identity_sha256'] and balance.get('model')==g['model']
             and n.amount(balance.get('cash_cny'))==n.amount(opening['opening_net_cash_cny']),
             'old_route_cash_opening_balance_invalid')
        source_rows=snapshot.get('runner_intents');need(isinstance(source_rows,dict),'old_route_cash_opening_snapshot_invalid')
        need(not any(r.get('status') in ('reserved','sending') for r in source_rows.values()),'old_route_cash_opening_not_idle')
        need({k for k,r in source_rows.items() if r.get('status')=='unknown'}=={r['intent_id'] for r in g['old_unknowns']},
             'old_route_cash_opening_unknown_set_changed')
        need(all(e.get('status')=='closed' for reg in snapshot.get('old_route_groups',{}).values()
                 for e in reg.get('claims',{}).values()),'old_route_cash_opening_claim_not_closed')
        settled={k:r for k,r in source_rows.items() if r.get('status')=='settled'}
        need(index.get('schema')=='buildbench-old-route-cash-opening-settled-index-v1'
             and index.get('snapshot_sha256')==opening['native_snapshot']['sha256']
             and isinstance(index.get('rows'),dict) and set(index['rows'])==set(settled),
             'old_route_cash_opening_settled_index_changed')
        for rid,row in settled.items():
            need(index['rows'][rid]==dict(row_sha256=self._digest(row),actual_cny=row['actual_cny']),
                 'old_route_cash_opening_settled_index_changed')
        runner_spent,runner_held=self.budget._runner_totals(snapshot)
        release_spent,release_held,_,_=self.budget._release_totals(snapshot)
        need(release_held==0 and runner_spent==n.amount(index['runner_spent_cny'])==n.amount(opening['opening_runner_spent_cny'])
             and release_spent==n.amount(opening['opening_release_spent_cny']), 'old_route_cash_opening_amount_changed')
        item=dict(opening=opening,snapshot=snapshot,index=index,references=references,issued_at=issued,
            runner_spent=runner_spent,release_spent=release_spent,net_cash=n.amount(opening['opening_net_cash_cny']))
        policies[key]=item
        return item

    def _validate_cash_opening(self,state,g,fees):
        item=self._cash_opening_static(g);snapshot=item['snapshot'];n=self.n
        need(snapshot['legacy_opening']==state['legacy_opening'] and snapshot['handoff']==state['handoff']
             and snapshot.get('budget_cap_amendment')==state.get('budget_cap_amendment'),
             'old_route_cash_opening_original_authority_changed')
        for reg in snapshot.get('old_route_groups',{}).values():
            need(self._dead(reg['scheduler']) and all(self._dead(e['claim']['worker']) for e in reg.get('claims',{}).values()),
                 'old_route_cash_opening_old_process_live_or_unknown')
        old_parallel=snapshot.get('parallel_admission')
        if old_parallel:
            need(self._dead(old_parallel['scheduler']) and all(self._dead(e['claim']['worker']) for e in old_parallel.get('claims',{}).values()),
                 'old_route_cash_opening_old_process_live_or_unknown')
        for rid,record in item['index']['rows'].items():
            need(rid in state['runner_intents'] and self._digest(state['runner_intents'][rid])==record['row_sha256'],
                 'old_route_cash_opening_original_settled_row_changed')
        current_runner=n.amount(fees['runner_spent_cny']);current_release=n.amount(fees['release_spent_cny'])
        need(current_runner>=item['runner_spent'] and current_release==item['release_spent'],
             'old_route_cash_opening_spending_went_backwards')
        return item

    def _cash_basis(self,state,g,fees,cash=None):
        """Project fees just audited by _facts in this exclusive lease.

        prepare_send's readback proves its old rows remain unchanged, so its
        second cash check need not hash the opening history for a second time.
        """
        n=self.n
        if 'cash_opening' not in g:
            return dict(schema='buildbench-old-route-cash-basis-v1',mode='legacy_conservative',cash_opening=None,
                cash_admission_known=cash is not None,cash_effective_cny=None if cash is None else n.money(cash),
                cash_commitments_cny=fees['total_cash_commitments_cny'])
        item=self._cash_opening_static(g)
        delta=n.amount(fees['runner_spent_cny'])+n.amount(fees['release_spent_cny'])-item['runner_spent']-item['release_spent']
        need(delta>=0,'old_route_cash_opening_spending_went_backwards')
        upper=item['net_cash']-max(Decimal(0),delta)
        commitments=sum((n.amount(fees[k]) for k in ('legacy_account_commitments_cny','runner_reserved_cny','release_reserved_cny')),Decimal(0))
        return dict(schema='buildbench-old-route-cash-basis-v1',mode='opening_net_cash',cash_opening=deepcopy(g['cash_opening']),
            cash_admission_known=cash is not None,opening_net_cash_cny=n.money(item['net_cash']),
            opening_runner_spent_cny=n.money(item['runner_spent']),opening_release_spent_cny=n.money(item['release_spent']),
            local_spent_since_opening_cny=n.money(delta),opening_minus_since_spent_cny=n.money(upper),
            fresh_net_cash_cny=None if cash is None else n.money(cash),
            cash_effective_cny=None if cash is None else n.money(min(cash,upper)),cash_commitments_cny=n.money(commitments))

    def _state(self,*,write=False,drain=False):
        need(not write or not (self.budget._observe_only or self.budget._reconcile_only),'old_route_observation_write_forbidden')
        need(not write or not (self.drain or self.budget._drain_only) or drain,'old_route_drain_dispatch_forbidden')
        state=self.budget._state(self.n.RUNNER_OWNER,allow_stop=drain)
        g,config=self._context(state)
        return state,g,config

    def _registration(self,state,g):
        r=state.get('old_route_groups',{}).get(g['group_id'])
        need(isinstance(r,dict) and r.get('group_authorization')==self.group_ref and r.get('schema')=='buildbench-old-route-group-registration-v1',
             'old_route_group_not_registered')
        return r

    def _facts(self,state,g):
        self.budget._validated_runner_isolations(state)
        if state.get('parallel_admission') is not None:
            self.budget._parallel_registration(state,live=False)
        release_spent,release_held,_,stopped=self.budget._release_totals(state)
        runner_spent,runner_held=self.budget._runner_totals(state)
        cap=self.budget._effective_combined_cap(state)
        total=release_spent+release_held+runner_spent+runner_held
        legacy=self.budget.legacy_account_commitments()
        need(total<=cap and cap==Decimal(200),'old_route_shared_cap_exceeded')
        fees={k:self.n.money(v) for k,v in dict(release_spent_cny=release_spent,release_reserved_cny=release_held,
            runner_spent_cny=runner_spent,runner_reserved_cny=runner_held,legacy_account_commitments_cny=legacy,
            total_current_period_obligations_cny=total,total_cash_commitments_cny=legacy+total,
            effective_combined_cap_cny=cap,combined_remaining_cny=cap-total).items()}
        old={v['intent_id'] for v in g['old_unknowns']}
        foreign=[]
        for key,row in state['runner_intents'].items():
            if row['status'] in ('reserved','sending','unknown') and key not in old:
                if row.get('old_route_group')!=self.group_ref:foreign.append(key)
                else:
                    reg=self._registration(state,g);entry=reg['claims'].get(row.get('old_route_claim_id'),{})
                    need(entry and row.get('old_route_claim')==entry['claim_ref'] and row['intent']['stage_sha256']==entry['claim']['request_sha256'],
                         'old_route_row_owner_changed')
                    if row['status'] in ('reserved','sending') and (entry['status']!='active' or not self._alive(entry['claim']['worker'])):
                        foreign.append(key)
        allowed=not (stopped or release_held or foreign or (self.budget.root/'STOP').exists())
        if 'cash_opening' in g:self._validate_cash_opening(state,g,fees)
        return fees,allowed,foreign

    def register(self,scheduler_identity,*,expected_state_sha256):
        with self.budget._state_guard:
            state,g,config=self._state(write=True);self._caller(scheduler_identity)
            need(self.n._owns_global_flock(g['global_lock']),'old_route_global_lock_required')
            cap=self._json(g['budget_amendment'])
            writers=[str(Path(self._json(r)['config']['hosted_rounds']['batch_root'])/'writer.lock') for r in cap['freeze_set']]
            need(g['old_writer_locks']==writers and len(set(writers))==3
                 and all(self.n._owns_global_flock(p) for p in writers),'old_route_old_writer_locks_required')
            existing=state.get('old_route_groups',{}).get(g['group_id'])
            if existing:
                need(existing['group_authorization']==self.group_ref and existing['scheduler']==self._fp(scheduler_identity),
                     'old_route_registration_already_owned')
                return deepcopy(existing)
            need(self.n.file_reference(self.budget.state_path)['sha256']==expected_state_sha256,'old_route_registration_state_changed')
            _,allowed,foreign=self._facts(state,g)
            need(allowed and not foreign,'old_route_original_authority_not_idle')
            old=state.get('parallel_admission')
            if old:
                need(self._dead(old['scheduler']) and all(self._dead(e['claim']['worker']) for e in old.get('claims',{}).values()),
                     'old_route_old_source_still_live')
            for previous in state.get('old_route_groups',{}).values():
                need(self._dead(previous['scheduler']) and not any(e['status']=='active' for e in previous['claims'].values()),
                     'old_route_prior_group_still_active')
            # Native snapshot validates the original cap and all historical v1/
            # v2 isolation receipts using the explicit read-only source lineage.
            self.budget.snapshot()
            record=dict(schema='buildbench-old-route-group-registration-v1',group_authorization=self.group_ref,
                group_id=g['group_id'],scheduler=self._fp(scheduler_identity),registered_at=self.n.aware(self.clock()).isoformat(),claims={})
            state.setdefault('old_route_groups',{})[g['group_id']]=record
            self.n.write_state(self.budget.state_path,state);return deepcopy(record)

    def _request(self,g,config,request):
        need(isinstance(request,dict) and request.get('schema')=='buildbench-validation-stage-request-v1'
             and request.get('experiment_id')==g['experiment_id'] and request.get('freeze_sha256')==g['freeze']['sha256']
             and request.get('round')==1 and type(request['round']) is int and request.get('stage')=='agent'
             and request.get('agent_total_seconds')==1200 and request.get('previous_candidate') is None
             and request.get('feedback') is None and request.get('history')==[], 'old_route_stage_identity_invalid')
        case=next((c for c in config['cases'] if c['case_id']==request.get('case_id')),None)
        need(case is not None and request.get('original_sha256')==request.get('input_candidate_sha256')==case['original_sha256']
             and request.get('task_id')==self._digest({k:v for k,v in request.items() if k!='task_id'})[:32],
             'old_route_stage_input_changed')

    def claim(self,stage_request,worker_identity,scheduler_identity):
        with self.budget._state_guard:
            state,g,config=self._state(write=True);r=self._registration(state,g)
            self._caller(worker_identity)
            need(r['scheduler']==self._fp(scheduler_identity) and self._alive(scheduler_identity)
                 and self._child_of(worker_identity,scheduler_identity),'old_route_scheduler_or_worker_changed')
            self._request(g,config,stage_request)
            _,allowed,_=self._facts(state,g);need(allowed,'old_route_dispatch_blocked')
            digest=self._digest(stage_request)
            need(not any(any(e['claim'][k]==v for k,v in dict(case_id=stage_request['case_id'],task_id=stage_request['task_id'],request_sha256=digest).items())
                         or (e['status']=='active' and e['claim']['worker']==self._fp(worker_identity)) for e in r['claims'].values()),
                 'old_route_case_task_request_already_claimed')
            need(sum(e['status']=='active' for e in r['claims'].values())<4,'old_route_claim_capacity')
            need(not any(row.get('intent',{}).get('stage_sha256')==digest for row in state['runner_intents'].values()),'old_route_stage_previously_dispatched')
            body=dict(schema=CLAIM_SCHEMA,group_id=g['group_id'],group_sha256=self.group_ref['sha256'],case_id=stage_request['case_id'],
                task_id=stage_request['task_id'],request_sha256=digest,scheduler=r['scheduler'],worker=self._fp(worker_identity),stage_request=deepcopy(stage_request))
            body['claim_id']=self._digest(body)
            directory=self.budget.root/'old-route-claims';directory.mkdir(mode=0o700,exist_ok=True)
            path=directory/(body['claim_id']+'.json')
            if path.exists():need(self.n.read_json(path)[1]==body,'old_route_claim_artifact_changed')
            else:self.n.write_state(path,body)
            ref=self.n.file_reference(path)
            r['claims'][body['claim_id']]=dict(claim=body,claim_ref=ref,status='active',claimed_at=self.n.aware(self.clock()).isoformat())
            self.n.write_state(self.budget.state_path,state);return ref

    def _claim(self,state,g,ref,request=None,*,dispatch=False):
        r=self._registration(state,g);body=self._json(ref)
        need(body.get('schema')==CLAIM_SCHEMA and body.get('claim_id')==self._digest({k:v for k,v in body.items() if k!='claim_id'}),
             'old_route_claim_hash_invalid')
        e=r['claims'].get(body['claim_id'])
        need(e and e['claim_ref']==ref and e['claim']==body and body['group_sha256']==self.group_ref['sha256']
             and body['scheduler']==r['scheduler'] and body['request_sha256']==self._digest(body['stage_request'])
             and (request is None or request==body['stage_request']),'old_route_claim_not_registered')
        self._caller(body['worker'])
        if dispatch:need(e['status']=='active' and self._alive(r['scheduler']),'old_route_claim_or_scheduler_inactive')
        return body,e

    def validate_claim(self,group_ref,claim_ref,stage_request):
        need(group_ref==self.group_ref,'old_route_group_reference_changed')
        state,g,config=self._state();self._request(g,config,stage_request)
        return deepcopy(self._claim(state,g,claim_ref,stage_request,dispatch=True)[0])

    def snapshot(self,group_ref=None,claim_ref=None,*,fresh_account=None):
        need(group_ref is None or group_ref==self.group_ref,'old_route_group_reference_changed')
        state,g,_=self._state(drain=self.drain);self._registration(state,g)
        fees,allowed,foreign=self._facts(state,g)
        if claim_ref is not None:
            body,e=self._claim(state,g,claim_ref)
            allowed=allowed and e['status']=='active' and self._alive(body['scheduler']) and not any(
                row.get('old_route_claim')==claim_ref and row['status']=='unknown' for row in state['runner_intents'].values())
        requests={k:{x:deepcopy(v) for x,v in row.items() if x!='funding_observation'} for k,row in state['runner_intents'].items()}
        cash=None
        if fresh_account is not None:
            a=fresh_account;now=self.n.aware(self.clock())
            need(a.get('source')=='authenticated_read_only_provider_api' and a.get('currency')=='CNY'
                 and a.get('model')==g['model'] and a.get('account_identity_sha256')==g['account_identity_sha256']
                 and 0<=(now-self.n.aware(a['observed_at'])).total_seconds()<=60,'old_route_fresh_cash_snapshot_invalid')
            cash=self.n.amount(a['cash_cny'])
        basis=self._cash_basis(state,g,fees,cash)
        return dict(period_id=g['period_id'],requests=requests,fees=fees,group_dispatch_allowed=bool(allowed),
            combined_remaining_cny=fees['combined_remaining_cny'],cash_commitments_cny=basis['cash_commitments_cny'],
            cash_effective_cny=basis['cash_effective_cny'],cash_admission_known=basis['cash_admission_known'],cash_basis=basis,
            unowned_open_intent_ids=foreign,group_registration=deepcopy(self._registration(state,g)))

    def _owned(self,state,g,claim_ref,intent_id):
        body,e=self._claim(state,g,claim_ref)
        row=state['runner_intents'].get(intent_id)
        need(row and row.get('old_route_group')==self.group_ref and row.get('old_route_claim')==claim_ref
             and row.get('old_route_claim_id')==body['claim_id'] and row['intent']['stage_sha256']==body['request_sha256'],
             'old_route_request_not_owned')
        return row,body,e

    def _account(self,g,fresh_account,now,max_seconds):
        a=fresh_account;n=self.n
        need(isinstance(a,dict) and a.get('source')=='authenticated_read_only_provider_api' and a.get('currency')=='CNY'
             and a.get('account_identity_sha256')==g['account_identity_sha256'] and a.get('model')==g['model']
             and a.get('rates_cny_per_m')==RATES and 0<=(now-n.aware(a['observed_at'])).total_seconds()<=60
             and n.aware(a['pricing_valid_until'])>=now+timedelta(seconds=math.ceil(max_seconds))
             and n.aware(self._json(g['pricing'])['valid_until'])>=now+timedelta(seconds=math.ceil(max_seconds)),
             'old_route_fresh_account_or_tariff_invalid')
        return n.amount(a['cash_cny'])

    def request_history(self,group_ref,claim_ref,stage_request):
        """Read this stage only. Financial admission still occurs in prepare_send."""
        need(group_ref==self.group_ref,'old_route_group_reference_changed')
        state,g,config=self._state();self._request(g,config,stage_request)
        body,_=self._claim(state,g,claim_ref,stage_request,dispatch=True)
        return {key:{k:deepcopy(v) for k,v in row.items() if k!='funding_observation'}
                for key,row in state['runner_intents'].items()
                if row.get('intent',{}).get('stage_sha256')==body['request_sha256']}

    def _reserve_into(self,state,g,config,claim_ref,stage_request,intent,fresh_account,max_seconds):
        body,e=self._claim(state,g,claim_ref,stage_request,dispatch=True)
        self._request(g,config,stage_request);n=self.n;now=n.aware(self.clock())
        need(type(max_seconds) in (int,float) and 0<max_seconds<=600 and n.offpeak_interval(now,math.ceil(max_seconds)),
             'old_route_request_valley_window_required')
        age=(now-n.aware(e['claimed_at'])).total_seconds()
        need(0<=age and age+max_seconds<=1200,'old_route_case_total_deadline_elapsed')
        n.ReleaseBudget._check_runner_intent(intent['id'],intent)
        need(intent['period_id']==g['period_id'] and intent['stage_sha256']==body['request_sha256']
             and intent['id'] not in state['runner_intents'],'old_route_request_identity_reused')
        need(not any(row.get('old_route_claim')==claim_ref and row['status'] in ('reserved','sending','unknown')
                     for row in state['runner_intents'].values()),'old_route_case_has_open_request')
        need(not any(row.get('intent',{}).get('stage_sha256')==intent['stage_sha256'] and row['intent']['payload_sha256']==intent['payload_sha256']
                     for row in state['runner_intents'].values()),'old_route_payload_already_requested')
        fees,allowed,_=self._facts(state,g);need(allowed,'old_route_dispatch_blocked')
        cash=self._account(g,fresh_account,now,max_seconds)
        basis=self._cash_basis(state,g,fees,cash);cash=Decimal(basis['cash_effective_cny']);commitments=n.amount(basis['cash_commitments_cny'])
        if cash-commitments<n.RESERVE_CNY:
            registration=self._registration(state,g)
            releasable=Decimal(0)
            for other in state['runner_intents'].values():
                if other.get('old_route_group')!=self.group_ref or other.get('old_route_claim')==claim_ref or other['status'] not in ('reserved','sending'):continue
                owner=registration['claims'].get(other.get('old_route_claim_id'),{})
                if owner.get('status')=='active' and self._alive(owner['claim']['worker']):releasable+=n.amount(other['reserve_cny'])
            waitable=(releasable>0 and cash+releasable-commitments>=n.RESERVE_CNY
                and n.amount(fees['combined_remaining_cny'])>=n.RESERVE_CNY)
            raise AuthorityBlocked('old_route_cash_reservations_wait' if waitable else 'old_route_insufficient_cash',
                retryable=waitable,wait_scope='cash_commitments' if waitable else None,
                details=dict(cash_cny=n.money(cash),cash_commitments_cny=n.money(commitments),cash_basis=basis,
                    releasable_live_reservations_cny=n.money(releasable),minimum_reserve_cny=n.money(n.RESERVE_CNY),
                    cap_remaining_cny=fees['combined_remaining_cny'],account_observed_at=fresh_account['observed_at']))
        need(n.amount(fees['combined_remaining_cny'])>=n.RESERVE_CNY,'old_route_shared_cap_exhausted')
        row=dict(status='reserved',reserve_cny=n.money(n.RESERVE_CNY),reserved_at=now.isoformat(),max_seconds=math.ceil(max_seconds),
            intent=deepcopy(intent),old_route_group=self.group_ref,old_route_claim=claim_ref,old_route_claim_id=body['claim_id'],
            funding_observation=deepcopy(fresh_account))
        state['runner_intents'][intent['id']]=row
        return row,fees

    def reserve(self,group_ref,claim_ref,stage_request,intent,fresh_account,max_seconds):
        with self.budget._state_guard:
            need(group_ref==self.group_ref,'old_route_group_reference_changed')
            state,g,config=self._state(write=True)
            row,_=self._reserve_into(state,g,config,claim_ref,stage_request,intent,fresh_account,max_seconds)
            self.n.write_state(self.budget.state_path,state)
            return {k:deepcopy(v) for k,v in row.items() if k!='funding_observation'}

    def prepare_send(self,group_ref,claim_ref,stage_request,intent,fresh_account,max_seconds):
        """Reserve then mark under one original lease, with one historical audit.

        Both states remain durable. Nothing outside this lease can legally alter
        the ledger between them, so the known new hold updates the audited totals
        without repeating historical filesystem walks or copying all old rows.
        """
        with self.budget._state_guard:
            need(group_ref==self.group_ref,'old_route_group_reference_changed')
            state,g,config=self._state(write=True)
            row,fees=self._reserve_into(state,g,config,claim_ref,stage_request,intent,fresh_account,max_seconds)
            n=self.n;n.write_state(self.budget.state_path,state)
            persisted=self.budget._state(n.RUNNER_OWNER)
            need(persisted==state,'old_route_reserved_state_changed')
            self._context(persisted)
            _,entry=self._claim(persisted,g,claim_ref,stage_request,dispatch=True)
            now=n.aware(self.clock())
            need(not (self.budget.root/'STOP').exists() and not self.budget._release_totals(persisted)[3],
                 'old_route_dispatch_blocked')
            need(0<=(now-n.aware(entry['claimed_at'])).total_seconds()<1200
                 and 0<=(now-n.aware(row['reserved_at'])).total_seconds()<row['max_seconds']
                 and n.offpeak_interval(now,row['max_seconds']),'old_route_sending_not_admitted')
            cash=self._account(g,fresh_account,now,row['max_seconds'])
            # The original audit excludes our new hold. Add precisely that one
            # reserve; spending and the upper-bound cash have not changed here.
            basis=self._cash_basis(persisted,g,fees,cash)
            need(Decimal(basis['cash_effective_cny'])>=n.amount(basis['cash_commitments_cny'])+n.RESERVE_CNY,'old_route_insufficient_cash')
            need(n.amount(fees['combined_remaining_cny'])>=n.RESERVE_CNY,'old_route_shared_cap_exhausted')
            row=persisted['runner_intents'][intent['id']]
            need(row['status']=='reserved' and row['intent']==intent,'old_route_reservation_not_durable')
            row.update(status='sending',sent_at=now.isoformat())
            n.write_state(self.budget.state_path,persisted)
            return {k:deepcopy(v) for k,v in row.items() if k!='funding_observation'}

    def mark_sending(self,group_ref,claim_ref,intent_id):
        with self.budget._state_guard:
            need(group_ref==self.group_ref,'old_route_group_reference_changed');state,g,_=self._state(write=True)
            row,body,e=self._owned(state,g,claim_ref,intent_id);self._claim(state,g,claim_ref,dispatch=True)
            now=self.n.aware(self.clock());fees,allowed,_=self._facts(state,g)
            need(0<=(now-self.n.aware(e['claimed_at'])).total_seconds()<1200,'old_route_case_total_deadline_elapsed')
            need(allowed and row['status']=='reserved' and 0<=(now-self.n.aware(row['reserved_at'])).total_seconds()<row['max_seconds']
                 and self.n.offpeak_interval(now,row['max_seconds']),'old_route_sending_not_admitted')
            cash=self._account(g,row['funding_observation'],now,row['max_seconds'])
            basis=self._cash_basis(state,g,fees,cash)
            need(Decimal(basis['cash_effective_cny'])>=self.n.amount(basis['cash_commitments_cny']),'old_route_insufficient_cash')
            row.update(status='sending',sent_at=now.isoformat());self.n.write_state(self.budget.state_path,state)
            return {k:deepcopy(v) for k,v in row.items() if k!='funding_observation'}

    def _response_completed(self,reference,intent_id,row,usage,response_sha256,g,now):
        n=self.n;path=n.checked_reference(reference)
        need(path.is_relative_to(self.budget.root) and path.name=='response-receipt.json'
             and self.budget._safe_owner(path.parent.lstat(),stat.S_ISDIR), 'old_route_response_receipt_not_private')
        for p in (path,path.with_name('upstream-request.json'),path.with_name('upstream-response.raw')):
            info=n.plain(p).lstat()
            need(self.budget._safe_owner(info,stat.S_ISREG) and info.st_nlink==1,'old_route_response_receipt_not_private')
        receipt=self._json(reference)
        need(receipt.get('schema')=='evidence-release-runner-response-v1' and receipt.get('intent_id')==intent_id
             and receipt.get('payload_sha256')==row['intent']['payload_sha256'] and receipt.get('sent_at')==row['sent_at']
             and receipt.get('response_sha256')==response_sha256 and receipt.get('usage')==usage,
             'old_route_response_receipt_binding_invalid')
        raw=path.with_name('upstream-response.raw').read_bytes();wire=path.with_name('upstream-request.json').read_bytes()
        need(n.sha(raw)==response_sha256 and n.sha(wire)==row['intent']['payload_sha256'],'old_route_response_receipt_raw_changed')
        body=json.loads(raw)
        need(isinstance(body,dict) and isinstance(body.get('id'),str) and body['id']
             and body.get('model') in ('deepseek-flash',g['model']['version'])
             and n.valid_usage(body.get('usage'),row['intent']['output_token_limit'])==usage,
             'old_route_response_receipt_body_invalid')
        completed=n.aware(receipt.get('completed_at'))
        need(n.aware(row['sent_at'])<=completed<=now,'old_route_response_receipt_time_invalid')
        return completed

    def _drain(self,action,group_ref,claim_ref,intent_id,usage=None,response_sha256=None,response_receipt=None):
        with self.budget._state_guard:
            need(group_ref==self.group_ref,'old_route_group_reference_changed');state,g,_=self._state(write=True,drain=True)
            row,body,e=self._owned(state,g,claim_ref,intent_id);n=self.n
            if action=='settle':
                need(row['status']=='sending' and isinstance(response_sha256,str) and n.SHA256.fullmatch(response_sha256),
                     'old_route_settlement_identity_invalid')
                now=n.aware(self.clock())
                completed=now if response_receipt is None else self._response_completed(response_receipt,intent_id,row,usage,response_sha256,g,now)
                self.budget._settle_runner_row(state,row,usage,response_sha256,n.aware(row['sent_at']),completed,write=False)
                if response_receipt is not None:row['response_receipt']=deepcopy(response_receipt)
            elif action=='unknown':
                need(row['status'] in ('reserved','sending'),'old_route_request_not_open');row['status']='unknown'
            else:
                need(row['status']=='reserved' and 'sent_at' not in row,'old_route_sent_request_cannot_cancel')
                row.update(status='canceled',canceled_at=n.aware(self.clock()).isoformat())
            n.write_state(self.budget.state_path,state);return {k:deepcopy(v) for k,v in row.items() if k!='funding_observation'}
    def settle(self,group_ref,claim_ref,intent_id,usage,response_sha256,*,response_receipt=None):
        return self._drain('settle',group_ref,claim_ref,intent_id,usage,response_sha256,response_receipt)
    def unknown(self,group_ref,claim_ref,intent_id):return self._drain('unknown',group_ref,claim_ref,intent_id)
    def cancel(self,group_ref,claim_ref,intent_id):return self._drain('cancel',group_ref,claim_ref,intent_id)

    def finish_claim(self,claim_ref,terminal_ref):
        with self.budget._state_guard:
            state,g,config=self._state(write=True,drain=True);body,e=self._claim(state,g,claim_ref)
            if e['status']=='closed':
                need(e['terminal']==terminal_ref,'old_route_terminal_changed');self._json(terminal_ref)
                return dict(schema='buildbench-old-route-claim-finished-v1',claim_ref=claim_ref,terminal=terminal_ref,status='closed')
            terminal=self._json(terminal_ref)
            need(terminal.get('schema')=='buildbench-old-route-case-terminal-v1' and terminal.get('claim_ref')==claim_ref
                 and all(terminal.get(k)==body[k] for k in ('case_id','task_id','request_sha256')),'old_route_terminal_binding_invalid')
            rows=[row for row in state['runner_intents'].values() if row.get('old_route_claim')==claim_ref]
            need(not any(row['status'] in ('reserved','sending') for row in rows),'old_route_requests_not_terminal')
            if terminal.get('execution_state')=='exited':
                exit=self._json(terminal['process_exit']);need(all(exit.get(k)==body[k] for k in ('task_id','request_sha256'))
                    and type(exit.get('exit_code')) is int and type(exit.get('timed_out')) is bool,'old_route_process_exit_invalid')
                cleanup=self._json(exit['cleanup']);start=self._json(exit['process_start'])
                need(cleanup.get('state')=='closed' and all(cleanup.get(k)==body[k] and start.get(k)==body[k] for k in ('task_id','request_sha256'))
                     and self._dead(self._fp(start)) and self.n._parallel_process_groups_finished([self._fp(start)]),
                     'old_route_process_cleanup_not_proved')
            else:
                need(terminal.get('execution_state')=='not_started' and terminal.get('process_exit') is None and not rows,
                     'old_route_not_started_has_dispatch')
                path=Path(self.n.checked_reference(terminal_ref)).parent/'workspace/output/process-intent.json'
                need(not os.path.lexists(path),'old_route_agent_process_intent_exists')
            stage=terminal.get('stage');closed=terminal.get('closed_stage')
            if terminal['execution_state']=='exited' or stage is not None or closed is not None:
                stage_body=self._json(stage);closed_body=self._json(closed)
                need(stage['sha256']==closed['sha256'] and stage['bytes']==closed['bytes'] and stage['path']!=closed['path']
                     and stage_body==closed_body==dict(schema='buildbench-old-route-stage-v1',group=self.group_ref,claim=claim_ref,
                         request=body['stage_request'],request_sha256=body['request_sha256']), 'old_route_local_stage_not_closed')
            e.update(status='closed',terminal=terminal_ref,closed_at=self.n.aware(self.clock()).isoformat())
            self.n.write_state(self.budget.state_path,state)
            return dict(schema='buildbench-old-route-claim-finished-v1',claim_ref=claim_ref,terminal=terminal_ref,status='closed')


OldRouteAuthority=Authority
