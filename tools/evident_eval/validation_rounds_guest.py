"""Native multi-round input preparation; Windows handles metadata and tar only.

Official fragments retain their scope. They are never relabeled as complete
local build logs. The immutable Agent and its tool policy are unchanged.
"""
from __future__ import annotations

import copy
from pathlib import Path
import shutil

from . import platform_rounds as platform
from .source import save,sha,inventory
from .validation_rounds_vm import validate_agent_request,need

SOURCE='validation_rounds'


def prepare_initial_input(request,workspace,config):
    """Reuse the streaming original-log path; never materialize a giant ZIP read."""
    from . import source
    expected=config.get('validation_initial_log_sha256s',{}).get(request['case']['case_id'])
    need(isinstance(expected,str) and len(expected)==64,'frozen_original_log_identity_required')
    source.prepare_case(request['source_archive']['path'],request['case'],workspace,website_r1=True,
        max_initial_log_bytes=config.get('validation_max_initial_log_bytes'))
    record=platform.read(Path(workspace)/'input/log-input.json')
    need(record['original']['sha256']==expected,'original_log_identity_changed')
    tree=platform.digest(inventory(Path(workspace)/'original-source'))
    return dict(number=1,max_rounds=config['external_max_rounds'] if 'external_max_rounds' in config else 3,
        case_id=request['case']['case_id'],original_hash=tree,round_start_hash=tree,history=[],
        log_sha256=sha(Path(workspace)/'input/initial-build.log'))


def checked_log(log):
    from .vm_posix_recovery import _plain
    path=_plain(log.get('path',''))
    need(path.is_file(), 'feedback_log_path')
    need(type(log.get('bytes')) is int and 0<log['bytes']<=16*1024*1024
         and path.stat().st_size==log['bytes'] and sha(path)==log.get('sha256'), 'feedback_log_changed')
    need(log.get('completeness') in ('full_public','public_excerpt','truncated','unknown'), 'feedback_log_scope')
    return path


def feedback_bundle(row,stage_dir):
    """Create only metadata/log copies for installation in an old guest job."""
    from .vm_posix_recovery import _plain
    destination=_plain(stage_dir)
    need(not destination.exists(), 'new_feedback_destination_required')
    feedback=copy.deepcopy(row['validation']);log=checked_log(feedback['log'])
    ws=_plain(row['workspace']);trajectory=_plain(ws/'output/trajectory.json')
    need(trajectory.is_file(), 'trajectory_required')
    guest=row['vm_guest_workspace'].rstrip('/')
    need(guest.endswith('/workspace') and '/jobs/' in guest, 'guest_workspace_scope')
    destination.mkdir(parents=True)
    output=destination/'output';output.mkdir()
    shutil.copyfile(log,output/'validation-feedback.log')
    feedback['log']['path']=guest+'/output/validation-feedback.log'
    save(output/'validation-feedback.json',feedback)
    mapped=copy.deepcopy(row)
    from .vm_link import rebase
    mapped=rebase(mapped,str(ws).replace('\\','/'),guest)
    mapped.update(workspace=guest,validation=feedback)
    mapped.pop('posix_archive',None)
    mapped.pop('vm_intent',None);mapped.pop('vm_host_import',None)
    files=[dict(path=p.relative_to(destination).as_posix(),bytes=p.stat().st_size,sha256=sha(p))
           for p in sorted(output.iterdir())]
    return dict(schema='buildbench-validation-rounds-feedback-bundle-v1',workspace=guest,
                stage_dir=str(destination),files=files,row=mapped)


def bind_external_history(workspace,external,request):
    validate_agent_request(request)
    need(external['number']==request['round'] and external['case_id']==request['case_id'], 'external_round_changed')
    # original input SHA and native extracted tree SHA are distinct identities.
    value=copy.deepcopy(request)
    save(Path(workspace)/'input/validation-rounds-history.json',value)
    external.update(feedback_source=SOURCE,validation_rounds_input_sha256=platform.digest(value))
    save(Path(workspace)/'input/external-history.json',external)
    return external


def _feedback_request(value):
    result={key:value[key] for key in ('experiment_id','case_id','round','candidate_sha256','original_sha256','task_id','route')}
    if 'bundle_sha256' in value:result['bundle_sha256']=value['bundle_sha256']
    return result


def validate_prior(row,value,config):
    from .validation_feedback import validate_feedback
    need(value.get('candidate_sha256')==row['delivery']['roundtrip_inventory_sha256']
         and value.get('case_id')==row['case_id'] and value.get('round')==row['round'], 'native_feedback_identity')
    checked=validate_feedback(_feedback_request(value),value,config.get('validation_allowed_roots',[]))
    need(checked.get('status')=='failed' and checked.get('category')=='source_failure'
         and checked.get('actionable') is True, 'source_feedback_required')
    checked_log(value['log'])


