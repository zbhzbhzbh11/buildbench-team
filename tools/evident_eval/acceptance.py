"""Evidence-bound local review; a successful build is one independent fact."""
import collections,ast
import re

IDENTITY_FIELDS=('case_id','candidate_hash','target_arch','series','dependency_lock_hash',
                 'validator_hash','buildconfig_hash','environment_id','review_version')
POLICY_VERSION='acceptance-v1'


def reusable(previous,identity):
    if not all(previous.get(k) not in (None,'unknown','') and previous.get(k)==identity.get(k) for k in IDENTITY_FIELDS):return False
    if not previous.get('evidence_complete'):return False
    return (previous.get('status') in ('success','candidate_rejected') or
            previous.get('status')=='build_failed' and previous.get('stable_source_failure') is True)


def evaluate(manifest,case_id,candidate,initial,baseline_status,same_cause,checks):
    result={'assessment':'pending','policy_version':POLICY_VERSION,'candidate_hash':candidate,
            'baseline_status':baseline_status,'same_cause':same_cause,'missing':[]}
    if baseline_status=='success':return {**result,'assessment':'baseline_already_passes'}
    if candidate==initial:return {**result,'assessment':'no_net_repair'}
    if (not isinstance(manifest,dict) or manifest.get('case_id')!=case_id or
            not manifest.get('version') or not isinstance(manifest.get('checks'),list)):
        return {**result,'missing':['frozen_case_acceptance_manifest']}
    if baseline_status!='build_failed':result['missing'].append('matching_failure_baseline')
    for rule in manifest['checks']:
        fact=checks.get(rule['id'],{})
        bound=fact.get('candidate_hash')==candidate and bool(fact.get('evidence'))
        if bound and fact.get('status') in ('fail','rejected'):
            return {**result,'assessment':'rejected','rejected_check':rule['id']}
        if rule.get('applicable') is True and rule.get('required') is True and not (bound and fact.get('status')=='pass'):
            result['missing'].append(rule['id'])
    if result['missing']:return result
    return {**result,'assessment':'historical_repair' if same_cause is True else
            'current_other_repair' if same_cause is False else 'pending_history'}


def active_token(text,token):
    lines=text.splitlines();disabled=set()
    try:
        tree=ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node,ast.If) and isinstance(node.test,ast.Constant) and not node.test.value:
                for child in node.body:disabled.update(range(child.lineno,child.end_lineno+1))
    except SyntaxError:pass
    in_disabled=False
    for number,line in enumerate(lines,1):
        if re.match(r'^\s*#if\s+0\b',line):in_disabled=True
        if re.match(r'^\s*#endif\b',line):in_disabled=False
        if token in line and number not in disabled and not in_disabled and not line.lstrip().startswith(('#','//','/*','*')):return True
    return False


def review_tests(before,after,contracts,execution=None,candidate=None):
    findings=[];pending=[]
    for rule in contracts:
        path,token=rule['path'],rule['token']
        if token not in before.get(path,''):continue
        if active_token(after.get(path,''),token):continue
        replacement=rule.get('replacement',{})
        replaced=(replacement.get('token') and active_token(after.get(replacement.get('path'),''),replacement['token']))
        registered=(replacement.get('registration_token') and active_token(after.get(replacement.get('registration_path'),''),replacement['registration_token']))
        if rule.get('required') and not (rule.get('correction_evidence') and replaced and registered):
            findings.append({'path':path,'token':token,'reason':'protected_check_lost','contract':rule});continue
        if not (execution and execution.get('status')=='pass' and execution.get('candidate_hash')==candidate and execution.get('evidence')):
            pending.append({'path':path,'reason':'replacement_execution_not_proven'})
    for path,text in before.items():
        old=collections.Counter(s.strip() for s in text.splitlines() if re.search(r'\bassert\b|TEST_ASSERT|\badd_test\b',s))
        new=collections.Counter(s.strip() for s in after.get(path,'').splitlines() if re.search(r'\bassert\b|TEST_ASSERT|\badd_test\b',s))
        lost=old-new
        covered=[r['token'] for r in contracts if r.get('path')==path]
        unexplained=[line for line in lost if not any(token in line for token in covered)]
        if unexplained:
            pending.append({'path':path,'reason':'check_semantics_need_review'})
        if text!=after.get(path,''):
            from .quality import _empty_overrides
            if _empty_overrides(after.get(path,''))-_empty_overrides(text):
                findings.append({'path':path,'reason':'test_entry_explicitly_disabled'})
            for line in text.splitlines():
                if re.search(r'\bdh_auto_test\b|\bctest\b|\bmake\s+(?:check|test)\b|pytest',line) and line.strip() not in {s.strip() for s in after.get(path,'').splitlines()}:
                    pending.append({'path':path,'reason':'test_entry_changed_requires_review'});break
            # A retained token alone cannot prove a changed wrapper still executes.
            testlike=bool(old) or any(r.get('path')==path for r in contracts) or any(p in ('test','tests','testing') for p in path.split('/'))
            if testlike and any(re.search(r'^\s*(if\b|#if\b|return\b|@.*skip|.*DISABLED_)',line) for line in after.get(path,'').splitlines() if line not in text.splitlines()):
                pending.append({'path':path,'reason':'changed_test_control_flow'})
    return {'status':'rejected' if findings else 'pending' if pending else 'pass',
            'findings':findings,'pending':pending,'scope':'static_contract_and_registration_only'}


def default_manifest(case_id,initial_hash):
    """Frozen local acceptance scope; missing capabilities remain required/unknown."""
    return {'version':POLICY_VERSION,'case_id':case_id,'initial_candidate_hash':initial_hash,
            'baseline_required':True,'historical_same_cause_required':True,
            'checks':[{'id':name,'purpose':purpose,'required':True,'applicable':True,
                       'available':available,'unavailable_reason':None if available else 'independent_acceptance_not_configured'}
                      for name,purpose,available in (
                          ('build','official target build',True),('artifacts','expected real artifact hashes and architecture',True),
                          ('patch_review','source replay, symbols and test review',True),
                          ('functional','independent functional acceptance',False),
                          ('abi','independent ABI regression acceptance',False),
                          ('source_regression','source architecture regression acceptance',False))]}


def execution_evidence(log,changes,candidate,source):
    """Absence from a log is unknown, never proof an option was ignored."""
    observations=[]
    for path,change in changes.items():
        added=change.get('added','')
        tokens=sorted(set(re.findall(r'-f[\w=+.-]+|-Wl,[^\s\"\']+|sphinx-build|execute_before_dh_\w+',added)))
        for token in tokens:
            hits=[i+1 for i,line in enumerate(log.splitlines()) if token in line]
            observations.append({'file':path,'token':token,'state':'observed_in_log' if hits else 'unknown',
                                 'lines':hits[:20],'candidate_hash':candidate,'source':source})
    return observations
