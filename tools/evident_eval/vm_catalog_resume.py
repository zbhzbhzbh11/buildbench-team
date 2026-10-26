"""Evidence-bound catalog continuation. Reads history; never replays an episode."""
import copy
from pathlib import Path

from . import vm_resume as legacy,vm_bridge as bridge,platform_rounds as p,local_rounds as local
from .source import sha

SCHEMA='buildbench-catalog-resume-manifest-v1'
AGENT='42b3326893e0652e641293b78d571880548af097'


def require_restored_source_identity(request,raw,original,returned,config,config_sha256):
    legacy.need(request.get('config_sha256')==config_sha256
        and request.get('config_binding_sha256')==legacy.authority.bound_config_sha256(config)
        and request.get('agent_package',{}).get('sha256')==config['package_sha256']
        and original['vm_job']==legacy.remote_child(config['vm_session_root'],'jobs/'+request['attempt_id'])
        and original['vm_guest_workspace']==raw['workspace']==original['vm_job']+'/workspace'
        and original['vm_agent_evidence']['sha256']==returned['receipt']['sha256'],
        'catalog_restored_source_config_binding_changed')


def require_restored_feedback_identity(row,actual,admission):
    feedback=row['validation']
    legacy.need(feedback.get('case_id')==row['case_id']==admission['case_id']
        and feedback.get('round')==row['round']==admission['round']==1
        and feedback.get('candidate_hash')==actual.get('candidate_hash')==admission['candidate_hash']
        and feedback.get('dsc_sha256')==row['delivery']['dsc_sha256']==admission['dsc_sha256'],
        'catalog_restored_feedback_candidate_identity')
    for key in ('vm_request_evidence','vm_receipt_evidence','agent_exit_evidence'):
        legacy.need(feedback.get(key,{}).get('sha256')==actual.get(key,{}).get('sha256')
            and isinstance(actual.get(key,{}).get('sha256'),str),'catalog_restored_feedback_evidence_changed:'+key)


def restored_row(reference, original, config, config_sha256):
    """Accept only the separately recovered, native-audited Ectrans R1."""
    from . import vm_posix_recovery as recovery
    value=legacy.pinned(reference,'restored_history')
    legacy.need(value.get('schema')=='buildbench-restored-history-row-v1','catalog_restored_schema')
    row=value['row'];origin=legacy.pinned(value['origin'],'restored_origin')
    returned=legacy.pinned(value['returned'],'restored_return')
    proof=legacy.pinned(value['proof'],'restored_proof');index=legacy.pinned(value['index'],'restored_index')
    result=legacy.pinned(value['result'],'restored_result')
    tree=Path(value['tree']['path']);legacy.need(sha(tree)==value['tree']['sha256'],'catalog_restored_tree_changed')
    admission=recovery.verify_saved_r1(origin,returned,proof,tree,index,value['flat_directory'])
    raw=legacy.pinned(returned['receipt'],'restored_receipt')
    request=legacy.pinned(original['vm_request'],'restored_Agent_request')
    legacy.verify_agent_receipt(request,raw)
    require_restored_source_identity(request,raw,original,returned,config,config_sha256)
    legacy.need(original['case_id']==bridge.ECTRANS and row['round']==original['round']==1
        and raw['request_sha256']==bridge.request_digest(request)==origin['request_sha256'],
        'catalog_restored_original_lineage')
    for key in ('case_id','round','original_hash','round_start_hash','vm_job','vm_guest_workspace','vm_request','vm_intent','vm_agent_evidence','result'):
        legacy.need(row.get(key)==original.get(key),'catalog_restored_row_changed:'+key)
    legacy.need(row['status']=='delivered' and row['quality']==proof['quality'] and row['replay']==proof['replay'],
        'catalog_restored_quality_changed')
    delivery=row['delivery'];raw_delivery=raw['delivery']
    legacy.need({k:v for k,v in delivery.items() if k!='dsc'}=={k:v for k,v in raw_delivery.items() if k!='dsc'}
        and sha(delivery['dsc'])==admission['dsc_sha256'],'catalog_restored_delivery_changed')
    feedback=row['validation'];actual=result['feedback']
    require_restored_feedback_identity(row,actual,admission)
    for key in ('validator','candidate_hash','status','phase','actionable','official_environment','log_complete'):
        legacy.need(feedback.get(key)==actual.get(key),'catalog_restored_feedback_changed:'+key)
    legacy.need(result.get('Agent_started') is False and result.get('model_calls')==0
        and result['real_check_exit']==0 and result['real_build_exit']==1
        and result['source_admission']==admission and feedback['status']=='build_failed'
        and feedback['actionable'] is True and feedback['phase']=='build'
        and sha(feedback['log_path'])==sha(actual['log_path'])==feedback['log_sha256'],
        'catalog_restored_trusted_feedback_required')
    build_request=legacy.pinned(actual['vm_request_evidence'],'restored_build_request')
    build_receipt=legacy.pinned(actual['vm_receipt_evidence'],'restored_build_receipt')
    build_directory=Path(actual['vm_receipt_evidence']['path']).parent
    bridge.verify_receipt(build_request,build_receipt,build_directory)
    legacy.need(Path(actual['log_path']).resolve()==(build_directory/build_receipt['log']).resolve(),
        'catalog_restored_log_not_raw_receipt')
    for key in ('vm_request_evidence','vm_receipt_evidence','agent_exit_evidence'):
        path=legacy.normal(feedback[key]['path'])
        legacy.need(path.is_file() and sha(path)==actual[key]['sha256'],
            'catalog_restored_derived_feedback_evidence_changed:'+key)
    legacy.need(build_request['candidate_hash']==build_receipt['candidate_hash']==admission['candidate_hash']
        and build_receipt['request_sha256']==bridge.request_digest(build_request)
        and build_receipt['status']=='source_failure' and build_receipt['returncode']==1,
        'catalog_restored_build_binding')
    # Derived host files are immutable inputs to the continuation, not edits to
    # the old run. Raw source/receipt validation above remains authoritative.
    for ref in value['derived_files']:
        path=legacy.normal(ref['path'])
        legacy.need(path.is_file() and not path.is_symlink() and sha(path)==ref['sha256'],
            'catalog_restored_derived_file_changed')
    return row


