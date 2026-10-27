"""Development-only, version-bound build outcomes. Never launches commands.

An external harness owns build execution. These records must not be fed into
the formal v0.1 entrypoint or counted as a single formal repair attempt.
"""
import re
from pathlib import Path
from .common import AgentError,digest,json_bytes,strict_json,write_json
from .feedback import consume_feedback
from .environment_profile import normalize_arch
from .policy_guard import no_links
from .log_analyzer import analyze


def generation_state(report):
    kind=report['termination']['kind'];changed=bool(report['candidate']['modified_paths'])
    if kind in {'candidate_not_approved','review_failure'}:
        return 'candidate_not_approved' if changed else 'analysis_incomplete'
    if kind in {'transport_error','configuration_error','protocol_failure','controller_error','cancelled'}:
        return 'interrupted_with_candidate' if changed else 'analysis_incomplete'
    return 'candidate_unverified' if changed else 'no_change_unverified'


def validate_context(context,workspace,candidate_sha256):
    """Validate host evidence without granting historical source read permissions."""
    if workspace.development is not True or not isinstance(context,dict):
        raise AgentError('development_context_requires_explicit_development_workspace')
    env=context.get('environment')
    if not isinstance(env,dict) or context.get('candidate_sha256')!=candidate_sha256:
        raise AgentError('development_context_candidate_mismatch')
    environment=digest(json_bytes(env));arch=normalize_arch(env.get('target_arch'))
    if context.get('environment_sha256')!=environment or arch=='unknown':
        raise AgentError('development_context_environment_mismatch')
    attempts=context.get('attempts')
    if not isinstance(attempts,list):raise AgentError('invalid_development_attempts')
    for record in attempts:
        if not isinstance(record,dict):raise AgentError('invalid_development_attempt')
        consume_feedback(record.get('feedback'),record.get('candidate_sha256'),environment,arch,development=True)
    if attempts:
        last=attempts[-1]['feedback']
        if (last['candidate_sha256']!=candidate_sha256 or last['status']!='failed' or
                not last.get('log_sha256') or
                str(Path(last['log_path']).resolve())!=str(workspace.log.resolve())):
            raise AgentError('development_context_requires_latest_failed_candidate_log')
    return context


class DevelopmentSession:
    def __init__(self,path,case_id,environment_sha256,target_arch):
        self.path=no_links(Path(path));self.case_id=case_id
        self.environment=environment_sha256;self.arch=normalize_arch(target_arch)
        if self.arch=='unknown':raise AgentError('development_session_requires_known_architecture')
        self.state={'schema_version':'development-session.1','case_id':case_id,
                    'environment_sha256':environment_sha256,'target_arch':self.arch,'attempts':[]}
        if self.path.exists():
            try:
                saved=strict_json(self.path.read_text(encoding='utf-8'))
                signature=saved.pop('state_sha256',None)
                if (signature!=digest(json_bytes(saved)) or
                        any(saved.get(k)!=v for k,v in self.state.items() if k!='attempts') or
                        not isinstance(saved.get('attempts'),list)):
                    raise AgentError('development_session_identity_mismatch')
                for record in saved['attempts']:
                    candidate=record['candidate_sha256']
                    checked=consume_feedback(record['feedback'],candidate,self.environment,self.arch,development=True)
                    expected=self._record(checked,candidate)
                    if record!=expected:raise AgentError('development_session_outcome_mismatch')
                    self.state['attempts'].append(expected)
            except (KeyError,TypeError,ValueError):
                raise AgentError('development_session_corrupt') from None

    def record(self,feedback,candidate_sha256,*,development=True):
        checked=consume_feedback(feedback,candidate_sha256,self.environment,self.arch,development=development)
        record=self._record(checked,candidate_sha256)
        self.state['attempts'].append(record)
        write_json(self.path,{**self.state,'state_sha256':digest(json_bytes(self.state))})
        return record

    def _record(self,checked,candidate_sha256):
        status=checked['status'];signature=[]
        if checked.get('log_path') and checked.get('log_sha256'):
            summary=analyze(Path(checked['log_path']))
            signature=[x['text'] for x in summary['candidates']]
        if not signature:signature=[checked['log_summary']]
        normalized=[re.sub(r'^\s*\[\s*\d+(?:\.\d+)?s\]\s*','',x) for x in signature]
        fingerprint=digest(json_bytes(normalized))
        previous=next((x for x in reversed(self.state['attempts']) if x['feedback']['status']=='failed'),None)
        if status in {'timeout','environment_error','cancelled','unverified'}:classification='incomplete_validation'
        elif status=='succeeded':classification='verified_success' if checked['verification_status']=='verified' else 'build_succeeded_artifacts_unverified'
        elif previous is None:classification='initial_failure'
        elif previous['failure_fingerprint']==fingerprint:classification='persistent_failure'
        else:classification='new_failure'
        record={'attempt':len(self.state['attempts'])+1,'candidate_sha256':candidate_sha256,
                'feedback':checked,'failure_fingerprint':fingerprint,'failure_signatures':normalized,
                'classification':classification,'hypothesis_disproved':False,
                'note':'A build failure is an observation; causal attribution still requires analysis.'}
        return record

    def next_evidence(self,offset=0,limit=None):
        if type(offset) is not int or offset<0 or (limit is not None and (type(limit) is not int or limit<1)):
            raise AgentError('invalid_development_history_page')
        attempts=self.state['attempts'];end=len(attempts) if limit is None else offset+limit
        return {**self.state,'attempts':attempts[offset:end],
                'next_offset':end if end<len(attempts) else None,'formal_feedback_allowed':False}


def run_development_loop(repair,build,session,*,max_iterations):
    """Explicit callback harness, not a formal tool or a shell/model runner.

    Callers own authorized execution and durable model/build budgets. The
    session's total iteration cap survives resume; no hidden three-round cap.
    """
    if type(max_iterations) is not int or max_iterations<1:
        raise AgentError('development_iterations_must_be_explicit_positive_integer')
    attempts=session.state['attempts']
    if attempts and attempts[-1]['classification']=='verified_success':
        return {'status':'verified_success','session':session.next_evidence()}
    for _ in range(len(attempts),max_iterations):
        candidate=repair(session.next_evidence())
        if not isinstance(candidate,dict) or not re.fullmatch('[0-9a-f]{64}',str(candidate.get('candidate_sha256',''))):
            raise AgentError('development_repair_requires_candidate_identity')
        feedback=build(candidate)
        record=session.record(feedback,candidate['candidate_sha256'])
        if record['classification']=='verified_success':
            return {'status':'verified_success','session':session.next_evidence()}
        if record['classification'] in {'incomplete_validation','build_succeeded_artifacts_unverified'}:
            return {'status':'validation_incomplete','session':session.next_evidence()}
    return {'status':'iteration_budget_exhausted','session':session.next_evidence()}
