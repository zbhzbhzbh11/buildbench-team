"""Identity-bound archived official terminal observations; log completeness is separate."""
import hashlib
import json
import re

from .identity import digest,identity_digest


def _validator_observations(text,case_id,task_id):
    if not isinstance(text,str):return {'identity':'unknown','values':[],'invalid':True}
    pattern=r'''(?m)^[ \t]*-[ \t]*term:[ \t]*(?:"任务 ID"|任务 ID|Task ID)[ \t]*\r?\n[ \t]*-[ \t]*definition:[ \t]*\r?\n[ \t]*-[ \t]*code:[ \t]*["']?(DV-[A-Za-z0-9-]+)["']?[ \t]*$'''
    ids=re.findall(pattern,text)
    if len(ids)!=1 or ids[0]!=task_id:return {'identity':'mismatch','values':[],'invalid':True}
    values=[];invalid=False
    for match in re.finditer(r'\[Build-Bench\] Validator (build-result|build-diagnostics)\.json:\s*',text):
        tail=text[match.end():]
        for variant in [tail,tail.replace('\\"','"').replace('\\n','\n')]:
            try:
                value,_=json.JSONDecoder().raw_decode(variant.lstrip())
            except (ValueError,TypeError):
                continue
            if isinstance(value,dict) and value.get('case_id')==case_id:
                if match.group(1)=='build-diagnostics':
                    execution=value.get('execution',{})
                    if (value.get('schema_version')!='1.0' or not isinstance(execution,dict)
                            or execution.get('launched') is not True or execution.get('reached_real_build') is not True
                            or (value.get('status')=='succeeded' and execution.get('stage')!='completed')):
                        invalid=True;break
                if not isinstance(value.get('status'),str) or not isinstance(value.get('target_arch'),str):invalid=True;break
                values.append(value)
                break
    return {'identity':'matched','values':values,'invalid':invalid}


def extract_validator_result(text,case_id,task_id):
    observation=_validator_observations(text,case_id,task_id)
    values=observation['values']
    if observation['identity']!='matched' or observation['invalid'] or not values or any((v.get('status'),v.get('target_arch'))!=(values[0].get('status'),values[0].get('target_arch')) for v in values):
        return None
    return values[0] if values[0].get('status')=='succeeded' else None


def _agent_binding(config,cid,number,candidate,book,snapshot):
    matches=[r for r in book.get('cases',{}).get(cid,[]) if r.get('case_id')==cid and r.get('round')==number]
    if len(matches)!=1:return None
    row=matches[0];request_ref=row.get('vm_request');receipt_ref=row.get('vm_agent_evidence')
    if not isinstance(request_ref,dict) or not isinstance(receipt_ref,dict):return None
    request=snapshot.json(request_ref);receipt=snapshot.json(receipt_ref)
    if not isinstance(request,dict) or not isinstance(receipt,dict):return None
    case=next(c for c in config['cases'] if c['case_id']==cid)
    binding=receipt.get('binding',{});delivery=receipt.get('delivery',{})
    ok=(request.get('schema')=='evident-vm-agent-request-v1' and receipt.get('schema')=='evident-vm-agent-receipt-v1'
        and request.get('case_id')==receipt.get('case_id')==binding.get('case_id')==cid
        and request.get('round')==receipt.get('round')==binding.get('round')==number
        and receipt.get('request_sha256')==digest(request)
        and request.get('broker',{}).get('binding')==binding
        and request.get('agent_package',{}).get('sha256')==binding.get('package_sha256')==config['identity']['agent_zip_sha256']
        and request.get('case',{}).get('integrity',{}).get('source_input_aggregate_sha256')==case['source_sha256']
        and delivery.get('dsc_sha256')==candidate['dsc_sha256']
        and delivery.get('roundtrip_inventory_sha256')==candidate['tree_sha256']
        and delivery.get('source_origin')=='agent_budget_delivery'
        and row.get('original_hash')==case['original_tree_sha256'])
    if not ok:return None
    # vm_agent v1's inventory digest differs from request encoding. Preserve both.
    inventory=receipt.get('roundtrip_inventory')
    if not isinstance(inventory,dict) or hashlib.sha256(json.dumps(inventory,sort_keys=True).encode()).hexdigest()!=candidate['tree_sha256']:
        return None
    original=receipt.get('original_inventory')
    if not isinstance(original,dict) or hashlib.sha256(json.dumps(original,sort_keys=True).encode()).hexdigest()!=case['original_tree_sha256']:
        return None
    return [request_ref,receipt_ref]


