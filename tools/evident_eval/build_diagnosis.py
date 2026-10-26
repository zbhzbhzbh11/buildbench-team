"""Conservative build routing; never rewrite a Validator result or infer scores.

The caller supplies normalized facts from verified receipts, not Agent claims.
Logs supplement phase/exit/preflight evidence. Missing facts remain unknown.
"""
from __future__ import annotations

import re

SCHEMA = 'buildbench-build-diagnosis-v1'
RUNNER = {'transfer_failed','archive_failed','receipt_missing','receipt_truncated',
          'candidate_mismatch','configuration_mismatch','identity_failed'}
ENVIRONMENT = {'dependency_missing','dependency_checksum','extraction_failed',
               'qemu_internal_crash','host_disk_full','host_oom','image_unavailable'}
BUILD_PHASES = {'build','package_build','configure','compile','link','test','package'}


def diagnose(facts):
    """Return independent, versioned diagnostics without changing input facts."""
    phase = facts.get('phase','unknown')
    result = dict(schema=SCHEMA, phase=phase, category='undetermined',
        evidence=list(facts.get('evidence',[])), reasons=[], uncertainties=[],
        trusted_feedback=False, suggested_action='pause_case_and_inspect',
        raw_status=facts.get('status'), returncode=facts.get('returncode'))

    def answer(category, reason, *, trusted=False, uncertainty=None, action=None):
        result.update(category=category, trusted_feedback=trusted,
            suggested_action=action or ('continue_if_rounds_and_budget_allow' if trusted
                else 'stop_local_repair_wait_for_official' if category=='passed'
                else 'pause_case_and_preserve_evidence'))
        result['reasons'].append(reason)
        if uncertainty: result['uncertainties'].append(uncertainty)
        return result

    code = facts.get('failure_code')
    if code in RUNNER:
        return answer('runner_blocked', code, action='reconcile_original_task_no_replay')
    if facts.get('identity_matches') is False:
        return answer('runner_blocked','configuration_or_candidate_identity_mismatch')
    if facts.get('receipt_complete') is False or facts.get('log_complete') is False:
        return answer('runner_blocked','missing_or_incomplete_receipt_or_log')
    if not all(facts.get(k) is True for k in ('identity_matches','receipt_complete','log_complete')):
        return answer('undetermined','verified_identity_and_complete_evidence_required',
                      uncertainty='Legacy status and exit code alone do not prove the execution chain.')
    status, rc = facts.get('status'), facts.get('returncode')
    if status in ('success','passed','succeeded') and rc==0:
        if facts.get('artifacts_verified') is True and facts.get('necessary_checks_passed') is True:
            return answer('passed','complete_build_and_required_artifacts_verified')
        return answer('undetermined','success_missing_required_artifact_or_check_evidence')
    if status in ('success','passed','succeeded') or (rc==0 and status in ('build_failed','source_failure')):
        return answer('undetermined','status_and_exit_code_conflict')
    if code in ENVIRONMENT:
        appropriate = (code.startswith('dependency_') and phase in ('preflight','dependency_preflight','prepare')) or (
            code=='extraction_failed' and phase in ('prepare','extract','unpack')) or (
            code in ('qemu_internal_crash','host_disk_full','host_oom','image_unavailable'))
        if appropriate:
            return answer('environment_blocked','structured_'+code,
                uncertainty='This identifies an execution condition, not every underlying root cause.',
                action='repair_infrastructure_then_revalidate_same_candidate')
    if (phase in ('build_infrastructure','dependency_preflight','prepare','extract','unpack')
            and facts.get('launched') is True and facts.get('reached_real_build') is False
            and status in ('infrastructure_error','environment_failure','environment_error') and rc!=0):
        return answer('environment_blocked','structured_pre_package_environment_failure',
            uncertainty='The stage is established; the exact root cause, including emulator attribution, is not automatically proved.',
            action='repair_infrastructure_then_revalidate_same_candidate')
    if status in ('timeout','timed_out') or rc in (124,137,143):
        return answer('undetermined','timeout_or_forced_exit_does_not_identify_root_cause')
    launched = facts.get('launched') is True and facts.get('reached_real_build') is True
    dependencies = facts.get('dependency_preflight_passed') is True
    source_context = launched and dependencies and phase in BUILD_PHASES and type(rc) is int and rc!=0
    log = str(facts.get('log',''))
    # A caller may bind an active log range to the final invocation. Never scan
    # unrelated earlier attempts when this range is available.
    span = facts.get('active_log_range')
    if span is not None:
        if (not isinstance(span,list) or len(span)!=2 or any(type(n) is not int for n in span)
                or not 0<=span[0]<=span[1]<=len(log)):
            return answer('runner_blocked','invalid_bound_log_range')
        log = log[span[0]:span[1]]
    emulator = re.search(r'(?:qemu[^\n]{0,100}:\s*(?:internal error|fatal:.*internal)|QEMU internal (?:error|assertion|SIGSEGV))',log,re.I)
    if emulator and phase in ('prepare','extract','unpack',*BUILD_PHASES):
        result['log_context'] = log[max(0,emulator.start()-160):emulator.end()+240]
        return answer('environment_blocked','explicit_emulator_internal_failure',
            uncertainty='Target-program crashes alone are not classified as emulator defects.',
            action='repair_infrastructure_then_revalidate_same_candidate')
    if type(rc) is int and (rc<0 or rc in (134,139)):
        return answer('undetermined','target_or_process_signal_without_proved_emulator_cause')
    if source_context and code=='missing_command' and facts.get('command_origin')=='candidate_change':
        return answer('source_failure','candidate_change_introduced_missing_command',trusted=True)
    if source_context and code in ('compile_error','link_error','build_rule_error','test_assertion','required_artifact_missing'):
        return answer('source_failure','structured_'+code,trusted=True)
    non_pic = re.search(r'relocation R_X86_64_[A-Z0-9]+[^\n]{0,1000}(?:recompile with -fPIC|can not be used when making a shared object)',log)
    compiler = re.search(r'(?:^|\n)[^\n]{0,400}(?:error:.*(?:not declared|no matching function|cannot convert)|undefined reference to)[^\n]{0,400}',log)
    compiler = compiler or re.search(r'(?:^|\n)error\[E[0-9]{4}\]: [^\n]+',log)
    symbols = re.search(r'(?:^|\n)dpkg-gensymbols: error: (?:some symbols or patterns disappeared|some new symbols appeared)[^\n]*',log)
    if source_context and symbols:
        result['log_context']=log[max(0,symbols.start()-160):symbols.end()+240]
        return answer('source_failure','bound_package_symbols_contract_failure',trusted=True,
            uncertainty='The packaging symbols contract failed; this does not establish every ABI or dependency root cause.')
    if source_context and (non_pic or compiler):
        match=non_pic or compiler
        result['log_context']=log[max(0,match.start()-160):match.end()+240]
        return answer('source_failure','bound_build_stage_compiler_or_linker_failure',trusted=True,
            uncertainty='The log locates the failed build rule; dependency provenance and the full root cause may remain unresolved.')
    return answer('undetermined','insufficient_or_ambiguous_failure_context',
        uncertainty='Missing files, commands, test failures and ordinary segmentation faults require phase and provenance evidence.')