def verify_source_row(row,config):
    from . import vm_posix_rounds as posix
    legacy.need(bool(row.get('posix_archive')),'catalog_resume_native_archive_required')
    posix.verified_delivery(row,config)
    local.validate_feedback(row,row['validation'],config)
    return True


def build_manifest(source_run,case_ids,restored=None):
    root=Path(source_run).resolve();config_ref=legacy.ref(root/'run-config.json')
    config=legacy.pinned(config_ref,'catalog_source_config');freeze=legacy.ref(root/'freeze.json')
    legacy.need(legacy.pinned(freeze,'catalog_source_freeze')==config,'catalog_resume_source_freeze_changed')
    legacy.need(config.get('frozen') is True and config.get('mode')=='development'
        and config.get('agent_source_commit')==AGENT and config.get('package_sha256')==bridge.PACKAGE_SHA
        and config.get('external_max_rounds')==3
        and legacy.authority._same_path(config.get('ledger_path'),legacy.authority.CANONICAL_LEDGER),
        'catalog_resume_original_contract_changed')
    legacy.remote_child(config['vm_session_root'],'scope-check')
    legacy.need(case_ids and len(set(case_ids))==len(case_ids) and all(cid in config['case_ids'] for cid in case_ids),
        'catalog_resume_case_subset_invalid')
    book_ref=legacy.ref(root/'local-rounds.json');book=legacy.pinned(book_ref,'catalog_source_book');entries=[]
    restored=restored or {}
    for cid in case_ids:
        rows=book['cases'][cid]
        legacy.need(rows and len(rows)<=2 and [r['round'] for r in rows]==list(range(1,len(rows)+1)),
            'catalog_resume_round_history_invalid')
        derived=[]
        for original in rows:
            if cid in restored:
                legacy.need(len(rows)==1,'catalog_resume_restored_R1_only')
                row=restored_row(restored[cid],original,config,config_ref['sha256'])
            else:
                row=original
                legacy.need(row.get('status') in ('delivered','quality_failed'),'catalog_resume_nonterminal_or_stopped_history')
                verify_source_row(row,config)
            derived.append(row)
        legacy.need(local.next_round(derived)==len(derived)+1,'catalog_resume_no_actionable_next_round')
        roots={str(row['round']):(legacy.authorized_source(config,row) if row.get('imported_agent_from') is not None
                    else config['vm_session_root']) for row in derived}
        entries.append(dict(case_id=cid,rows=copy.deepcopy(derived),source_session_roots=roots))
    return dict(schema=SCHEMA,source_run=str(root),source_config=config_ref,source_freeze=freeze,
        source_book=book_ref,source_session_root=config['vm_session_root'],case_ids=list(case_ids),
        inherited_rows=entries,restored=copy.deepcopy(restored),rounds_consumed={x['case_id']:len(x['rows']) for x in entries},
        Agent_restarted=False,max_total_rounds_per_case=3)