def adapt_official_terminal(config,raw,source,snapshot):
    from .adapters import adapt_official_final
    if not isinstance(raw,dict) or raw.get('schema')!='evident-final-official-terminal-observation-v1':
        snapshot.issue('official_terminal_unknown_schema',source.get('path'));return []
    cid=raw.get('case_id')
    if cid not in {c['case_id'] for c in config['cases']}:
        snapshot.issue('official_terminal_case_outside_frozen_set',source.get('path'),case_id=cid);return []
    reconciliation_ref=source.get('reconciliation')
    reconciliation=snapshot.json(reconciliation_ref) if reconciliation_ref else None
    if not isinstance(reconciliation,dict):return []
    queued_source={**source,**reconciliation_ref}
    # This validates original selection/book/intent/ZIP bytes, not a fabricated receipt.
    queued=adapt_official_final(config,reconciliation,queued_source,snapshot)
    bases=[r for r in queued if r['case_id']==cid]
    if len(bases)!=1:return []
    base=bases[0]
    if (raw.get('task_id')!=base['task_id'] or raw.get('source_url')!=base['source_url']
            or raw.get('bundle_sha256')!=reconciliation.get('bundle_sha256')
            or raw.get('upload_id')!=reconciliation.get('upload_id')
            or raw.get('dsc_sha256')!=base['dsc_sha256']):
        snapshot.issue('official_terminal_candidate_or_task_mismatch',source['path'],case_id=cid);return []
    selection=snapshot.json(source['selection']);book=snapshot.json(source['local_rounds'])
    selected=selection.get('candidates',{}).get(cid,{})
    number=selected.get('round')
    if raw.get('selected_round')!=number:
        snapshot.issue('official_terminal_selected_round_mismatch',source['path'],case_id=cid);return []
    candidate={'tree_sha256':base['candidate_sha256'],'dsc_sha256':base['dsc_sha256']}
    owner_refs=_agent_binding(config,cid,number,candidate,book,snapshot)
    if not owner_refs:
        snapshot.issue('official_terminal_agent_origin_unverified',source['path'],case_id=cid);return []
    expected_arch=next(c['target_arch'] for c in config['cases'] if c['case_id']==cid)
    raw_result=None;result_refs=[];observations=[];conflict=False
    for ref in raw.get('evidence',[]):
        if not isinstance(ref,dict) or not isinstance(ref.get('path'),str):
            conflict=True;continue
        data=snapshot.read(ref)
        if not ref['path'].endswith('.dom.txt'):continue
        if data is None:conflict=True;continue
        result_refs.append(ref)
        try:parsed=_validator_observations(data.decode('utf-8-sig'),cid,raw['task_id'])
        except UnicodeError:conflict=True;continue
        if parsed['identity']!='matched' or parsed['invalid']:conflict=True
        for result in parsed['values']:
            observations.append({'evidence':ref,'result':result})
            if result.get('status')!='succeeded' or result.get('target_arch')!=expected_arch:conflict=True
            else:raw_result=result
    if conflict:
        snapshot.issue('official_terminal_evidence_conflict_or_identity_pending',source['path'],case_id=cid);return []
    if raw.get('status')!='success' or raw.get('official_status_text')!='通过' or raw_result is None:
        snapshot.issue('official_raw_succeeded_not_proven',source['path'],case_id=cid);return []
    terminal_ref={'path':source['path'],'sha256':source['sha256']}
    evidence=[terminal_ref,*result_refs,source['freeze'],source['selection'],source['upload_intent'],source['local_rounds'],reconciliation_ref,*owner_refs]
    # Keep the uploaded ZIP ref; it was verified by adapt_official_final.
    intent=snapshot.json(source['upload_intent']);evidence.append({'path':intent['path'],'sha256':intent['sha256']})
    full=raw.get('full_log_obtained')
    completeness=snapshot.json(raw['log_completeness']) if isinstance(raw.get('log_completeness'),dict) else None
    if full is None and isinstance(completeness,dict):
        for key in ['complete_public_log','full_log_obtained','complete','is_complete']:
            if type(completeness.get(key)) is bool:full=completeness[key];break
        if (full is None and completeness.get('schema')=='evident-official-log-completeness-v1'
                and completeness.get('full_latest_build_output_start_through_completed_present') is True
                and completeness.get('explicit_truncation_marker_in_latest_output') is False):full=True
    if full is not True:
        snapshot.issue('official_result_confirmed_full_log_missing',source['path'],case_id=cid)
    if isinstance(raw.get('official_log'),dict):snapshot.read(raw['official_log'])
    binding={'schema':'buildbench.verified-official-binding.v1','experiment_identity_sha256':identity_digest(config),
             'agent_git_sha':config['identity']['agent_git_sha'],'agent_zip_sha256':config['identity']['agent_zip_sha256'],
             'case_id':cid,'source_sha256':base['source_sha256'],'selected_round':number,
             'candidate_sha256':candidate['tree_sha256'],'dsc_sha256':candidate['dsc_sha256'],
             'purpose':'agent_repair_evaluation','evidence':evidence,
             'scope':'actual frozen official upload; local round attribution/checklist remains independent'}
    return [{**base,'receipt_id':base['receipt_id']+':terminal','revision':base['revision']+1,'supersedes':base['receipt_id'],
             'observed_at':raw['observed_at_utc'],'raw_status':'succeeded','receipt_raw_status':raw['status'],
             'official_status_text':raw['official_status_text'],'official_validator_result':raw_result,
             'official_validator_observations':observations,
             'full_log_obtained':full,'log_completeness_record':completeness,'evidence':evidence,'official_binding':binding,
             '_source':terminal_ref,'raw_official_record':raw}]
