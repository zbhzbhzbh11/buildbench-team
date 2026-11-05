"""Explicit host repair → clean replay → build → feedback loop.

This module is not imported by the formal Agent. It uses the same controller,
source transactions, evidence contracts and durable budgets on every attempt.
"""
from dataclasses import replace
from pathlib import Path
from contextlib import nullcontext
import argparse
import json
import os
import sys
import time
import signal
import threading
import subprocess

AGENT=Path(__file__).resolve().parents[1]/'agent'
if str(AGENT) not in sys.path:sys.path.insert(0,str(AGENT))
from src.common import AgentError,BudgetError,digest,json_bytes,strict_json,write_json
from src.controller import input_identity
from src.direct_controller import run as repair,specs
from src.source_tools import SourceTools
from src.development_session import DevelopmentSession
from src.policy_guard import no_links,inventory
from . import formal_case_validation as host


class DevelopmentRunner:
    def __init__(self,workspace,provider,ledger,case_budget,output,environment,build,*,max_iterations=None,run_options=None):
        if max_iterations is not None and (type(max_iterations) is not int or max_iterations<1):raise ValueError('invalid_iteration_limit')
        self.workspace=replace(workspace,development=True)
        self.provider=provider;self.ledger=ledger;self.budget=case_budget
        self.output=no_links(Path(output));self.output.mkdir(parents=True,exist_ok=True)
        if self.output.is_relative_to(workspace.repo):raise ValueError('session_output_must_be_outside_source')
        self.environment=environment;self.environment_sha256=digest(json_bytes(environment))
        self.build=build;self.max_iterations=max_iterations;self.options=dict(run_options or {})
        if set(self.options)&{'development_context','source_state','resume','stage','max_attempts'}:
            raise ValueError('session_owned_option')
        self.source_state=self.output/'source-state'
        self.tools=SourceTools(self.workspace,self.source_state)
        self.session=DevelopmentSession(self.output/'session.json',workspace.metadata.get('case_id','unspecified'),
                                        self.environment_sha256,environment['target_arch'])
        self.identity={'input_sha256':input_identity(workspace),'environment_sha256':self.environment_sha256,
            'baseline_sha256':self.tools.candidate()['baseline_sha256'],'case_id':self.session.case_id,
            'patch_policy':workspace.patch_policy,'provider':provider.capabilities.public(),
            'run_options':self.options,'max_iterations':max_iterations,
            'ledger_id':ledger.identity,'ledger_path':str(ledger.store.path.resolve()),
            'case_budget_id':case_budget.identity,
            'case_budget_path':str(case_budget.store.path.resolve()) if case_budget.store else None}
        identity_path=self.output/'identity.json'
        if identity_path.exists():
            if strict_json(identity_path.read_text(encoding='utf-8'))!=self.identity:raise AgentError('development_session_identity_mismatch')
        else:write_json(identity_path,self.identity)

    def finish(self,status,**details):
        result={'schema_version':'development-run.1','status':status,'formal_score':False,
            'candidate':self.tools.candidate(),'session':self.session.next_evidence(),
            'model_budget':self.ledger.summary(),'case_budget':self.budget.summary(),**details}
        write_json(self.output/'result.json',result);return result

    def run(self):
        with host.exclusive(self.output/'active.lock'):
            if self.session.state['attempts']:
                last=self.session.state['attempts'][-1]
                if self.tools.candidate()['candidate_sha256']!=last['candidate_sha256']:
                    raise AgentError('development_resume_candidate_mismatch')
                if last['classification']=='verified_success':return self.finish('verified_success')
                if last['classification'] in ('incomplete_validation','build_succeeded_artifacts_unverified'):
                    return self.finish('validation_incomplete')
            while self.max_iterations is None or len(self.session.state['attempts'])<self.max_iterations:
                try:self.budget.check()
                except BudgetError:return self.finish('repair_budget_exhausted')
                attempts=self.session.state['attempts'];number=len(attempts)+1
                out=self.output/('attempt-%04d'%number)
                if out.exists():raise AgentError('incomplete_development_attempt_no_automatic_retry')
                before=self.tools.candidate()['candidate_sha256']
                previous=[]
                for i in range(1,number):
                    p=self.output/('attempt-%04d'%i)/'run-report.json'
                    report=strict_json(p.read_text(encoding='utf-8'))
                    previous.append({'candidate_sha256':report['candidate']['candidate_sha256'],
                        'modified_paths':report['candidate']['modified_paths'],'diff':report['candidate']['diff'],
                        'repair_memory':report['repair_memory'],'inquiry':report['inquiry'],
                        'termination':report['termination']})
                context={'candidate_sha256':before,'environment':self.environment,'environment_sha256':self.environment_sha256,
                         'attempts':attempts,'previous_repairs':previous,'historical_source_is_current_evidence':False}
                log=Path(attempts[-1]['feedback']['log_path']) if attempts else self.workspace.log
                workspace=replace(self.workspace,log=log)
                report=repair(workspace,self.provider,self.ledger,self.budget,out,
                    source_state=self.source_state,development_context=context,resume=False,
                    max_attempts=self.budget.summary()['max_calls'] or 2**63-1,**self.options)
                model_budget_exhausted=report['termination']['kind']=='budget_exhausted'
                if report['termination']['kind'] in ('transport_error','protocol_failure','controller_error','cancelled','configuration_error'):
                    return self.finish('repair_interrupted',termination=report['termination'])
                candidate=self.tools.candidate()
                if candidate['candidate_sha256']==before:
                    return self.finish('repair_budget_exhausted' if model_budget_exhausted else 'no_progress')
                if any(r['candidate_sha256']==candidate['candidate_sha256'] for r in attempts):
                    return self.finish('repeated_candidate')
                replay=out/'clean-replay'
                self.tools.store.replay(replay)
                if host.tree_digest(host.tree_state(replay))!=candidate['candidate_sha256']:
                    raise AgentError('development_replay_candidate_mismatch')
                if input_identity(self.workspace)!=self.identity['input_sha256']:raise AgentError('immutable_input_changed')
                remaining=self.budget.remaining()
                if remaining<=0:return self.finish('repair_budget_exhausted')
                from src.deadline import Deadline,DeadlineExpired
                guard=(Deadline(remaining).guard() if hasattr(signal,'setitimer') and threading.current_thread() is threading.main_thread() else nullcontext())
                try:
                    with guard:
                        feedback=self.build({**candidate,'replay':str(replay),'attempt_output':str(out),'remaining_seconds':remaining})
                except DeadlineExpired:
                    feedback=self.interruption(candidate,out,'session_deadline_exhausted')
                if self.tools.candidate()['candidate_sha256']!=candidate['candidate_sha256']:raise AgentError('build_modified_source')
                expired=self.budget.remaining()<=0
                if expired:
                    write_json(out/'late-build-feedback.json',feedback)
                    feedback={**feedback,'status':'cancelled','exit_code':None,'artifacts':[],
                              'exit_reason':'Session deadline exceeded during host validation.'}
                if feedback.get('status')=='failed' and not feedback.get('log_sha256'):
                    raise AgentError('development_failed_feedback_requires_hashed_log')
                record=self.session.record(feedback,candidate['candidate_sha256'])
                if expired:return self.finish('repair_budget_exhausted')
                if record['classification']=='verified_success':return self.finish('verified_success')
                if record['classification'] in ('incomplete_validation','build_succeeded_artifacts_unverified'):
                    return self.finish('validation_incomplete')
                if model_budget_exhausted:return self.finish('repair_budget_exhausted')
            return self.finish('iteration_budget_exhausted')

    def interruption(self,candidate,out,reason):
        log=out/'host-interruption.log';log.write_bytes((reason+'\n').encode())
        return {'candidate_sha256':candidate['candidate_sha256'],'environment_sha256':self.environment_sha256,
            'target_arch':self.environment['target_arch'],'status':'cancelled','exit_code':None,
            'exit_reason':reason,'log_summary':reason,'log_path':str(log),'log_sha256':digest(log.read_bytes()),'artifacts':[]}