def validate_manifest(path,expected_sha256=None,new_config=None):
    reference=legacy.ref(path)
    legacy.need(expected_sha256 is None or expected_sha256==reference['sha256'],'catalog_resume_manifest_changed')
    value=legacy.pinned(reference,'catalog_resume_manifest')
    legacy.need(value==build_manifest(value['source_run'],value['case_ids'],value.get('restored')),
        'catalog_resume_history_changed')
    if new_config is not None:
        old=legacy.pinned(value['source_config'],'catalog_old_config')
        keys=('mode','agent_source_commit','package_sha256','provider','source_archive_sha256','external_max_rounds')
        legacy.need(all(old.get(k)==new_config.get(k) for k in keys)
            and new_config['case_ids']==value['case_ids'] and new_config['vm_session_root']!=value['source_session_root']
            and legacy.authority._same_path(new_config.get('ledger_path'),old['ledger_path'])
            and all(new_config['vm_original_trees'][cid]==old['vm_original_trees'][cid] for cid in value['case_ids'])
            and new_config['controlled_runtime']['agent_total_seconds']==1200
            and new_config['controlled_runtime']['delivery_policy']=='after_delivery',
            'catalog_resume_new_contract_changed')
    return value


def binding(path,new_config=None):
    value=validate_manifest(path,new_config=new_config)
    contracts={}
    for entry in value['inherited_rows']:
        for row in entry['rows']:
            request=legacy.pinned(row['validation']['vm_request_evidence'],'catalog_feedback_request')
            keys=('case_id','round','candidate_hash','dsc_sha256','vm_runner_sha256','route',
                  'serial_root','expected_vm_uuid','expected_engine_id')
            contracts[row['case_id']+':'+str(row['round'])]=dict(
                request_sha256=row['validation']['vm_request_evidence']['sha256'],
                **{k:request[k] for k in keys})
    return dict(schema='evident-vm-resume-binding-v1',**legacy.ref(path),manifest_schema=SCHEMA,
        source_session_root=value['source_session_root'],rounds_consumed=value['rounds_consumed'],
        feedback_contracts=contracts)


def source(config,row):
    bound=config.get('vm_resume',{})
    legacy.need(row.get('imported_agent_from')==bound and bound.get('manifest_schema')==SCHEMA,
        'catalog_resume_imported_binding_changed')
    value=validate_manifest(bound['path'],bound['sha256'],config)
    legacy.need(bound==binding(bound['path'],config),'catalog_resume_full_binding_changed')
    matching=[r for x in value['inherited_rows'] for r in x['rows'] if r['case_id']==row.get('case_id') and r['round']==row.get('round')]
    strip=lambda item:{k:v for k,v in item.items() if k!='imported_agent_from'}
    legacy.need(len(matching)==1 and strip(row)==strip(matching[0]),
        'catalog_resume_imported_row_changed')
    return value,matching[0],legacy.pinned(value['source_config'],'catalog_feedback_config')


def authorized_source(config,row):
    value,old,_=source(config,row)
    entry=next(x for x in value['inherited_rows'] if x['case_id']==row['case_id'])
    return entry['source_session_roots'][str(row['round'])]


def verified_delivery(row,config):
    value,old,old_config=source(config,row)
    if row['case_id'] not in value['restored']:
        from .vm_posix_rounds import verified_delivery as verify
        return verify(old,old_config)
    return old['delivery']


def validate_feedback(row,feedback,config):
    value,old,old_config=source(config,row)
    legacy.need(feedback==old['validation'],'catalog_resume_feedback_changed')
    if row['case_id'] not in value['restored']:local.validate_feedback(old,feedback,old_config)
    return feedback
