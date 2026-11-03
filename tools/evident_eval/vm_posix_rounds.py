"""Opt-in POSIX round admission. Windows stores evidence, never source trees.

External execution remains in VMLink/VMBridge. Every archived row is rechecked
before it can supply build feedback or be used by another round.
"""
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import tempfile

from . import vm_posix_archive as arc, vm_posix_recovery as recovery
from . import vm_bridge as bridge, platform_rounds as platform
from .source import save, sha

MODE='posix_archive_v1'


def _original_digest(config,inventory):
    # Website R1 binds its existing 200 native proofs with compact JSON.
    # Agent worktree/delivery hashes and legacy rounds retain ordinary JSON.
    if config.get('experiment_mode')=='website_r1':
        from .case_catalog import digest
        return digest(inventory)
    return platform.digest(inventory)


def need(ok,message):
    if not ok:raise ValueError('POSIX_round_'+message)


def enabled(config,case_id):
    route=config.get('vm_runner',{}).get('routes',{}).get(case_id,{})
    if 'source_return_mode' not in route:return False
    need(route['source_return_mode']==MODE,'unsupported_return_mode')
    bridge.validate_config(config)
    return True


def _reference(ref):
    path=recovery._plain(ref['path'])
    need(path.is_file() and sha(path)==ref['sha256'],'evidence_changed')
    if 'bytes' in ref:need(path.stat().st_size==ref['bytes'],'evidence_size_changed')
    return path


def _previous_input(request,prior,config,number):
    """Recompute the actual production guest mapping; do not accept a thin history."""
    if config.get('experiment_mode')=='validation_rounds':
        from .validation_rounds_guest import previous_input
        return previous_input(request,prior,config,number)
    from . import local_rounds
    from .vm_experiment import guest_feedback_bundle
    previous=request.get('previous',{})
    if not prior:
        need(previous.get('rows')==[],'unexpected_previous_round')
        return [],None
    need(local_rounds.next_round(prior)==number,'no_actionable_previous_round')
    for old in prior:local_rounds.validate_feedback(old,old['validation'],config)
    mapped=[]
    # Metadata-only scratch: the same production mapper validates every original
    # feedback reference and preserves raw bytes. It never materializes source.
    with tempfile.TemporaryDirectory(prefix='posix-feedback-check-') as scratch:
        for index,old in enumerate(prior):
            mapped.append(guest_feedback_bundle(old,Path(scratch)/str(index))['row'])
    need(previous.get('rows')==mapped and previous.get('workspace')==mapped[-1]['workspace'],'previous_feedback_mapping_changed')
    history=[]
    for old,guest in zip(prior,mapped):
        trajectory=Path(old['workspace'])/'output/trajectory.json'
        item=dict(case_id=old['case_id'],round=old['round'],candidate_hash=guest['delivery']['roundtrip_inventory_sha256'],
            delivery=guest['delivery'],feedback=guest['validation'],quality=guest['quality'],
            trajectory=platform.read(trajectory),trajectory_sha256=sha(trajectory))
        if guest.get('quality_review') is not None:
            item.update(quality_review=guest['quality_review'],quality_review_evidence=guest['quality_review_evidence'])
        history.append(item)
    return history,Path(prior[-1]['validation']['log_path']).read_bytes()


def _bind_source_members(raw,index):
    """Bind full terminal modes/types to the native tree snapshot, not just +x."""
    prefixes=(('workspace/original-source/','original/'),('workspace/work/repo/','candidate/'),
              ('workspace/output/agent-delivery/roundtrip/','roundtrip/'))
    expected={}
    for item in raw['files']:
        for before,after in prefixes:
            if item['path'].startswith(before):
                key=after+item['path'][len(before):]
                need(key not in expected,'duplicate_terminal_source_member')
                fields=dict(kind='symlink' if 'link' in item else 'file',mode=item['mode'])
                if 'link' in item:fields['link']=item['link']
                else:fields.update(bytes=item['bytes'],sha256=item['sha256'])
                expected[key]=fields
    actual={item['path']:item for item in index['entries'] if item['kind']!='directory'}
    need(set(actual)==set(expected),'terminal_source_member_set_changed')
    for key,fields in expected.items():
        need(all(actual[key].get(field)==value for field,value in fields.items()),'terminal_source_identity_changed:'+key)


