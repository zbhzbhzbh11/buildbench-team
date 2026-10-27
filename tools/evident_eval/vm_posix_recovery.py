"""No-model saved-R1 audit and proof admission for the linked-source route.

Linux owns real trees and runs the existing identity/quality/replay checks.
Windows consumes archives/proofs/flat attachments and never fabricates a tree.
"""
import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile

from . import vm_posix_archive as arc, vm_bridge as bridge, platform_rounds as platform


def need(ok,message):
    if not ok:raise ValueError('saved_R1_'+message)


def _plain(path):
    path=Path(path).absolute()
    need('..' not in path.parts,'metadata_path_traversal')
    for parent in (path,*path.parents):
        if parent.exists() or parent.is_symlink():
            need(not parent.is_symlink() and not getattr(parent.lstat(),'st_file_attributes',0)&0x400,'metadata_reparse')
    return path


def _completed_delivery(raw):
    process=raw.get('agent_process',{});result=raw.get('result',{})
    need(isinstance(process,dict) and isinstance(result,dict),'completed_Agent_required')
    need(type(process.get('exit_code')) is int and process['exit_code']==0
        and not process.get('watchdog_timeout') and process.get('cleanup_error') is None,'completed_Agent_required')
    need(result.get('model_status')=='completed' and result.get('stop_reason')=='model_finish'
        and result.get('agent_delivery',{}).get('status')=='verified','completed_model_finish_required')
    need(result.get('agent_process')==process,'Agent_process_record_changed')
    nested=result['agent_delivery'];delivery=raw['delivery']
    for key in ('dsc_sha256','candidate_hash','roundtrip_inventory_sha256','source_files','identity','metadata_changes'):
        need(nested.get(key)==delivery.get(key),'nested_delivery_changed:'+key)


def _verify_archived_sources(raw,origin,proof,tree_archive,tree_index,*,original_digest=None):
    """Shared content checks; public saved-R1 admission retains its own gates."""
    need(arc.sha(tree_archive)==proof['source_tree_archive_sha256']==tree_index['archive_sha256'],'source_archive_changed')
    checked=arc.validate_archive(tree_archive,expected=tree_index['entries'],roots=['original','candidate','roundtrip'])
    delivery=raw['delivery']
    need(origin.get('worktree_hash')==delivery.get('candidate_hash'),'working_source_identity_required')
    for label,key in [('original','original_inventory'),('candidate','candidate_inventory'),('roundtrip','roundtrip_inventory')]:
        actual=arc.source_inventory(checked,label)
        need(actual==raw[key],'source_inventory_changed:'+label)
        expected_hash=origin['original_hash'] if label=='original' else origin['worktree_hash'] if label=='candidate' else origin['candidate_hash']
        digest=original_digest if label=='original' and original_digest is not None else platform.digest
        need(digest(actual)==expected_hash,'source_digest_changed:'+label)
    before,after=raw['candidate_inventory'],raw['roundtrip_inventory']
    changed=sorted(k for k in set(before)|set(after) if before.get(k)!=after.get(k))
    need(changed==sorted(delivery.get('metadata_changes',[])),'export_normalization_not_declared')
    if changed:
        version=delivery.get('identity',{}).get('Version','')
        need(bool(re.fullmatch(r'[A-Za-z0-9.+:~_-]+',version)),'export_version_invalid')
        auto_patch='debian/patches/debian-changes-'+version;series='debian/patches/series'
        need(set(changed)<=set((auto_patch,series)),'unexpected_roundtrip_source_change')
        need(all('sha256' in after[k] and after[k].get('executable') is False for k in changed),'export_metadata_type_changed')
        with tarfile.open(tree_archive,'r:') as source:
            def read(label,key):
                try:return source.extractfile(label+'/'+key).read()
                except KeyError:return b''
            need(read('candidate','debian/source/format').strip()==b'3.0 (quilt)','quilt_normalization_required')
            old_series,new_series=read('candidate',series),read('roundtrip',series)
            need(new_series.startswith(old_series) and new_series[len(old_series):].strip()==PurePosixPath(auto_patch).name.encode(),'patch_sequence_changed')
    need(delivery.get('status')=='verified' and delivery.get('dsc_sha256')==origin['dsc_sha256']
        and delivery.get('roundtrip_inventory_sha256')==origin['candidate_hash'],'delivery_changed')
    return changed


