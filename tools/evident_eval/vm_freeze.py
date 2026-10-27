"""Create a new host-owned VM experiment freeze without fetching credentials.

Only existing authenticated GET evidence is accepted. The canonical ledger is
read under its original lock; neither it nor the immutable Agent is modified.
This module never connects to a VM or starts a model, Agent or build.
"""
import copy
import datetime
import hashlib
import pathlib
import re
import zipfile

from . import platform_rounds as platform, runner, vm_authority as authority
from . import vm_bridge as bridge
from .source import sha
from .vm_link import remote_child

REPO = pathlib.Path(__file__).resolve().parents[2]
BASE = pathlib.Path('D:/竞赛/build-bench')
PACKAGE = BASE/'测试结果/evident-closing-reminder-20261023/evident-closing-reminder-0.1.12.zip'
SOURCE_ARCHIVE = BASE/'数据集/buildbench-development-cases-v0.1.zip'
SOURCE_ARCHIVE_SHA256 = '94372a28dbd81ece8f5007b83ec4b4ff1b0590de43a528be4461ae7f2bbd675d'
AGENT_SOURCE_COMMIT = '42b3326893e0652e641293b78d571880548af097'
IDENTITY = REPO/'docs/evident-buildbench/vm-runner-identity.json'
ROUTE_AUDIT = REPO/'docs/evident-buildbench/vm-route-audit.json'
SMOKE_RECEIPT = PACKAGE.parent/'hosted-smoke-receipt.json'
LOG_AUDIT = BASE/'测试结果/evident-platform-rounds-20261021/prior-log-archive-audit.json'
ORIGINAL_TREES = {
    bridge.DIGEST: '5f0ff3dc3a7cc870b67037b99577c7d746dcda11ef8a30849d02478129347392',
    bridge.CORE: 'b86c57fb22b3ec7dc77b94311db979e1dcad42a13c334b2dca57d1051a9541dd',
    bridge.ECTRANS: '12cae3689d195428dba844c2881ea1f670762faf4d5e556fa01e554aa1d2585a',
    bridge.PYBIGWIG: '444d5d285f0ea54b7a450dfe80fc561d250b2aee9873f811d50b11ac85cc621a'}
PROVIDER = {'name': 'deepseek', 'model': 'deepseek-flash', 'protocol': 'responses',
            'endpoint': 'https://api.deepseek.com/responses'}


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def _write_new(path, value):
    with pathlib.Path(path).open('xb') as stream:
        stream.write(bridge.request_bytes(value))


def _agent_identity():
    need(PACKAGE.is_file() and not PACKAGE.is_symlink() and sha(PACKAGE) == bridge.PACKAGE_SHA,
         'VM_freeze_original_package_changed')
    identity = platform.read(IDENTITY); members = identity.get('production_members', [])
    need(identity.get('Agent_source_commit') == AGENT_SOURCE_COMMIT and len(members) == 18,
         'VM_freeze_original_Agent_identity_required')
    with zipfile.ZipFile(PACKAGE) as archive:
        names = [row['member'] for row in members]
        need(len(set(names)) == 18 and set(archive.namelist()) == set(names),
             'VM_freeze_original_package_members_changed')
        for row in members:
            bridge.safe_relative(row['member'])
            data = archive.read(row['member']); path = REPO/'agents/evident-buildbench'/row['member']
            need(not path.is_symlink() and path.read_bytes() == data
                 and len(data) == row['bytes'] and hashlib.sha256(data).hexdigest() == row['sha256'],
                 'VM_freeze_original_Agent_member_changed')


def _case_identity(case_manifest, source_archive, proof_path):
    manifest = platform.read(case_manifest)
    rows = manifest.get('cases', [])
    cases = [row.get('case', row) for row in rows]
    case_ids=[row.get('case_id') for row in cases]
    bridge.template_config_for(case_ids)
    need(authority._same_path(source_archive, SOURCE_ARCHIVE)
         and sha(source_archive) == SOURCE_ARCHIVE_SHA256
         and manifest.get('archive_sha256') == SOURCE_ARCHIVE_SHA256,
         'VM_freeze_original_source_archive_changed')
    proof = platform.read(proof_path); items = proof.get('cases', [])
    need(proof.get('schema') == 'evident-two-case-original-tree-proof-v1'
         and proof.get('Agent_started') is False and proof.get('model_calls') == 0
         and proof.get('Case_builds') == 0
          and [row.get('case_id') for row in items] == case_ids,
         'VM_freeze_original_source_proof_required')
    for metadata, case, row in zip(rows, cases, items):
        dsc = [f for f in metadata.get('source_files', []) if f['path'].endswith('.dsc')]
        need(row.get('original_tree_hash') == ORIGINAL_TREES[case['case_id']]
             and platform.digest(row.get('source_inventory')) == row['original_tree_hash']
             and row.get('initial_log_sha256') == metadata.get('log_sha256')
             and len(dsc) == 1 and row.get('dsc_sha256') == dsc[0]['sha256']
             and row.get('source_only_extracted') is True and row.get('original_package_built') is False,
             'VM_freeze_original_source_proof_changed')
    return case_ids