def _checked(row,returned,request,prior,config):
    from .vm_link import verify_agent_receipt,digest
    need(enabled(config,row['case_id']),'explicit_frozen_route_required')
    need(type(row['round']) is int and 1<=row['round']<=3 and len(prior)==row['round']-1,'round_history_required')
    from .vm_authority import bound_config_sha256
    need(config.get('vm_original_trees',{}).get(row['case_id'])==row['original_hash'],'frozen_original_changed')
    need(request['config_binding_sha256']==bound_config_sha256(config)
         and request['broker']['binding'].get('config_sha256')==request['config_binding_sha256'],'frozen_request_binding_changed')
    need(request['case_id']==row['case_id'] and type(request['round']) is int and request['round']==row['round']
         and request['agent_package']['sha256']==config['package_sha256'],'request_changed')
    archive=_reference(returned['archive']);receipt=_reference(returned['receipt'])
    raw=json.loads(receipt.read_bytes());verify_agent_receipt(request,raw);recovery._completed_delivery(raw)
    need(returned['request_sha256']==digest(request) and raw['workspace']==returned['guest_job']+'/workspace'
         and raw['workspace']==row['vm_guest_workspace'],'guest_workspace_changed')
    arc.validate_receipt_archive(archive,raw,receipt_sha256=returned['receipt']['sha256'])
    audit=returned['native_audit'];folder=recovery._plain(audit['directory']);names=set()
    for item in audit['files']:
        name=item['relative'];need(name in ('source-trees.tar','source-tree-index.json','audit-proof.json') and name not in names,'audit_member_set_changed')
        names.add(name);_reference(dict(path=str(folder/name),bytes=item['bytes'],sha256=item['sha256']))
    need(names=={'source-trees.tar','source-tree-index.json','audit-proof.json'},'audit_incomplete')
    proof=platform.read(folder/'audit-proof.json');index=platform.read(folder/'source-tree-index.json')
    need(proof.get('schema')=='evident-posix-round-audit-v1' and proof.get('Agent_started') is False
         and type(proof.get('model_calls')) is int and proof['model_calls']==0
         and proof.get('source_tree_restore_verified') is True,'native_audit_required')
    origin=dict(case_id=row['case_id'],round=row['round'],request_sha256=digest(request),
        receipt_sha256=returned['receipt']['sha256'],original_hash=row['original_hash'],
        candidate_hash=raw['delivery']['roundtrip_inventory_sha256'],worktree_hash=raw['delivery']['candidate_hash'],
        dsc_sha256=raw['delivery']['dsc_sha256'])
    need(type(proof.get('round')) is int,'proof_round_type_changed')
    for key,value in origin.items():need(proof.get(key)==value,'proof_binding_changed:'+key)
    need(proof.get('origin_archive_sha256')==returned['archive']['sha256'],'raw_archive_binding_changed')
    recovery._verify_archived_sources(raw,origin,proof,folder/'source-trees.tar',index,
        original_digest=lambda inventory:_original_digest(config,inventory))
    _bind_source_members(raw,index)
    start=prior[-1]['delivery']['roundtrip_inventory_sha256'] if prior else row['original_hash']
    need(row['round_start_hash']==proof.get('round_start_hash')==start,'round_start_changed')
    need(all(old['original_hash']==row['original_hash'] and old['round']==i+1 for i,old in enumerate(prior)),'original_or_history_changed')
    expected_history,previous_log=_previous_input(request,prior,config,row['round'])
    before,after=raw['original_inventory'],raw['candidate_inventory']
    changed=sorted(k for k in set(before)|set(after) if before.get(k)!=after.get(k))
    quality=proof.get('quality',{});replay=proof.get('replay',{})
    need(quality.get('status') in ('clean','review_required','rejected')
         and quality.get('changed_paths')==changed and quality.get('net_modified')==bool(changed)
         and replay.get('verified') is True and replay.get('net_modified')==bool(changed),'quality_or_replay_changed')
    with tarfile.open(archive,'r:') as source:
        def data(name):
            member=source.getmember('workspace/'+name);need(member.isfile(),'metadata_not_file')
            return source.extractfile(member).read()
        external=json.loads(data('input/external-history.json'))
        external_original,external_start=row['original_hash'],start
        if config.get('experiment_mode')=='website_r1':
            agent_inventory={name:value for name,value in raw['original_inventory'].items()
                if '__pycache__' not in PurePosixPath(name).parts}
            external_original=external_start=platform.digest(agent_inventory)
        is_validation=config.get('experiment_mode')=='validation_rounds'
        expected_max=(config['external_max_rounds'] if is_validation else
                      1 if config.get('experiment_mode')=='website_r1' else 3)
        need(type(external['number']) is int and external['number']==row['round']
             and external.get('case_id')==row['case_id'] and external.get('max_rounds')==expected_max
             and external.get('feedback_source')==('validation_rounds' if is_validation else 'local_development') and external['original_hash']==external_original
             and external['round_start_hash']==external_start and len(external['history'])==len(prior),'guest_input_identity_changed')
        need(external['history']==expected_history,'complete_guest_history_changed')
        if previous_log is not None:
            need(data('input/initial-build.log')==previous_log,'previous_full_log_changed')
        need(json.loads(data('output/case-result.json'))==raw['result']
             and json.loads(data('agent-process-receipt.json'))==raw['agent_process'],'nested_result_changed')
        case=json.loads(data('input/case.json'))
        need(case=={**request['case'],'external_round':external},'case_input_changed')
        need(hashlib.sha256(data('input/initial-build.log')).hexdigest()==external.get('log_sha256'),'input_log_changed')
        metadata={name:data(name) for name in ('input/case.json','input/external-history.json','input/initial-build.log',
            'output/trajectory.json','agent-process-receipt.json')}
        if is_validation:
            core=data('input/validation-rounds-history.json')
            need(json.loads(core)==request.get('validation_rounds_request')
                 and platform.digest(json.loads(core))==external.get('validation_rounds_input_sha256'),
                 'complete_normalized_input_changed')
            metadata['input/validation-rounds-history.json']=core
        dsc=PurePosixPath(raw['delivery']['dsc']).name;arc.name(dsc)
        attachments={dsc:data('output/agent-delivery/'+dsc)}
        need(hashlib.sha256(attachments[dsc]).hexdigest()==raw['delivery']['dsc_sha256'],'dsc_changed')
        for item in raw['delivery']['source_files']:
            name=item['name'];arc.name(name);need(PurePosixPath(name).name==name and name not in attachments,'attachment_name_changed')
            payload=data('output/agent-delivery/'+name)
            need(len(payload)==item['bytes'] and hashlib.sha256(payload).hexdigest()==item['sha256'],'attachment_changed')
            attachments[name]=payload
    return raw,proof,metadata,attachments