def verify_saved_r1(origin,returned,proof,tree_archive,tree_index,flat_directory):
    need(origin.get('case_id')==bridge.ECTRANS and type(origin.get('round')) is int and origin['round']==1,'only_saved_Ectrans_R1')
    need(origin.get('Agent_ZIP_sha256')==bridge.PACKAGE_SHA,'Agent_ZIP_changed')
    ref=returned['receipt'];receipt_path=_plain(ref['path'])
    need(arc.sha(receipt_path)==ref['sha256']==origin['receipt_sha256'],'receipt_identity_changed')
    raw=json.loads(receipt_path.read_bytes())
    need(raw.get('schema')=='evident-vm-agent-receipt-v1' and raw.get('case_id')==origin['case_id']
        and raw.get('round')==1 and raw.get('request_sha256')==origin['request_sha256']==returned.get('request_sha256'),'origin_identity_changed')
    _completed_delivery(raw)
    need(proof.get('schema')=='evident-posix-saved-R1-audit-v1' and proof.get('Agent_started') is False
        and type(proof.get('model_calls')) is int and proof['model_calls']==0,'no_model_native_audit_required')
    for key in ('case_id','round','request_sha256','receipt_sha256','candidate_hash','original_hash','dsc_sha256'):
        need(proof.get(key)==origin.get(key),'proof_binding_changed:'+key)
    quality=proof.get('quality',{});replay=proof.get('replay',{})
    need(isinstance(quality,dict) and quality.get('status') in ('clean','review_required')
        and quality.get('net_modified') is True and isinstance(replay,dict)
        and proof.get('source_tree_restore_verified') is True and replay.get('verified') is True
        and replay.get('net_modified') is True,'native_replay_quality_required')
    need(proof.get('origin_archive_sha256')==origin.get('archive_sha256')==returned.get('archive',{}).get('sha256')
        and isinstance(origin.get('archive_sha256'),str),'origin_archive_binding_changed')
    changed=_verify_archived_sources(raw,origin,proof,tree_archive,tree_index)
    delivery=raw['delivery']
    folder=_plain(flat_directory);dsc_name=PurePosixPath(delivery['dsc']).name
    files=[dict(name=dsc_name,sha256=origin['dsc_sha256'])]+delivery['source_files']
    wanted={row['name']:row for row in files};need(len(wanted)==len(files),'duplicate_attachment')
    need({p.name for p in folder.iterdir()}==set(wanted),'flat_attachment_set_changed')
    for filename,row in wanted.items():
        need(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~%-]*',filename),'flat_attachment_name_invalid')
        path=_plain(folder/filename);need(path.is_file() and arc.sha(path)==row['sha256'],'flat_attachment_changed')
        if 'bytes' in row:need(path.stat().st_size==row['bytes'],'flat_attachment_size_changed')
    return dict(schema='evident-posix-R1-admission-v1',verified=True,case_id=origin['case_id'],round=1,
        candidate_hash=origin['candidate_hash'],dsc_sha256=origin['dsc_sha256'],host_source_tree_required=False,
        working_source_hash=origin['worktree_hash'],export_metadata_changes=changed,quality_status=quality['status'],
        source_tree_archive_sha256=proof['source_tree_archive_sha256'])


def claim_build_once(directory,freeze_sha256,candidate_hash):
    need(re.fullmatch('[0-9a-f]{64}',freeze_sha256 or '') and re.fullmatch('[0-9a-f]{64}',candidate_hash or ''),'invalid_build_identity')
    directory=_plain(directory);need(directory.is_dir(),'build_directory_required')
    value=dict(schema='evident-saved-R1-build-intent-v1',freeze_sha256=freeze_sha256,candidate_hash=candidate_hash,
        recovery_of_round=1,Agent_started=False,model_calls=0,maximum_attempts=1,
        at=datetime.datetime.now(datetime.timezone.utc).isoformat())
    with (directory/'recovered-build-intent.json').open('xb') as stream:
        stream.write(arc.encoded(value));stream.flush();os.fsync(stream.fileno())
    return value


