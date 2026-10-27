"""Build-only environment/Runner acceptance, using the existing Batch engine.

Original packages and identified historical candidates are validation inputs,
never synthetic Agent deliveries. This mode cannot start an Agent or a model.
"""
import argparse
import copy
import fnmatch
from pathlib import Path
import re

from . import case_batch as b,case_catalog as c,build_diagnosis as diagnosis
from .source import save

KIND='environment_runner_acceptance'
SCHEMA='buildbench-build-acceptance-v1'


class AcceptanceBatch(b.Batch):
    @classmethod
    def create(cls,run,catalog,policy,inputs,selected,*,runner_sha,material_snapshot):
        ids=[row['case_id'] for row in catalog['cases']]
        c.need(isinstance(selected,list) and 1<=len(selected)<=2 and len(set(selected))==len(selected)
            and set(selected)<=set(ids),'acceptance_requires_at_most_two_selected_cases')
        c.need(set(inputs)==set(ids),'acceptance_inputs_must_match_frozen_set')
        c.need(re.fullmatch('[0-9a-f]{40}',runner_sha),'acceptance_Runner_commit_required')
        c.check_ref(material_snapshot,policy['allowed_roots'])
        for cid,value in inputs.items():
            c.need(value.get('input_role') in ('original','historical_candidate')
                and value.get('case_id')==cid,'acceptance_input_provenance_required')
            if value['input_role']=='original':
                c.need(not value.get('net_modified') and value['tree_sha256']==value['original_tree_sha256'],
                    'original_acceptance_input_must_be_unmodified')
        base=b.Batch.create(run,catalog,policy)
        value=dict(schema=SCHEMA,experiment_kind=KIND,agent_executed=False,model_permission=False,
            Runner_commit=runner_sha,material_snapshot=material_snapshot,selected_case_ids=selected,inputs=inputs,
            budget=dict(normal_builds=len(selected),normal_builds_per_case=1,
                maximum_infrastructure_retries=1,maximum_attempts_per_case=2,
                automatic_retries=0,model_budget_cny=0))
        b.once(base.run_dir/'acceptance.json',value)
        b.once(base.run_dir/'acceptance-identity.json',dict(freeze_sha256=base.freeze_sha256,
            acceptance_sha256=c.digest(value)))
        return cls(run)

    def __init__(self,run):
        super().__init__(run)
        self.acceptance=c.read(c.plain(self.run_dir/'acceptance.json'))
        identity=c.read(c.plain(self.run_dir/'acceptance-identity.json'))
        c.need(identity==dict(freeze_sha256=self.freeze_sha256,acceptance_sha256=c.digest(self.acceptance))
            and self.acceptance.get('schema')==SCHEMA and self.acceptance.get('experiment_kind')==KIND
            and self.acceptance.get('agent_executed') is False and self.acceptance.get('model_permission') is False,
            'acceptance_freeze_identity_changed')

    def request(self,cid,number,stage,candidate=None,attempt=None):
        c.need(stage=='build','acceptance_forbids_Agent_stage')
        value=super().request(cid,number,stage,candidate,attempt)
        value.update(experiment_kind=KIND,agent_executed=False,agent_rounds_used=0,agent_seconds=0,
            input_role=candidate['input_role'],acceptance_sha256=c.digest(self.acceptance))
        value['task_id']=c.digest({k:v for k,v in value.items() if k!='task_id'})[:32]
        return value

    def run_case(self,cid,runtime):
        if cid not in self.acceptance['selected_case_ids']:return
        state=self.case(cid)
        if state['configuration_status']!='configuration_checked':return
        c.validate_case(self.rows[cid],self.freeze['policy'])
        candidate=self.verify_candidate(self.acceptance['inputs'][cid],cid,1)
        if not state['rounds']:
            state['rounds']=[dict(round=1,agent=dict(executed=False,status='not_run',receipt=None),
                input_role=candidate['input_role'],candidate=copy.deepcopy(candidate),builds=[])]
            self.persist(state)
        row=state['rounds'][0]
        c.need(row['candidate']==candidate and row['agent']['executed'] is False
            and row['agent']['receipt'] is None,'acceptance_input_or_Agent_marker_changed')
        row['archive']=self.archive_candidate(candidate);self.persist(state)
        builds=row['builds']
        if not builds or state.get('retry_authorization'):
            count=sum(len(self.case(key)['rounds'][0]['builds']) if self.case(key)['rounds'] else 0 for key in self.rows)
            budget=self.acceptance['budget']
            c.need(len(builds)<budget['maximum_attempts_per_case']
                and count<budget['normal_builds']+budget['maximum_infrastructure_retries'],
                'acceptance_build_budget_exhausted')
            request=self.request(cid,1,'build',candidate,len(builds)+1)
            builds.append(dict(attempt=len(builds)+1,request=request,repair=state.pop('retry_authorization',None)))
            self.persist(state)
        build=builds[-1]
        state.update(state='running',reason='awaiting_bound_build_observation');self.persist(state)
        result=self.task(runtime,build['request'])
        self._record_build_result(state,row,candidate,build,result)

    def _pending(self,state,observed):
        super()._pending(state,observed)
        if observed.get('failure_code') in diagnosis.RUNNER:
            state.update(state='runner_blocked',runner_diagnosis=diagnosis.diagnose(dict(
                phase='runner',status='runner_error',returncode=None,failure_code=observed['failure_code'],
                evidence=observed.get('evidence',[]))))
            self.persist(state)

    def _record_build_result(self,state,row,candidate,build,result):
        cid=state['case_id'];build['observation']=result
        if result.get('state')!='completed':self._pending(state,result);return
        state.pop('observation',None);build['receipt']=result['terminal_receipt'];self.persist(state)
        c.need(result.get('environment')==build['request']['environment'],'build_configuration_mismatch')
        roots=[*self.freeze['policy']['allowed_roots'],str(self.run_dir)]
        for key in ('raw_receipt','log'):c.check_ref(result[key],roots)
        facts=copy.deepcopy(result['facts'])
        c.need(facts.get('log')==Path(result['log']['path']).read_text(encoding='utf-8',errors='replace'),
            'bound_log_content_mismatch')
        facts['evidence']=[result['raw_receipt'],result['log']]
        build.update(raw_receipt=result['raw_receipt'],log=result['log'],diagnosis=diagnosis.diagnose(facts))
        category=build['diagnosis']['category']
        if category=='passed':
            artifacts=result.get('artifacts',[])
            for item in artifacts:c.check_ref(item,roots)
            names=[Path(item['path']).name for item in artifacts]
            c.need(all(any(fnmatch.fnmatch(name,pattern) for name in names)
                for patterns in self.rows[cid]['build']['expected_artifacts'].values() for pattern in patterns),
                'required_artifact_missing_from_bound_receipt')
            build['artifacts']=artifacts
            build['diagnosis']['suggested_action']='end_runner_acceptance_no_Agent_or_official_submission'
        state.update(state=category,reason=(
            'original_source_error_reproduced_no_Agent_failure' if category=='source_failure' and candidate['input_role']=='original'
            else 'historical_candidate_execution_replay_no_new_Agent_success' if category=='source_failure'
            else 'build_only_acceptance_complete_no_new_Agent_success' if category=='passed'
            else 'acceptance_paused_preserve_same_input'))
        self.persist(state)

    def reconcile(self,runtime):
        """Observe saved tasks only. No new stage, archive copy or retry authority."""
        class ObserveOnly:
            def observe(self,request,directory):
                result=runtime.observe(request,directory)
                if result.get('state')=='not_started':
                    return dict(task_id=request['task_id'],state='unknown',ledger_requests=[],
                        reason='reconciliation_cannot_launch_saved_unstarted_task')
                return result
            def perform(self,*args):raise ValueError('reconciliation_forbids_new_stage')
        with b.host_lock(self.run_dir/'batch.lock'):
            runtime.admit(self.freeze)
            for cid in self.acceptance['selected_case_ids']:
                state=self.case(cid)
                if not state['rounds'] or not state['rounds'][0]['builds']:continue
                row=state['rounds'][0];build=row['builds'][-1];request=build['request']
                directory=self.folder(cid)/'tasks'/request['task_id']
                if not (directory/'request.json').exists():
                    self._pending(state,dict(task_id=request['task_id'],state='unknown',ledger_requests=[],
                        reason='saved_build_has_no_task_start_intent'));continue
                try:
                    candidate=self.verify_candidate(row['candidate'],cid,1)
                    c.need(candidate==self.acceptance['inputs'][cid],'acceptance_recovery_candidate_changed')
                    result=self.task(ObserveOnly(),request)
                    self._record_build_result(state,row,candidate,build,result)
                except (ValueError,OSError,KeyError,TypeError) as error:
                    observation=dict(task_id=request['task_id'],state='unknown',processes=None,ledger_requests=[],
                        failure_code='transfer_failed' if isinstance(error,OSError) else 'identity_failed',
                        reason='reconciliation_failed_no_replay',error=type(error).__name__+': '+str(error),
                        evidence=[b.ref(directory/'request.json')])
                    b.once(directory/'observations'/(c.digest(observation)+'.json'),observation)
                    build['observation']=observation;self._pending(state,observation)
        return self.export()

    def export(self):
        value=super().export()
        value.update(experiment_kind=KIND,agent_executed=False,agent_rounds_used=0,
            model_permission=False,counts_as_new_Agent_success=False,
            acceptance_sha256=c.digest(self.acceptance),Runner_commit=self.acceptance['Runner_commit'],
            material_snapshot=self.acceptance['material_snapshot'],budget=self.acceptance['budget'])
        for row in value['cases']:
            row.update(experiment_kind=KIND,agent_executed=False,agent_rounds_used=0,
                counts_as_new_Agent_success=False,input_role=self.acceptance['inputs'][row['case_id']]['input_role'],
                execution_status='not_run' if not row['rounds'] else
                    'completed' if row['state'] in ('passed','source_failure') else row['state'])
        return value

    def select(self):
        inputs={};pending=[];omitted=[]
        for cid in self.rows:
            state=self.case(cid)
            if not state['rounds']:omitted.append(cid);continue
            row=state['rounds'][0]
            candidate=self.verify_candidate(row['candidate'],cid,1)
            if state.get('observation') or not row.get('archive') or not row['builds'] or not row['builds'][-1].get('receipt'):
                pending.append(cid);continue
            manifest=c.read(c.check_ref(row['archive'],[str(self.run_dir)]))
            c.need(manifest['candidate']==candidate,'acceptance_archive_candidate_changed')
            folder=Path(row['archive']['path']).parent
            for item in (candidate['dsc'],*candidate['source_files']):
                c.check_ref({**item,'path':str(folder/Path(item['path']).name)},[str(self.run_dir)])
            for build in row['builds']:
                receipt=c.read(c.check_ref(build['receipt'],[str(self.run_dir)]))
                c.need(receipt['binding']==c.digest(build['request']),'acceptance_build_receipt_changed')
                for key in ('raw_receipt','log'):c.check_ref(receipt[key],[*self.freeze['policy']['allowed_roots'],str(self.run_dir)])
                for item in receipt.get('artifacts',[]):c.check_ref(item,[*self.freeze['policy']['allowed_roots'],str(self.run_dir)])
            inputs[cid]=dict(input_role=candidate['input_role'],candidate_sha256=candidate['tree_sha256'],
                archive=row['archive'],reason='validation_input_only_not_an_Agent_delivery',Agent_executed=False)
        return dict(schema='buildbench-final-selection-v1',experiment_kind=KIND,freeze_sha256=self.freeze_sha256,
            candidates={},acceptance_inputs=inputs,omitted_cases=omitted,pending_cases=pending,website_submission='not_started')

    select_final=select

    def publish(self,destination):
        destination=c.plain(Path(destination).absolute());destination.mkdir(parents=True,exist_ok=True)
        exported=self.export();selection=self.select()
        def publish(name,value):
            path=destination/name
            if path.exists():c.need(c.read(path)==value,'published_acceptance_record_changed')
            else:save(path,value)
            return b.ref(path)
        output=publish('export-'+c.digest(exported)[:16]+'.json',exported)
        selected=publish('selection-'+c.digest(selection)[:16]+'.json',selection)
        diagnostics=[]
        for row in exported['cases']:
            for round_ in row['rounds']:
                for build in round_['builds']:
                    if build.get('diagnosis'):
                        diagnostics.append(dict(case_id=row['case_id'],attempt=build['attempt'],
                            diagnosis=publish('diagnosis-'+c.digest(build['diagnosis'])[:16]+'.json',build['diagnosis'])))
        value=dict(schema='buildbench-runner-acceptance-handoff-v1',schema_version='1.0.0',publication_state='final',
            experiment_kind=KIND,agent_executed=False,counts_as_new_Agent_success=False,
            export=output,selection=selected,diagnostics=diagnostics,Runner_commit=self.acceptance['Runner_commit'],
            freeze=b.ref(self.run_dir/'freeze.json'),acceptance=b.ref(self.run_dir/'acceptance.json'),
            read_only_consumer=True,unknown_or_missing_evidence='pending_do_not_guess',website_submission='not_started')
        return publish('handoff.json',value)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('run','recover','status','publish'))
    parser.add_argument('batch');parser.add_argument('--vm-config');parser.add_argument('--out')
    args=parser.parse_args();run=AcceptanceBatch(args.batch)
    if args.action in ('run','recover'):
        c.need(args.vm_config is not None,'explicit_acceptance_VM_config_required')
        from .case_acceptance_vm import AcceptanceVM
        runtime=AcceptanceVM(run,c.read(args.vm_config))
        result=run.run(runtime) if args.action=='run' else run.reconcile(runtime)
    elif args.action=='publish':result=run.publish(args.out)
    else:result=run.export()
    print(c.encoded(result).decode())


if __name__=='__main__':main()
