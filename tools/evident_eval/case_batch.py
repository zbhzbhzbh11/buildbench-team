"""Frozen serial Case management with at-most-once external stage intents.

Default CLI actions are free and read-only, except creation of a new local
record. The VM adapter is explicit; there is no implicit model/provider factory.
"""
from __future__ import annotations

import argparse
import copy
import fnmatch
import json
import os
import re
from pathlib import Path
import shutil
import uuid

from . import case_catalog as c, build_diagnosis as diagnosis
from .source import save
from .vm_authority import host_lock

RECEIPT='buildbench-task-receipt-v1'
ADMISSION='buildbench-candidate-admission-v1'
REPAIR='buildbench-infrastructure-repair-v1'
TERMINAL={'passed','unchanged','duplicate','no_legal_delivery','agent_error','rounds_exhausted','policy_rejected'}
BLOCKED={'environment_blocked','runner_blocked','undetermined'}


def once(path,value):
    path=c.plain(path)
    if path.exists():
        c.need(c.read(path)==value,'immutable_record_changed:'+str(path));return
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as stream:
        stream.write(c.encoded(value));stream.flush();os.fsync(stream.fileno())


def ref(path):
    path=c.plain(path)
    return dict(path=str(path),bytes=path.stat().st_size,sha256=c.sha(path))