def native_audit(request_path,job,output,session_root):
    """Audit the old native tree; only write inside a fresh recovery directory."""
    need(os.name=='posix','native_POSIX_required')
    from .vm_agent import status
    from .vm_link import verify_agent_receipt,digest
    from .vm_worker import Executor,held_lock,check_guest_resources
    from .controlled_runtime import verified_delivery
    from .source import inventory,clean_replay,save
    from .quality import review_candidate
    request_path=_plain(request_path);job=_plain(job);session_root=_plain(session_root);output=_plain(output)
    need(output.is_relative_to(session_root/'audits') and output!=session_root/'audits' and not output.exists(),'new_audit_scope_required')
    request=json.loads(request_path.read_bytes());need(request['case_id']==bridge.ECTRANS and request['round']==1,'only_saved_Ectrans_R1')
    need(request_path==job/'request.json','original_request_path_changed')
    with held_lock(request['global_lock']):
        probe=Executor().probe();need(probe['processes']==[] and probe['containers']==[],'VM_not_idle')
        need(probe['vm_uuid']==bridge.VM_UUID and probe['engine_id']==bridge.ENGINE,'VM_identity_changed')
        resources=check_guest_resources()
        raw=status(request,job);verify_agent_receipt(request,raw)
        _completed_delivery(raw)
        ws=job/'workspace';delivery=verified_delivery(ws,raw['delivery'])
        for suffix,key in [('original-source','original_inventory'),('work/repo','candidate_inventory'),('output/agent-delivery/roundtrip','roundtrip_inventory')]:
            need(inventory(ws/suffix)==raw[key],'old_native_inventory_changed')
        output.mkdir(parents=True,exist_ok=False)
        replay=clean_replay(ws,output/'clean-replay');quality=review_candidate(ws/'original-source',ws/'work/repo')
        flat=output/'delivered-source';flat.mkdir();flat_files=[]
        dsc=Path(delivery['dsc'])
        for source in [dsc,*[dsc.parent/item['name'] for item in delivery['source_files']]]:
            dest=flat/source.name;shutil.copyfile(source,dest)
            flat_files.append(dict(name=dest.name,bytes=dest.stat().st_size,sha256=arc.sha(dest)))
        trees=output/'source-trees.tar'
        roots=dict(original=ws/'original-source',candidate=ws/'work/repo',roundtrip=ws/'output/agent-delivery/roundtrip')
        index=arc.capture_trees(roots,trees)
        arc.restore_archive(trees,output/'restored',expected=index['entries'],roots=list(roots))
        again=arc.capture_trees({label:output/'restored'/label for label in roots},output/'restored-source-trees.tar')
        need(index['entries']==again['entries'],'native_restore_metadata_changed')
        for label,key in [('original','original_inventory'),('candidate','candidate_inventory'),('roundtrip','roundtrip_inventory')]:
            need(arc.source_inventory(index,label)==raw[key],'archive_source_projection_changed')
        need(status(request,job)==raw,'old_receipt_evidence_changed_during_audit')
        (output/'agent-exit.json').write_bytes((ws/'agent-process-receipt.json').read_bytes())
        proof=dict(schema='evident-posix-saved-R1-audit-v1',case_id=request['case_id'],round=1,
            request_sha256=digest(request),receipt_sha256=arc.sha(job/'receipt.json'),
            origin_archive_sha256=arc.sha(job/'host-evidence-export.tar'),
            candidate_hash=delivery['roundtrip_inventory_sha256'],original_hash=platform.digest(raw['original_inventory']),
            dsc_sha256=delivery['dsc_sha256'],source_tree_archive_sha256=arc.sha(trees),source_tree_restore_verified=True,
            source_tree_directory_evidence='current native directory metadata; old receipt omitted historical empty dirs/modes',
            replay=replay,quality=quality,flat_files=flat_files,model_calls=0,Agent_started=False,
            native_probe=probe,resources=resources,at=datetime.datetime.now(datetime.timezone.utc).isoformat())
        save(output/'source-tree-index.json',index);save(output/'audit-proof.json',proof)
        exports=['source-trees.tar','source-tree-index.json','audit-proof.json','agent-exit.json',
            'clean-replay/repair.diff','clean-replay/replay-audit.json','clean-replay/apply.log']
        exports+=['delivered-source/'+f['name'] for f in flat_files]
        rows=[]
        for relative in exports:
            path=output/relative
            if not path.exists():continue
            path.chmod(0o644)
            rows.append(dict(path=str(path),relative=relative,bytes=path.stat().st_size,sha256=arc.sha(path)))
        save(output/'exports.json',dict(files=rows))
        return dict(files=rows,proof=proof)