def finalize_round(row,returned,request,prior,config):
    """Admit one actual archive return; no ordinary host source finalizer is used."""
    raw,proof,metadata,attachments=_checked(row,returned,request,prior,config)
    ws=recovery._plain(row['workspace']);need(not ws.exists(),'new_metadata_workspace_required')
    ws.mkdir(parents=True)
    for name,data in metadata.items():
        path=ws/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    dest=ws/'output/agent-delivery';dest.mkdir()
    for name,data in attachments.items():(dest/name).write_bytes(data)
    from .vm_link import rebase
    delivery=rebase(copy.deepcopy(raw['delivery']),raw['workspace'],str(ws).replace('\\','/'))
    row.update(result=rebase(raw['result'],raw['workspace'],str(ws).replace('\\','/')),
        delivery={**delivery,'source_origin':'agent_budget_delivery'},quality=proof['quality'],replay=proof['replay'],
        quality_history=[dict(round=old['round'],quality=old.get('quality',{})) for old in prior],
        agent_seconds=raw['result'].get('agent_wall_seconds'),cost_cny=raw['result'].get('cost_cny'),
        reserved_cny=raw['result'].get('reserved_cny'),status='delivered',
        vm_agent_evidence=returned['receipt'],vm_host_import=returned,
        posix_archive=dict(schema='evident-posix-round-admission-v1',returned=copy.deepcopy(returned),request=copy.deepcopy(request),
            prior=copy.deepcopy(prior)))
    if prior and (prior[-1].get('quality_review',{}).get('status')=='rejected' or
                  (prior[-1].get('quality_review_required') and prior[-1].get('quality_review',{}).get('status')!='clean')):
        row['quality_review_required']=True
        row['required_quality_review']=copy.deepcopy(prior[-1].get('required_quality_review') or
            dict(review=prior[-1]['quality_review'],evidence=prior[-1]['quality_review_evidence']))
    save(ws/'output/case-result.json',row['result'])
    quality=dict(schema='evident-local-quality-v1',feedback_source='local_development',case_id=row['case_id'],round=row['round'],
        original_hash=row['original_hash'],candidate_hash=delivery['roundtrip_inventory_sha256'],dsc_sha256=delivery['dsc_sha256'],review=row['quality'])
    save(ws/'output/local-quality.json',quality)
    row['quality_evidence']=dict(path=str(ws/'output/local-quality.json'),sha256=sha(ws/'output/local-quality.json'))
    if not row['quality']['net_modified']:row.update(status='unchanged',reason='original_candidate_reuses_prior_calibration_no_build')
    elif any(old['delivery']['roundtrip_inventory_sha256']==delivery['roundtrip_inventory_sha256'] for old in prior):
        row.update(status='duplicate',reason='unchanged_candidate_no_new_build_or_round')
    elif row['quality']['status']=='rejected':row.update(status='quality_rejected',reason='explicit_quality_rejection_no_build')
    return row