class FullBuildBackend:
    """Generic Debian source roundtrip and clean target build, no diagnosis."""
    def __init__(self,workspace,case,output,environment,*,timeout=3600,preparation_timeout=1800,build_environment=None):
        self.workspace=workspace;self.case=case;self.output=Path(output);self.environment=environment
        self.timeout=timeout;self.preparation_timeout=preparation_timeout;self.build_environment=build_environment
        self.meter=host.BuildMeter(self.output/'build-meter.json',max_build_calls=2**63-1)

    def __call__(self,candidate):
        out=Path(candidate['attempt_output'])
        end=time.monotonic()+candidate.get('remaining_seconds',self.preparation_timeout+self.timeout+360)
        def remaining():
            value=end-time.monotonic()
            if value<=0:raise subprocess.TimeoutExpired('session_deadline',0)
            return value
        # Packaging must preserve the intended source before it can be verified.
        try:host.source_roundtrip(self.workspace.root,out/'source-package',candidate['modified_paths'],remaining=remaining)
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            reason=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
            source_log=out/'source-package/repackage.log'
            log=out/'packaging-validation.log'
            data=source_log.read_bytes() if source_log.is_file() else b''
            log.write_bytes(reason.encode('utf-8')+b'\n'+data[-16000:])
            feedback={'candidate_sha256':candidate['candidate_sha256'],'environment_sha256':digest(json_bytes(self.environment)),
                'target_arch':self.environment['target_arch'],'status':'failed' if reason in ('source_repack_failed','source_reextract_failed') else 'environment_error',
                'exit_code':2,'exit_reason':reason,'log_summary':log.read_text(errors='replace')[-4000:],
                'log_path':str(log),'log_sha256':digest(log.read_bytes()),'artifacts':[]}
            write_json(out/'host-feedback.json',feedback);return feedback
        replay=Path(candidate['replay']);source=replay/self.workspace.prefix if self.workspace.prefix else replay
        result=host.validate_target(source,self.case,out/'build',self.meter,candidate['candidate_sha256'],
            digest(json_bytes(self.environment)),environment=self.environment,timeout=self.timeout,
            preparation_timeout=self.preparation_timeout,build_environment=self.build_environment,session_timeout=remaining())
        feedback=strict_json((out/'build/build-feedback.json').read_text(encoding='utf-8'))
        fingerprint=result.get('validation_environment_sha256')
        fingerprint_path=self.output/'observed-environment.json'
        if fingerprint:
            if fingerprint_path.exists():
                if strict_json(fingerprint_path.read_text(encoding='utf-8'))['sha256']!=fingerprint:
                    feedback.update(status='environment_error',exit_reason='Build environment changed between repair attempts.')
            else:write_json(fingerprint_path,{'sha256':fingerprint})
        write_json(out/'host-feedback.json',feedback)
        return feedback


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workspace',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--environment',type=Path,required=True);p.add_argument('--ledger',type=Path,required=True)
    p.add_argument('--budget-cny',type=float,required=True);p.add_argument('--seconds',type=int,required=True)
    p.add_argument('--max-http-attempts',type=int,default=120);p.add_argument('--token-limit',type=int,default=2000000)
    p.add_argument('--max-iterations',type=int);p.add_argument('--build-timeout',type=int,default=3600)
    p.add_argument('--preparation-timeout',type=int,default=1800);p.add_argument('--build-profile',type=Path)
    a=p.parse_args(argv)
    from src.case_loader import Workspace
    from src.runtime_config import RuntimeConfig
    from src.providers import Provider
    from src.budget import Ledger,CaseBudget
    config=RuntimeConfig.from_env()
    if config.hosted:raise AgentError('development_cli_requires_personal_development_profile')
    workspace=Workspace.load(a.workspace,development=False)
    environment=strict_json(a.environment.read_text(encoding='utf-8-sig'))
    profile=strict_json(a.build_profile.read_text(encoding='utf-8-sig')) if a.build_profile else None
    ledger=Ledger(a.ledger,max_cny=a.budget_cny,max_attempts=2**63-1,
        cached_input_prices={config.provider:config.cached_input_price} if config.cached_input_price is not None else None)
    budget=CaseBudget(seconds=a.seconds,token_limit=a.token_limit,max_calls=a.max_http_attempts,state_path=a.output/'case-budget.json')
    provider=Provider(config.base_url,config.api_key,config.model,provider_id=config.provider,protocol=config.protocol,
                      mode=config.mode,parameters=config.parameters,tool_specs=specs())
    backend=FullBuildBackend(workspace,workspace.metadata,a.output,environment,timeout=a.build_timeout,
                            preparation_timeout=a.preparation_timeout,build_environment=profile)
    run_options={'max_output':config.max_output,'input_price':config.input_price,'output_price':config.output_price,
        'pricing_basis':config.pricing_basis,'context_bytes':config.context_bytes,'rag_enabled':config.rag_enabled,
        'candidate_review_enabled':True,'transport_retries':config.transport_retries,
        'protocol_retries':config.protocol_retries,'repeated_action_limit':config.repeated_action_limit}
    # The raw option dictionary is part of durable development-session identity.
    # Preserve the baseline dictionary exactly while this strategy is disabled.
    if config.decision_evidence_selection:run_options['decision_evidence_selection']=True
    result=DevelopmentRunner(workspace,provider,ledger,budget,a.output,environment,backend,max_iterations=a.max_iterations,
        run_options=run_options).run()
    print(json.dumps({'status':result['status'],'formal_score':False}));return 0 if result['status']=='verified_success' else 1


if __name__=='__main__':raise SystemExit(main())