def prepare_agent_workspace(request,job,config):
    """Reuse dpkg-source roundtrip continuation on Linux; never replay patches."""
    import os
    need(os.name=='posix','native_POSIX_required')
    core=request.get('validation_rounds_request',{})
    validate_agent_request(core)
    binding=config['validation_rounds_binding']
    need(core['experiment_id']==binding['experiment_id'] and core['freeze_sha256']==binding['freeze_sha256']
         and core['case_id']==request['case_id'] and core['round']==request['round'], 'guest_core_binding')
    need(core['original_sha256']==binding['original_sha256s'].get(core['case_id'])
         and core['round']<=config['external_max_rounds'], 'guest_original_or_round_changed')
    previous=request.get('previous',{});rows=previous.get('rows',[])
    need(len(rows)==core['round']-1, 'native_complete_history_required')
    for old,archived in zip(rows,core['history']):
        need(old['case_id']==archived['case_id'] and old['round']==archived['round']
             and old['delivery']['roundtrip_inventory_sha256']==archived['candidate']['tree_sha256'], 'native_history_candidate_changed')
        validate_prior(old,old['validation'],config)
    if rows:
        need(rows[-1]['validation']==core['feedback'], 'native_latest_feedback_changed')
    # prepare_round consumes legacy log_path fields internally. Preserve the
    # normalized feedback separately in the complete public request/history.
    compat=copy.deepcopy(rows)
    for row in compat:
        row['validation']['log_path']=row['validation']['log']['path']
    if not rows:external=prepare_initial_input(request,Path(job)/'workspace',config)
    else:
        external=platform.prepare_round(request['source_archive']['path'],request['case'],Path(job)/'workspace',
            previous.get('workspace'),compat,feedback_source=SOURCE,
            feedback_validator=lambda row,value:validate_prior(row,{k:v for k,v in value.items() if k!='log_path'},config),
            round_selector=lambda old:len(old)+1 if len(old)<config['external_max_rounds'] else None)
    external['max_rounds']=config['external_max_rounds']
    ws=Path(job)/'workspace'
    native_original=config['vm_original_trees'][request['case_id']]
    need(platform.digest(inventory(ws/'original-source'))==native_original, 'native_original_tree_changed')
    if rows:
        need(external['round_start_hash']==core['input_candidate_sha256'], 'native_start_candidate_changed')
        need((ws/'input/initial-build.log').read_bytes()==checked_log(core['feedback']['log']).read_bytes(), 'native_latest_log_changed')
    bind_external_history(ws,external,core)
    save(ws/'input/case.json',{**request['case'],'external_round':external})
    return external


def previous_input(request,prior,config,number):
    """Host rederives guest evidence mapping before POSIX admission."""
    import tempfile
    core=request.get('validation_rounds_request',{});validate_agent_request(core)
    need(core['round']==number and len(prior)==number-1,'previous_round_identity')
    binding=config['validation_rounds_binding']
    need(core['experiment_id']==binding['experiment_id'] and core['freeze_sha256']==binding['freeze_sha256']
         and core['original_sha256']==binding['original_sha256s'].get(core['case_id']), 'previous_original_input_binding')
    if not prior:
        need(request.get('previous',{}).get('rows')==[], 'unexpected_previous_round')
        return [],None
    mapped=[]
    # Temporary metadata only; source tar members are never materialized here.
    with tempfile.TemporaryDirectory(prefix='validation-feedback-',dir=config.get('validation_scratch_root')) as scratch:
        for index,row in enumerate(prior):
            validate_prior(row,row['validation'],config)
            mapped.append(feedback_bundle(row,Path(scratch)/str(index))['row'])
    need(request['previous'].get('rows')==mapped and request['previous'].get('workspace')==mapped[-1]['workspace'],
         'previous_feedback_mapping_changed')
    for archived,guest in zip(core['history'],mapped):
        need(archived['candidate']['tree_sha256']==guest['delivery']['roundtrip_inventory_sha256']
             and archived['feedback']==guest['validation'], 'normalized_history_changed')
    history=[]
    for row,guest in zip(prior,mapped):
        trajectory=Path(row['workspace'])/'output/trajectory.json'
        feedback=copy.deepcopy(guest['validation']);feedback['log_path']=feedback['log']['path']
        history.append(dict(case_id=row['case_id'],round=row['round'],candidate_hash=guest['delivery']['roundtrip_inventory_sha256'],
            delivery=guest['delivery'],feedback=feedback,quality=guest['quality'],
            trajectory=platform.read(trajectory),trajectory_sha256=sha(trajectory)))
    return history,checked_log(prior[-1]['validation']['log']).read_bytes()