def verified_delivery(row,config):
    admission=row.get('posix_archive',{});need(admission.get('schema')=='evident-posix-round-admission-v1','admission_required')
    raw,proof,metadata,attachments=_checked(row,admission['returned'],admission['request'],admission['prior'],config)
    need(row['quality']==proof['quality'] and row['replay']==proof['replay'],'admitted_review_changed')
    ws=recovery._plain(row['workspace']);delivery=row['delivery']
    need(Path(delivery['dsc'])==ws/'output/agent-delivery'/PurePosixPath(raw['delivery']['dsc']).name,'flat_dsc_path_changed')
    for name,data in attachments.items():
        path=recovery._plain(ws/'output/agent-delivery'/name);need(path.is_file() and path.read_bytes()==data,'flat_attachment_changed')
    for name,data in metadata.items():
        path=recovery._plain(ws/name);need(path.is_file() and path.read_bytes()==data,'flat_metadata_changed')
    for key in ('candidate_hash','roundtrip_inventory_sha256','dsc_sha256','source_files','metadata_changes','identity'):
        need(delivery.get(key)==raw['delivery'].get(key),'admitted_delivery_changed')
    return delivery


def prepare_final(row,config):
    delivery=verified_delivery(row,config);ws=Path(row['workspace']);final=ws/'independent-final-workspace'
    need(not final.exists(),'final_metadata_already_exists')
    (final/'input').mkdir(parents=True);(final/'output').mkdir()
    for name in ('case.json','initial-build.log','external-history.json'):
        shutil.copyfile(ws/'input'/name,final/'input'/name)
    save(final/'input/delivered-source.json',delivery)
    return final


def snapshot_round(request_path,job,output,session_root,claim):
    """Linux only: inspect a completed *newly claimed* job, without Agent replay."""
    need(os.name=='posix','native_POSIX_required')
    from .vm_agent import status,operational_config
    from .vm_link import digest,verify_agent_receipt
    from .source import inventory,clean_replay
    from .controlled_runtime import verified_delivery as native_delivery
    from .quality import review_candidate
    request_path=recovery._plain(request_path);job=recovery._plain(job);output=recovery._plain(output);session_root=recovery._plain(session_root)
    request=platform.read(request_path)
    need(request_path==job/'request.json' and job==session_root/'jobs'/request['attempt_id'],'new_job_scope_changed')
    need(claim==dict(attempt_id=request['attempt_id'],case_id=request['case_id'],round=request['round'],candidate_hash=digest(request)),'launch_claim_changed')
    need(output==session_root/'audits'/('new-'+request['attempt_id']) and not output.exists(),'new_audit_scope_required')
    config=operational_config(request);need(enabled(config,request['case_id']),'explicit_frozen_route_required')
    raw=status(request,job);verify_agent_receipt(request,raw);recovery._completed_delivery(raw)
    ws=job/'workspace';delivery=native_delivery(ws,raw['delivery'])
    for name,key in [('original-source','original_inventory'),('work/repo','candidate_inventory'),('output/agent-delivery/roundtrip','roundtrip_inventory')]:
        need(inventory(ws/name)==raw[key],'native_source_changed')
    output.mkdir(parents=True)
    replay=clean_replay(ws,output/'clean-replay');quality=review_candidate(ws/'original-source',ws/'work/repo')
    roots=dict(original=ws/'original-source',candidate=ws/'work/repo',roundtrip=ws/'output/agent-delivery/roundtrip')
    tree=output/'source-trees.tar';index=arc.capture_trees(roots,tree)
    _bind_source_members(raw,index)
    arc.restore_archive(tree,output/'restored',expected=index['entries'],roots=list(roots))
    again=arc.capture_trees({label:output/'restored'/label for label in roots},output/'restored-trees.tar')
    need(index['entries']==again['entries'],'native_restore_changed')
    external=platform.read(ws/'input/external-history.json')
    original=_original_digest(config,raw['original_inventory'])
    proof=dict(schema='evident-posix-round-audit-v1',case_id=request['case_id'],round=request['round'],
        request_sha256=digest(request),receipt_sha256=sha(job/'receipt.json'),origin_archive_sha256=sha(job/'host-evidence-export.tar'),
        candidate_hash=delivery['roundtrip_inventory_sha256'],worktree_hash=delivery['candidate_hash'],dsc_sha256=delivery['dsc_sha256'],
        original_hash=original,round_start_hash=original if config.get('experiment_mode')=='website_r1' else external['round_start_hash'],
        source_tree_archive_sha256=sha(tree),source_tree_restore_verified=True,quality=quality,replay=replay,Agent_started=False,model_calls=0)
    need(status(request,job)==raw,'terminal_changed_during_snapshot')
    save(output/'source-tree-index.json',index);save(output/'audit-proof.json',proof)
    files=[]
    for name in ('source-trees.tar','source-tree-index.json','audit-proof.json'):
        path=output/name;path.chmod(0o644);files.append(dict(path=str(path),relative=name,bytes=path.stat().st_size,sha256=sha(path)))
    return dict(files=files)