def adapt_legacy(raw, *, log='', evidence=(), identity_matches=None):
    """Read-only compatibility view. Unknown formats and unverified facts stay pending."""
    schema=raw.get('schema')
    if schema not in ('evident-vm-receipt-v1','evident-local-feedback-v1',
                       'evident-uhub-native-receipt-v1'):
        result=diagnose(dict(status=raw.get('status'),phase=raw.get('phase','unknown'),evidence=list(evidence)))
        result['reasons']=['unknown_legacy_schema:'+str(schema)]
        return result
    diagnostics=raw.get('validator_diagnostics',{})
    execution=diagnostics.get('execution',{})
    validator=raw.get('validator_result',{})
    facts=dict(status=raw.get('status'),returncode=raw.get('returncode',raw.get('build_exit_code')),
        phase=execution.get('stage',raw.get('phase','unknown')),
        launched=execution.get('launched'),reached_real_build=execution.get('reached_real_build'),
        dependency_preflight_passed=diagnostics.get('dependency_preflight',{}).get('passed'),
        receipt_complete=True if raw.get('log_complete') is True else None,
        log_complete=raw.get('log_complete'),identity_matches=identity_matches,
        artifacts_verified=validator.get('artifact_validation_passed'),
        necessary_checks_passed=(raw.get('check_returncode')==0 and bool(raw.get('artifacts'))
            and raw.get('immutable_case_verified') is True and raw.get('input_verified') is True),
        evidence=list(evidence),log=log)
    # Only an explicit structured diagnostic is promoted; a broad status such
    # as source_failure is intentionally insufficient.
    for key in ('failure_code','command_origin','active_log_range'):
        if key in raw:facts[key]=raw[key]
    return diagnose(facts)