class Batch:
    @classmethod
    def create(cls,run,catalog,policy):
        run=c.plain(Path(run).absolute());freeze=c.snapshot(catalog,policy)
        run.mkdir(parents=True,exist_ok=False)
        once(run/'freeze.json',freeze)
        once(run/'identity.json',dict(schema='buildbench-batch-identity-v1',
            run_id=uuid.uuid4().hex,freeze_sha256=c.digest(freeze)))
        for admission in freeze['admission']['cases']:
            state=dict(schema='buildbench-case-state-v1',case_id=admission['case_id'],
                freeze_sha256=c.digest(freeze),rounds=[],
                state='ready' if admission['status']=='configuration_checked' else 'environment_blocked',
                reason=admission['reason'],configuration_status=admission['status'])
            folder=run/'cases'/c.digest(admission['case_id'])[:16]
            once(folder/'state.json',state)
        return cls(run)

    def __init__(self,run):
        self.run_dir=c.plain(Path(run).absolute())
        self.freeze=c.read(c.plain(self.run_dir/'freeze.json'))
        self.identity=c.read(c.plain(self.run_dir/'identity.json'))
        self.freeze_sha256=c.digest(self.freeze)
        c.need(self.freeze.get('schema')=='buildbench-batch-freeze-v1'
             and self.identity.get('schema')=='buildbench-batch-identity-v1'
             and self.identity['freeze_sha256']==self.freeze_sha256,'batch_freeze_identity_changed')
        self.rows={row['case_id']:row for row in self.freeze['catalog']['cases']}
        c.need(len(self.rows)==len(self.freeze['catalog']['cases']),'batch_duplicate_case')

    def folder(self,cid):
        c.need(cid in self.rows,'case_not_in_frozen_set')
        return self.run_dir/'cases'/c.digest(cid)[:16]

    def case(self,cid):
        value=c.read(c.plain(self.folder(cid)/'state.json'))
        c.need(value.get('schema')=='buildbench-case-state-v1' and value.get('case_id')==cid
             and value.get('freeze_sha256')==self.freeze_sha256,'case_state_identity_changed')
        c.need([row.get('round') for row in value['rounds']]==list(range(1,len(value['rounds'])+1))
             and len(value['rounds'])<=3,'case_round_sequence_changed')
        return value

    def persist(self,value):save(c.plain(self.folder(value['case_id'])/'state.json'),value)

    def request(self,cid,number,stage,candidate=None,attempt=None):
        spec=self.rows[cid]
        value=dict(schema='buildbench-task-request-v1',run_id=self.identity['run_id'],
            freeze_sha256=self.freeze_sha256,case_id=cid,round=number,stage=stage,
            original_tree_sha256=spec['original_tree_sha256'],agent_seconds=1200,
            input_candidate_sha256=candidate['tree_sha256'] if candidate else spec['original_tree_sha256'])
        if stage=='build':value.update(attempt=attempt,environment=copy.deepcopy(spec['build']))
        value['task_id']=c.digest(value)[:32]
        return value

    def task(self,runtime,request):
        directory=self.folder(request['case_id'])/'tasks'/request['task_id']
        intent=directory/'request.json';receipt=directory/'receipt.json'
        if intent.exists():
            c.need(c.read(c.plain(intent))==request,'task_intent_identity_changed')
            # Observe even a saved terminal receipt: process/task/accounting
            # reconciliation must not assume a missing process means failure.
            observed=runtime.observe(request,directory)
        else:
            once(intent,request)
            observed=runtime.perform(request,directory)
        c.need(isinstance(observed,dict),'task_observation_object_required')
        if observed.get('task_id')!=request['task_id']:
            once(directory/('invalid-observation-'+c.digest(observed)+'.json'),observed)
            raise ValueError('task_observation_identity_mismatch')
        if observed.get('state')=='not_started':
            if receipt.exists() or any(directory.glob('invalid-observation-*.json')):
                return dict(state='unknown',task_id=request['task_id'],reason='saved_terminal_external_record_missing',
                            terminal_receipt=ref(receipt))
            c.need(observed.get('verified_not_started') is True and observed.get('processes')==[]
                 and observed.get('ledger_requests')==[],'not_started_requires_process_task_and_ledger_proof')
            observed=runtime.perform(request,directory)
        if observed.get('state')!='completed':
            once(directory/'observations'/(c.digest(observed)+'.json'),observed)
            return observed
        if not (observed.get('schema')==RECEIPT and observed.get('binding')==c.digest(request)
                and observed.get('stage')==request['stage'] and observed.get('processes')==[]):
            once(directory/('invalid-observation-'+c.digest(observed)+'.json'),observed)
            raise ValueError('task_terminal_receipt_binding_mismatch')
        requests=observed.get('ledger_requests')
        c.need(isinstance(requests,list),'ledger_request_reconciliation_required')
        if receipt.exists():
            original=c.read(c.plain(receipt))
            stable=lambda value:{key:item for key,item in value.items() if key!='ledger_requests'}
            c.need(stable(original)==stable(observed),'immutable_terminal_receipt_identity_changed')
        else:once(receipt,observed)
        reconciliation=dict(schema='buildbench-task-reconciliation-v1',task_id=request['task_id'],
            receipt=ref(receipt),ledger_requests=copy.deepcopy(requests),processes=[],state='completed')
        once(directory/'reconciliations'/(c.digest(reconciliation)+'.json'),reconciliation)
        if any(row.get('status')!='settled' for row in requests):
            return dict(state='unknown',task_id=request['task_id'],reason='ledger_requests_unresolved',
                ledger_requests=copy.deepcopy(requests),terminal_receipt=ref(receipt))
        return {**observed,'terminal_receipt':ref(receipt)}

    def verify_candidate(self,value,cid,number):
        c.need(isinstance(value,dict),'candidate_missing')
        roots=[*self.freeze['policy']['allowed_roots'],str(self.run_dir)]
        c.need(value.get('case_id')==cid and value.get('round')==number
             and value.get('original_tree_sha256')==self.rows[cid]['original_tree_sha256'],
             'candidate_identity_mismatch')
        c.need(re.fullmatch('[0-9a-f]{64}',str(value.get('tree_sha256',''))),'candidate_digest_invalid')
        c.need(value.get('replay_verified') is True,'candidate_clean_replay_required')
        paths=value.get('modified_paths')
        c.need(isinstance(paths,list) and value.get('net_modified')==bool(paths),'candidate_modified_paths_required')
        for path in paths:
            c.relative(path)
            c.need(any(path==prefix or (prefix.endswith('/') and path.startswith(prefix))
                       for prefix in self.rows[cid]['allowed_paths']),'candidate_outside_allowed_paths')
        c.need(value.get('policy_status') in ('clean','review_required','rejected'),'candidate_policy_review_required')
        names=[]
        for item in (value['dsc'],*value['source_files']):
            path=c.check_ref(item,roots);c.relative(path.name);names.append(path.name)
        c.need(value['dsc']['path'].endswith('.dsc') and len(set(names))==len(names),'candidate_flat_source_set_invalid')
        proof=c.read(c.check_ref(value['admission'],roots))
        body={k:v for k,v in value.items() if k!='admission'}
        c.need(proof==dict(schema=ADMISSION,candidate=body),'candidate_admission_binding_mismatch')
        if value.get('source_archive'):
            from .vm_posix_archive import validate_archive
            archive=c.check_ref(value['source_archive'],roots)
            validate_archive(archive)
        return value

    def archive_candidate(self,candidate):
        cid=candidate['case_id'];number=candidate['round']
        self.verify_candidate(candidate,cid,number)
        directory=self.folder(cid)/'candidates'/('r%d-%s'%(number,candidate['tree_sha256'][:16]))
        body=dict(schema='buildbench-candidate-archive-v1',candidate_sha256=c.digest(candidate),candidate=candidate)
        if directory.exists():
            c.need(c.read(c.plain(directory/'manifest.json'))==body,'candidate_archive_identity_changed')
            for item in (candidate['dsc'],*candidate['source_files']):
                path=c.plain(directory/Path(item['path']).name)
                c.need(path.is_file() and path.stat().st_size==item['bytes'] and c.sha(path)==item['sha256'],
                       'candidate_archive_file_identity_changed')
            return ref(directory/'manifest.json')
        temporary=directory.with_name(directory.name+'.partial-'+uuid.uuid4().hex)
        temporary.mkdir(parents=True,exist_ok=False)
        once(temporary/'archive-intent.json',dict(candidate_sha256=c.digest(candidate),case_id=cid,round=number))
        # A crash leaves the owned partial directory intact. It is neither a
        # candidate nor a reason to execute the Agent/build again.
        for item in (candidate['dsc'],*candidate['source_files']):
            source=c.plain(item['path']);target=temporary/source.name
            with source.open('rb') as src,target.open('xb') as dest:
                shutil.copyfileobj(src,dest);dest.flush();os.fsync(dest.fileno())
            c.need(target.stat().st_size==item['bytes'] and c.sha(target)==item['sha256'],'archive_copy_identity_changed')
        once(temporary/'manifest.json',body)
        temporary.rename(directory)
        return ref(directory/'manifest.json')

    def _pending(self,state,observed):
        state.update(state='running' if observed.get('state')=='running' else 'undetermined',
                     reason=observed.get('reason','external_task_not_terminal'),observation=observed)
        self.persist(state)

    def run_case(self,cid,runtime):
        state=self.case(cid)
        if state['state'] in TERMINAL or state['configuration_status']!='configuration_checked':return
        if state['state'] in BLOCKED and not state.get('observation') and not state.get('retry_authorization'):
            # A completed, diagnosed build requires an explicit repair record.
            # An interrupted intent/local archive instead resumes observation
            # or copying of the same stage, never an Agent/model replay.
            builds=state['rounds'][-1]['builds'] if state['rounds'] else []
            if builds and builds[-1].get('diagnosis'):return
        c.validate_case(self.rows[cid],self.freeze['policy'])
        while len(state['rounds'])<=3:
            rows=state['rounds']
            if not rows or rows[-1].get('complete'):
                if len(rows)==3:
                    state.update(state='rounds_exhausted',reason='maximum_three_agent_rounds');self.persist(state);return
                prior=rows[-1]['candidate'] if rows else None
                request=self.request(cid,len(rows)+1,'agent',prior)
                rows.append(dict(round=len(rows)+1,agent=dict(request=request),builds=[]))
                state.update(state='running',reason='agent_intent');self.persist(state)
            row=rows[-1];number=row['round']
            if not row.get('candidate'):
                result=self.task(runtime,row['agent']['request']);row['agent']['observation']=result
                if result.get('state')!='completed':self._pending(state,result);return
                row['agent']['receipt']=result['terminal_receipt']
                state.pop('observation',None)
                if result.get('agent_status')!='completed' or result.get('exit_code')!=0:
                    state.update(state='agent_error',reason=result.get('agent_status','agent_execution_error'));self.persist(state);return
                if not result.get('candidate'):
                    state.update(state='no_legal_delivery',reason='no_verified_candidate');self.persist(state);return
                candidate=self.verify_candidate(result['candidate'],cid,number)
                row['candidate']=copy.deepcopy(candidate);self.persist(state)
            candidate=self.verify_candidate(row['candidate'],cid,number)
            if not candidate['net_modified']:
                state.update(state='unchanged',reason='no_net_modification_no_build');self.persist(state);return
            if candidate['policy_status']=='rejected':
                state.update(state='policy_rejected',reason='explicit_policy_violation');self.persist(state);return
            if any(old.get('candidate',{}).get('tree_sha256')==candidate['tree_sha256'] for old in rows[:-1]):
                state.update(state='duplicate',reason='duplicate_candidate_without_new_evidence_no_build');self.persist(state);return
            row['archive']=self.archive_candidate(candidate);self.persist(state)
            builds=row['builds']
            if not builds or state.get('retry_authorization'):
                request=self.request(cid,number,'build',candidate,len(builds)+1)
                builds.append(dict(attempt=len(builds)+1,request=request,
                    repair=state.pop('retry_authorization',None)))
                self.persist(state)
            build=builds[-1]
            result=self.task(runtime,build['request']);build['observation']=result
            if result.get('state')!='completed':self._pending(state,result);return
            state.pop('observation',None);build['receipt']=result['terminal_receipt']
            self.persist(state)
            c.need(result.get('environment')==build['request']['environment'],'build_configuration_mismatch')
            roots=[*self.freeze['policy']['allowed_roots'],str(self.run_dir)]
            for key in ('raw_receipt','log'):c.check_ref(result[key],roots)
            facts=copy.deepcopy(result['facts'])
            c.need(facts.get('log')==Path(result['log']['path']).read_text(encoding='utf-8',errors='replace'),
                   'bound_log_content_mismatch')
            facts['evidence']=[result['raw_receipt'],result['log']]
            build.update(raw_receipt=result['raw_receipt'],log=result['log'],diagnosis=diagnosis.diagnose(facts))
            outcome=build['diagnosis']['category']
            if outcome=='passed':
                artifacts=result.get('artifacts',[])
                for item in artifacts:c.check_ref(item,roots)
                names=[Path(item['path']).name for item in artifacts]
                c.need(all(any(fnmatch.fnmatch(name,pattern) for name in names)
                           for patterns in self.rows[cid]['build']['expected_artifacts'].values() for pattern in patterns),
                       'required_artifact_missing_from_bound_receipt')
                build['artifacts']=artifacts
                if candidate['policy_status']!='clean':
                    state.update(state='undetermined',reason='necessary_policy_review_pending');self.persist(state);return
                state.update(state='passed',reason='complete_local_acceptance_wait_for_official');self.persist(state);return
            if outcome=='source_failure' and build['diagnosis']['trusted_feedback']:
                row['complete']=True;state.update(state='ready',reason='trusted_source_feedback')
                self.persist(state);continue
            state.update(state=outcome,reason='build_diagnosis_pauses_automatic_agent_rounds');self.persist(state);return

    def run(self,runtime):
        with host_lock(self.run_dir/'batch.lock'):
            c.need(not (self.run_dir/'STOP').exists(),'batch_STOP_preserved')
            admission=runtime.admit(self.freeze)
            if isinstance(admission,dict):
                for cid,reason in admission.get('blocked',{}).items():
                    state=self.case(cid)
                    if state['configuration_status']=='configuration_checked' and state['state'] not in TERMINAL:
                        state.update(state='runner_blocked',reason=reason);self.persist(state)
            for cid in self.rows:
                c.need(not (self.run_dir/'STOP').exists(),'batch_STOP_preserved')
                try:self.run_case(cid,runtime)
                except (ValueError,OSError,KeyError,TypeError) as error:
                    state=self.case(cid);state.update(state='runner_blocked',reason=str(error))
                    evidence=[ref(self.run_dir/'freeze.json')]
                    if state['rounds']:
                        last=state['rounds'][-1]
                        stage=last['builds'][-1] if last['builds'] else last['agent']
                        # A build-only input may fail before any task exists;
                        # its explicit not-run Agent marker has no fake request.
                        directory=self.folder(cid)/'tasks'/stage.get('request',{}).get('task_id','not-started')
                        for path in sorted(directory.rglob('*.json')):
                            if path.name in ('request.json','receipt.json','vm-intent.json') or path.name.startswith('invalid-observation-'):
                                try:evidence.append(ref(c.plain(path)))
                                except (ValueError,OSError):pass
                    diagnostic=diagnosis.diagnose(dict(failure_code='configuration_mismatch' if 'configuration_mismatch' in str(error)
                        else 'identity_failed',phase='runner',evidence=evidence,status='runner_error',returncode=None))
                    diagnostic['reasons'].append(str(error));state['runner_diagnosis']=diagnostic
                    diagnostic['uncertainties'].append('Underlying stage outcome is not assumed; raw task files and intent remain available for reconciliation.')
                    self.persist(state)
        return self.export()

    def retry_build(self,cid,evidence):
        with host_lock(self.run_dir/'batch.lock'):
            state=self.case(cid);c.need(state['state'] in BLOCKED and state['rounds'],'blocked_candidate_required')
            row=state['rounds'][-1];c.need(row.get('candidate') and row['builds'],'saved_candidate_and_prior_build_required')
            roots=[*self.freeze['policy']['allowed_roots'],str(self.run_dir)]
            repair=c.read(c.check_ref(evidence,roots))
            c.need(repair.get('schema')==REPAIR and repair.get('freeze_sha256')==self.freeze_sha256
                 and repair.get('case_id')==cid and repair.get('candidate_sha256')==row['candidate']['tree_sha256']
                 and repair.get('expected_environment')==row['builds'][-1]['request']['environment']
                 and repair.get('infrastructure_restored') is True and bool(repair.get('reason')),
                 'infrastructure_repair_identity_mismatch')
            # Unresolved old processes/task requests must first be reconciled;
            # an operator note cannot clear an unknown external stage.
            c.need(not state.get('observation') and row['builds'][-1].get('receipt'),
                   'reconcile_old_build_before_revalidation')
            state.update(state='ready',retry_authorization=evidence);self.persist(state)

    def select_final(self):
        selected={};omitted=[];pending=[]
        for cid in self.rows:
            state=self.case(cid);legal=[]
            if state['state']=='running' or state.get('observation'):
                omitted.append(cid);pending.append(cid);continue
            for row in state['rounds']:
                candidate=row.get('candidate')
                if not candidate or not candidate['net_modified'] or candidate['policy_status']!='clean':continue
                self.verify_candidate(candidate,cid,row['round'])
                roots=[*self.freeze['policy']['allowed_roots'],str(self.run_dir)]
                if not row.get('archive'):
                    if cid not in pending:pending.append(cid)
                    continue
                manifest=c.check_ref(row['archive'],roots)
                expected_directory=self.folder(cid)/'candidates'/('r%d-%s'%(row['round'],candidate['tree_sha256'][:16]))
                c.need(manifest==expected_directory/'manifest.json' and c.read(manifest)==dict(
                    schema='buildbench-candidate-archive-v1',candidate_sha256=c.digest(candidate),candidate=candidate),
                       'final_candidate_archive_identity_mismatch')
                for item in (candidate['dsc'],*candidate['source_files']):
                    archived=c.plain(expected_directory/Path(item['path']).name)
                    c.need(archived.is_file() and archived.stat().st_size==item['bytes'] and c.sha(archived)==item['sha256'],
                           'final_candidate_archive_file_identity_mismatch')
                agent=c.read(c.check_ref(row['agent']['receipt'],roots))
                c.need(agent.get('binding')==c.digest(row['agent']['request']) and agent.get('candidate')==candidate,
                       'final_candidate_Agent_receipt_identity_mismatch')
                for build in row['builds']:
                    if not build.get('receipt'):continue
                    receipt=c.read(c.check_ref(build['receipt'],roots))
                    c.need(receipt.get('binding')==c.digest(build['request'])
                         and build['request']['input_candidate_sha256']==candidate['tree_sha256'],
                         'final_build_receipt_identity_mismatch')
                    for item in (receipt['raw_receipt'],receipt['log'],*receipt.get('artifacts',[])):
                        c.check_ref(item,roots)
                archive=row['archive']
                passed=any(build.get('diagnosis',{}).get('category')=='passed' for build in row['builds'])
                legal.append((row,candidate,archive,passed))
            passed=[item for item in legal if item[3]]
            if cid in pending:
                omitted.append(cid);continue
            chosen=passed[0] if passed else legal[-1] if legal else None
            if chosen:
                row,candidate,archive,_=chosen
                selected[cid]=dict(round=row['round'],candidate_sha256=candidate['tree_sha256'],
                    dsc_sha256=candidate['dsc']['sha256'],archive=archive,
                    reason='earliest_legal_local_pass' if passed else 'last_legal_candidate',
                    local_state=state['state'])
            else:omitted.append(cid)
        return dict(schema='buildbench-final-selection-v1',freeze_sha256=self.freeze_sha256,
                    candidates=selected,omitted_cases=omitted,pending_cases=pending,website_submission='not_started')

    def export(self):
        return dict(schema='buildbench-runner-export-v1',run_id=self.identity['run_id'],
            freeze_sha256=self.freeze_sha256,fixed_case_ids=list(self.rows),
            cases=[self.case(cid) for cid in self.rows],
            semantics='execution_facts_and_diagnostics_only',website_submission='not_started')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    check=sub.add_parser('check');check.add_argument('catalog');check.add_argument('--policy',required=True)
    create=sub.add_parser('freeze');create.add_argument('catalog');create.add_argument('--policy',required=True);create.add_argument('--out',required=True)
    for name in ('status','select','run'):
        item=sub.add_parser(name);item.add_argument('run')
        if name=='run':item.add_argument('--vm-experiment',required=True)
    retry=sub.add_parser('retry-build');retry.add_argument('run');retry.add_argument('--case',required=True);retry.add_argument('--evidence',required=True)
    args=parser.parse_args()
    if args.action in ('check','freeze'):
        catalog,policy=c.read(c.plain(Path(args.catalog).absolute())),c.read(c.plain(Path(args.policy).absolute()))
        value=c.inspect_catalog(catalog,policy) if args.action=='check' else Batch.create(args.out,catalog,policy).export()
    elif args.action=='run':
        from .case_batch_vm import VMRuntime
        value=Batch(args.run).run(VMRuntime(args.vm_experiment,args.run))
    elif args.action=='retry-build':
        batch=Batch(args.run);batch.retry_build(args.case,ref(Path(args.evidence).absolute()));value=batch.export()
    else:
        batch=Batch(args.run);value=batch.select_final() if args.action=='select' else batch.export()
    print(json.dumps(value,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