def _runner_inventory():
    paths = list((REPO/'tools/evident_eval').glob('*.py'))
    paths.append(REPO/'agents/evident-buildbench/src/architecture.py')
    need(paths and all(path.is_file() and not path.is_symlink() for path in paths),
         'VM_freeze_runner_inventory_invalid')
    return [{'path': path.relative_to(REPO).as_posix(), 'bytes': path.stat().st_size,
             'sha256': sha(path)} for path in sorted(paths)]


def create_run(run, *, case_manifest, source_archive, source_tree_proof,
               credential_metadata, account_observation, remote_root, resume_manifest=None,
               archived_core_negative=None, catalog_batch=None, selected_case_ids=None,
               pricing_window=None, catalog_batch_budget=None, website_r1_template=None):
    """Freeze a fresh run after committing runner code and observing real GETs.

    Metadata contains no credential bytes. The typed observation must already
    bind a fresh read of the same canonical ledger to the account/model GETs.
    An interrupted or existing run is preserved and cannot be overwritten.
    """
    run = pathlib.Path(run).resolve()
    need(not run.exists() and not run.is_symlink(), 'VM_freeze_run_must_be_new')
    need(not runner.git('status', '--porcelain', '--untracked-files=all'),
         'VM_freeze_clean_committed_worktree_required')
    commit = runner.git('rev-parse', 'HEAD')
    need(re.fullmatch('[0-9a-f]{40}', commit), 'VM_freeze_runner_commit_invalid')
    remote_child(remote_root, 'scope-check')
    need(remote_root.startswith(bridge.REMOTE+'/sessions/')
         and remote_root != bridge.REMOTE+'/sessions/', 'VM_freeze_new_session_root_required')
    case_manifest, source_archive, source_tree_proof = map(pathlib.Path,
        (case_manifest, source_archive, source_tree_proof))
    selected_agent=None
    if website_r1_template is not None and website_r1_template.get('package_sha256')!=bridge.PACKAGE_SHA:
        from .website_r1_agent import freeze_fields
        selected_agent=freeze_fields(website_r1_template)
    else:_agent_identity()
    catalog_template=None
    if catalog_batch is not None or website_r1_template is not None:
        if website_r1_template is not None:
            need(catalog_batch is None and selected_case_ids is None,'website_R1_separate_full_200_freeze_required')
            from .website_r1_vm import execution_template
            catalog_template=execution_template(website_r1_template,case_manifest,source_archive,source_tree_proof)
        else:
            from .case_batch_vm import execution_template
            catalog_template=execution_template(catalog_batch,case_manifest,source_archive,source_tree_proof,selected_case_ids)
        case_ids=catalog_template['case_ids'];original_trees=catalog_template['vm_original_trees']
        need(resume_manifest is None and archived_core_negative is None,'catalog_freeze_does_not_rewrite_legacy_resume')
        need(isinstance(pricing_window,dict),'catalog_freeze_explicit_current_pricing_window_required')
        need(isinstance(catalog_batch_budget,dict)
             and catalog_batch_budget.get('schema')=='evident-model-batch-budget-v1'
             and re.fullmatch('[0-9a-f]{64}',str(catalog_batch_budget.get('id','')))
             and 0<authority._money(catalog_batch_budget.get('limit_cny'))<=200,
               'catalog_freeze_explicit_authorized_batch_budget_required')
    else:
        need(selected_case_ids is None and pricing_window is None and catalog_batch_budget is None,'legacy_freeze_contract_unchanged')
        case_ids=_case_identity(case_manifest, source_archive, source_tree_proof);original_trees=ORIGINAL_TREES
    metadata = copy.deepcopy(credential_metadata)
    allowed = {'vhdx_path', 'vhdx_bytes', 'vhdx_mtime_ns', 'configured_profile',
        'configured_key', 'file_modes', 'credential_storage', 'credential_identity_sha256',
        'account_identity_sha256', 'account_identity_kind'}
    need(isinstance(metadata, dict) and not set(metadata)-allowed
         and metadata.get('account_identity_kind') == 'configured_credential_profile'
         and all(re.fullmatch('[0-9a-f]{64}', str(metadata.get(key, ''))) for key in
             ('credential_identity_sha256', 'account_identity_sha256')),
         'VM_freeze_public_credential_metadata_invalid')
    need(isinstance(account_observation, authority.LiveAccountObservation)
         and account_observation.source == 'trusted_live_account_api',
         'VM_freeze_trusted_live_account_observation_required')
    account = authority._pinned(account_observation.evidence_path,
        account_observation.evidence_sha256, 'freeze_account_evidence')
    now = authority._utcnow()
    need(-5 <= (now-authority._date(account.get('observed_at'), 'freeze_account')).total_seconds() <= 300,
         'VM_freeze_fresh_account_evidence_required')
    need(account.get('account_identity_kind') == metadata['account_identity_kind']
         and all(account.get(key) == metadata[key] for key in
             ('credential_identity_sha256', 'account_identity_sha256')),
         'VM_freeze_account_identity_metadata_changed')
    if catalog_template is not None:config=copy.deepcopy(catalog_template)
    else:
        config = bridge.template_config_for(case_ids)
        route_audit = (REPO/'docs/evident-buildbench/vm-pilot-route-audit.json'
                       if case_ids==bridge.PILOT_CASES else ROUTE_AUDIT)
        config['vm_runner'] = copy.deepcopy(platform.read(route_audit)['route_config'])
    config['vm_runner'].update(execution_enabled=True, paid_enabled=True)
    config['vm_runner']['ssh']['key_path'] = str(BASE/'environment/official-validator-vm-20261023/keys/bbvalidator')
    config.update(frozen=True, mode='development', code_commit=commit,
        agent_source_commit=AGENT_SOURCE_COMMIT, agent_version='0.1.12', agent_package=str(PACKAGE.resolve()),
        external_max_rounds=1 if website_r1_template is not None else 3, max_build_attempts=0, max_tool_rounds_per_attempt=30,
        max_output_tokens=16000, timeout_seconds=180, transport_retries=2, stagnation_rounds=7,
        budget_cap_cny=200, ledger_path=str(authority.CANONICAL_LEDGER.resolve()),
        case_manifest=str(case_manifest.resolve()), case_manifest_sha256=sha(case_manifest),
        source_archive=str(source_archive.resolve()), source_archive_sha256=sha(source_archive),
        source_tree_proof=str(source_tree_proof.resolve()), source_tree_proof_sha256=sha(source_tree_proof),
        result_scope='seven-pilot-vm-local' if case_ids==bridge.PILOT_CASES else 'core-digest-vm-local', validation_source='local_development',
        build_profiles={}, build_profiles_sha256=platform.digest({}), provider=copy.deepcopy(PROVIDER),
        hosted_smoke_receipt=str(SMOKE_RECEIPT.resolve()), hosted_smoke_receipt_sha256=sha(SMOKE_RECEIPT),
        log_archive_audit=str(LOG_AUDIT.resolve()), log_archive_audit_sha256=sha(LOG_AUDIT),
        pricing_valid_from_utc='2026-10-24T16:00:00Z', pricing_valid_until_utc='2026-10-26T01:00:00Z',
        pricing={'currency': 'CNY', 'uncached_input_cny_per_m': 1, 'cached_input_cny_per_m': 0.02,
                 'output_cny_per_m': 4, 'source': 'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/',
                 'valid_until': '2026-10-26T01:00:00Z'},
        vm_original_trees={cid:original_trees[cid] for cid in case_ids}, vm_session_root=remote_root,
        vm_runner_inventory=_runner_inventory())
    if catalog_template is not None:
        need(set(pricing_window)=={'pricing','valid_from_utc','valid_until_utc'},'catalog_pricing_window_fields_invalid')
        config.update(result_scope='catalog-vm-local',pricing=copy.deepcopy(pricing_window['pricing']),
            pricing_valid_from_utc=pricing_window['valid_from_utc'],pricing_valid_until_utc=pricing_window['valid_until_utc'])
        config['vm_batch_budget']=copy.deepcopy(catalog_batch_budget)
    if website_r1_template is not None:
        if selected_agent is not None:config.update(selected_agent)
        config.update(execution_enabled=True,website_execution_directory=str(run),
            batch_budget_cny=catalog_batch_budget['limit_cny'],result_scope='website-r1-delivery')
    config['vm_runner_inventory_sha256'] = bridge.request_digest(config['vm_runner_inventory'])
    config['vm_runner_sha256'] = bridge.request_digest(config['vm_runner'])
    auth = {'schema': 'evident-host-authority-v1',
        'refreeze_path': str(run/'paid-refreeze.json'),
        'account_evidence_path': str(pathlib.Path(account_observation.evidence_path).resolve()),
        'account_evidence_sha256': account_observation.evidence_sha256,
        **{key: metadata[key] for key in ('account_identity_sha256', 'credential_identity_sha256')},
        'account_identity_kind': metadata['account_identity_kind'], 'credential_metadata': metadata}
    config['vm_authority'] = auth
    if archived_core_negative is not None:
        need(resume_manifest is not None, 'VM_freeze_archived_feedback_requires_pinned_resume_manifest')
        config['archived_core_negative'] = copy.deepcopy(archived_core_negative)
    if resume_manifest is not None:
        from .vm_resume import binding
        config['vm_resume'] = binding(resume_manifest, new_config=config)
    available = authority._account_available(account, config['provider'], auth)
    bridge.validate_config(config); platform.require_smoke(config); platform.require_log_audit(config)
    platform.require_price_window(config, 1200, now=now)
    # The original byte-zero lock coordinates the observation with broker writers.
    with authority.host_lock(str(authority.CANONICAL_LEDGER)+'.lock', blocking=True):
        book = authority._read(authority.CANONICAL_LEDGER, 'freeze_shared_ledger')
        prefix = copy.deepcopy(book.get('records', []))
        authority._validate_book(book, prefix)
        need(len(prefix) >= authority.HISTORICAL_PREFIX_COUNT
             and bridge.request_digest(prefix[:authority.HISTORICAL_PREFIX_COUNT]) == authority.HISTORICAL_PREFIX_SHA256
             and sum(row['status'] != 'settled' for row in prefix) == 76,
             'VM_freeze_historical_ledger_prefix_changed')
        checkpoint = authority._account_checkpoint(account, book)
        need(checkpoint is not None and checkpoint['records_count'] == len(prefix)
             and checkpoint['records_prefix_sha256'] == bridge.request_digest(prefix),
             'VM_freeze_account_ledger_checkpoint_changed')
        spent, held = authority._totals(prefix); remaining = authority.D(200)-spent-held
        need(remaining > 0 and available > 0, 'VM_freeze_shared_budget_exhausted')
        if website_r1_template is not None:
            need(0<authority._money(config['batch_budget_cny'])<=200,'website_R1_budget_ceiling_invalid')
            config['effective_funding_observed_cny']=str(min(authority._money(config['batch_budget_cny']),remaining,available))
            config['shared_remaining_observed_cny']=str(remaining)
        baseline = {'authorization_kind': 'user-local-rounds-200cny',
            'shared_ledger': config['ledger_path'], 'limit_cny': 200,
            'ledger_records_start': len(prefix), 'ledger_records_prefix': prefix,
            'settled_start_cny': str(spent), 'reserved_start_cny': str(held),
            'baseline_committed_cny': str(spent+held), 'additional_limit_cny': str(remaining),
            'additional_budget_scope': 'remaining_shared_limit'}
        config['controlled_runtime'].update(authorization_baseline=str(run/'authorization-baseline.json'),
            authorization_baseline_sha256=bridge.request_digest(baseline))
        paid = {'schema': 'evident-vm-paid-freeze-v1', 'paid_enabled': True,
            'scope': 'new-paid-vm-experiment', 'supersedes': authority.ORIGINAL_TRIAL,
            'frozen_at': now.isoformat(), 'runner_git_sha': commit,
            'config_sha256': authority.bound_config_sha256(config), 'shared_ledger': config['ledger_path'],
            'limit_cny': 200, 'ledger_records_prefix': prefix, 'historical_unknown_count': 76,
            **{key: auth[key] for key in ('account_evidence_sha256', 'account_identity_sha256',
                                        'credential_identity_sha256')}}
        run.mkdir(parents=True, exist_ok=False)
        _write_new(run/'authorization-baseline.json', baseline)
        _write_new(run/'bootstrap-gates.json', {'schema': 'evident-vm-freeze-bootstrap-v1',
            'observed_at': now.isoformat(), 'runner_git_sha': commit,
            'checks': {'clean_committed_worktree': True, 'original_Agent_18_members': selected_agent is None,
                'explicit_selected_Agent_identity_verified': selected_agent is not None,
                'exact_two_cases_and_original_source': len(case_ids)==2,
                'fixed_case_count':len(case_ids),'source_only_R1_admission':website_r1_template is not None,
                'archived_hosted_smoke': True,
                'archived_failure_log': True, 'price_window': True, 'fresh_authenticated_GETs': True,
                'canonical_ledger_checkpoint': True},
            'model_availability': 'configured_alias_present_in_authenticated_models_response',
            'actual_response_model_identity': 'pending_first_paid_response',
            'ledger_records_count': len(prefix), 'available_balance_cny': str(available),
            'Agent_started': False, 'model_calls': 0, 'Case_builds': 0})
        _write_new(run/'paid-refreeze.json', paid)
        auth['refreeze_sha256'] = sha(run/'paid-refreeze.json')
        _write_new(run/'run-config.json', config); _write_new(run/'freeze.json', config)
    return {'status': 'frozen', 'config_path': str(run/'run-config.json'),
            'refreeze_path': auth['refreeze_path'], 'config_sha256': sha(run/'run-config.json')}
