"""Explicit source-only archival recovery. No Agent, network or budget API.

Only a hash-bound manifest authorizes one new derived export. Original Case
receipts and source are read-only. A partial destination is never resumed.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tarfile
from types import ModuleType

MANIFEST_SCHEMA='buildbench-old-route-delivery-recovery-manifest-v1'
RECEIPT_SCHEMA='buildbench-old-route-delivery-recovery-receipt-v1'
NATIVE_SHA256='d94b208f74709e286d86d6fd0a6613fa1e0d760a51c200bbeb06bcaefd452bba'
AGENT_SHA256='68ebc97972e40b67c882c2e24822793502c338448c0eede347176461735923a7'
REFS=('group','config','original_execution','preparation','process_start','process_exit',
      'process_cleanup','agent_result','agent_run_report','claim','native_snapshot',
      'baseline','native_module','sourcepack_module','agent_zip','case_metadata','source_tree')


def need(value,reason):
    if not value:raise ValueError('delivery_recovery_'+reason)


def encoded(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def digest(value):return hashlib.sha256(encoded(value)).hexdigest()


def plain(value):
    path=Path(value)
    need(path.is_absolute() and '..' not in path.parts,'absolute_plain_path_required')
    for part in (*reversed(path.parents),path):
        if os.path.lexists(part):
            info=part.lstat()
            need(not stat.S_ISLNK(info.st_mode) and not getattr(info,'st_file_attributes',0)&0x400,'linked_path')
    return path


def file_ref(path):
    path=plain(path);info=path.lstat()
    need(stat.S_ISREG(info.st_mode) and info.st_nlink==1,'plain_reference_required')
    raw=path.read_bytes()
    return dict(path=str(path),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())


def checked(reference):
    need(isinstance(reference,dict) and set(reference)=={'path','bytes','sha256'}
         and file_ref(reference['path'])==reference,'reference_changed')
    return Path(reference['path']).read_bytes()


def document(reference):return json.loads(checked(reference))


def load(reference,name):
    module=ModuleType(name);module.__file__=reference['path'];sys.modules[name]=module
    exec(compile(checked(reference),reference['path'],'exec',dont_inherit=True),module.__dict__)
    return module


def process_finished(identity):
    """Exact old identity only; unreadable /proc is not proof of death."""
    try:
        need(type(identity['pid']) is int and identity['pid']>0 and type(identity['proc_start_ticks']) is int
             and identity['proc_start_ticks']>0 and isinstance(identity['boot_id'],str),'process_identity_invalid')
        if Path('/proc/sys/kernel/random/boot_id').read_text().strip()!=identity['boot_id']:return True
        path=Path('/proc')/str(identity['pid'])/'stat'
        try:words=path.read_text().rsplit(')',1)[1].split()
        except FileNotFoundError:return True
        return int(words[19])!=identity['proc_start_ticks'] or words[0] in ('Z','X')
    except (OSError,KeyError,IndexError):raise ValueError('delivery_recovery_process_state_unavailable') from None


def group_finished(start):
    if Path('/proc/sys/kernel/random/boot_id').read_text().strip()!=start['boot_id']:return True
    for path in Path('/proc').iterdir():
        if not path.name.isdigit():continue
        try:words=(path/'stat').read_text().rsplit(')',1)[1].split()
        except (FileNotFoundError,ProcessLookupError):continue
        except OSError:return False
        if words[0] not in ('Z','X') and (int(words[2])==start['pgid'] or int(words[3])==start['sid']):return False
    return True


def fields(path):
    found={}
    for line in plain(path).read_text().splitlines():
        if line.startswith(('Format:','Source:','Version:')):
            key,value=line.split(':',1);need(key not in found,'DSC_duplicate_identity');found[key]=value.strip()
    need(set(found)=={'Format','Source','Version'},'DSC_identity_missing')
    return found


def validate(m,manifest_ref):
    need(os.name=='posix' and sys.platform.startswith('linux') and os.geteuid()==1000,'han_Linux_required')
    need(m.get('schema')==MANIFEST_SCHEMA and m.get('explicit_human_authorization') is True
         and m.get('free_archive_only') is True,'manifest_authorization')
    for key in REFS:checked(m[key])
    g=document(m['group']);cfg=document(m['config']);ex=document(m['original_execution']);prep=document(m['preparation'])
    request=prep['request'];bind={k:m[k] for k in ('case_id','task_id','request_sha256')}
    need(request['case_id']==m['case_id'] and request['task_id']==m['task_id'] and digest(request)==m['request_sha256']
         and request['task_id']==digest({k:v for k,v in request.items() if k!='task_id'})[:32]
         and request['round']==1 and type(request['round']) is int and request['stage']=='agent'
         and request['history']==[] and request['feedback'] is None and request['previous_candidate'] is None
         and request['agent_total_seconds']==1200 and request['original_sha256']==request['input_candidate_sha256'], 'request_identity')
    need(g['config']==m['config'] and g['agent_zip']==m['agent_zip']
         and g['freeze']['sha256']==m['freeze_sha256']==request['freeze_sha256']
         and request['experiment_id']==g['experiment_id']==cfg['experiment_id']
         and document(g['freeze'])['config']==cfg,'group_freeze_identity')
    cases=[r for r in cfg['cases'] if r['case_id']==m['case_id']]
    need(len(cases)==1 and cases[0]['original_sha256']==request['original_sha256']
         and {k:cfg['agent']['zip'][k] for k in ('path','bytes','sha256')}==m['agent_zip'] and m['agent_zip']['sha256']==AGENT_SHA256
         and cfg['agent']['entrypoint']==['python','-m','src.release_061'],'Agent_or_original_identity')
    need(cfg['hosted_rounds']['native_module']==m['native_module'] and m['native_module']['sha256']==NATIVE_SHA256
         and prep['native_module']==m['native_module'] and prep['agent_zip_sha256']==AGENT_SHA256
         and prep['config_sha256']==digest(cfg),'preparation_identity')
    case_dir=plain(prep['case_directory']);workspace=plain(prep['workspace']);target=plain(m['target'])
    need(workspace==case_dir/'workspace' and Path(m['preparation']['path'])==case_dir/'old-route-preparation.json'
         and Path(m['original_execution']['path'])==case_dir/'old-route-execution.json','original_paths_identity')
    need(not target.is_relative_to(case_dir) and not case_dir.is_relative_to(target),'target_overlaps_original')
    old_repo=plain(m['old_export_repo']);need(old_repo==case_dir/'export/source-package/repo','old_export_path_identity')
    need(all(ex.get(k)==v for k,v in bind.items()) and ex.get('status')=='unknown' and ex.get('kind')=='unknown'
         and ex.get('failed_phase')=='archive' and ex.get('actual_Agent_executed') is True
         and ex.get('source') is None and ex.get('gateway_failure') is None
         and ex['group_ref']==m['group'] and ex['claim_ref']==m['claim'] and ex['preparation']==m['preparation']
         and ex['process_exit']==m['process_exit'] and ex['config_sha256']==digest(cfg)
         and ex['freeze_sha256']==m['freeze_sha256'],'original_execution_identity')
    start=document(m['process_start']);exit=document(m['process_exit']);cleanup=document(m['process_cleanup'])
    for key,doc,name in (('process_start',start,'process-start-v2.json'),('process_exit',exit,'process-exit.json'),('process_cleanup',cleanup,'process-cleanup-v1.json')):
        need(Path(m[key]['path'])==workspace/'output'/name and all(doc.get(k)==bind[k] for k in ('task_id','request_sha256')),'process_binding')
    need(exit['exit_code']==0 and type(exit['exit_code']) is int and exit['timed_out'] is False
         and exit['process_start']==m['process_start'] and exit['cleanup']==m['process_cleanup']
         and cleanup['state']=='closed' and isinstance(cleanup['signals'],list)
         and start['group_ref']==m['group'] and start['claim_ref']==m['claim']
         and start['freeze_sha256']==m['freeze_sha256'] and start['agent_zip_sha256']==AGENT_SHA256
         and start['agent_total_seconds']==1200 and start['pgid']==start['pid']==start['sid'],'process_terminal_identity')
    claim=document(m['claim']);snap=document(m['native_snapshot'])
    need(claim['claim_id']==digest({k:v for k,v in claim.items() if k!='claim_id'}) and claim['stage_request']==request
         and claim['group_id']==g['group_id'] and claim['group_sha256']==m['group']['sha256']
         and all(claim.get(k)==v for k,v in bind.items()),'claim_identity')
    reg=snap['old_route_groups'][g['group_id']];entry=reg['claims'][claim['claim_id']]
    need(reg['group_authorization']==m['group'] and entry['claim_ref']==m['claim'] and entry['claim']==claim
         and entry['status']=='closed' and snap['authority_id']==g['authority_id']
         and snap['authorization_sha256']==g['native_authorization_sha256'] and snap['owner']=='runner200'
         and snap['handoff']['successor_authorization_sha256']==g['successor_grant_sha256'],'closed_native_claim_identity')
    rows={k:v for k,v in snap['runner_intents'].items() if v.get('old_route_claim')==m['claim']
          or v.get('intent',{}).get('stage_sha256')==m['request_sha256']}
    need(all(v['status']=='settled' for v in rows.values()),'all_models_must_be_settled')
    need(process_finished(start) and group_finished(start) and process_finished(claim['worker']),'old_process_not_finished')
    agent=document(m['agent_result']);report=document(m['agent_run_report'])
    need(Path(m['agent_result']['path'])==workspace/'output/agent-result.json'
         and Path(m['agent_run_report']['path'])==workspace/'output/runtime-state/run-report.json'
         and agent['status']=='completed' and isinstance(agent['modified_paths'],list) and bool(agent['modified_paths'])
         and report.get('case',{}).get('case_id')==m['case_id']
         and report['termination']['kind']=='model_finished'
         and report['termination']['candidate_has_net_modifications'] is True
         and sorted(report['candidate']['modified_paths'])==sorted(agent['modified_paths']),'completed_Agent_evidence')
    native=load(m['native_module'],'_delivery_recovery_frozen_native')
    sourcepack=load(m['sourcepack_module'],'_delivery_recovery_bound_sourcepack')
    need(sourcepack.SOURCE_NATIVE_SHA256==NATIVE_SHA256 and sourcepack.RULE_VERSION=='buildbench-runner-sourcepack-preserve-metadata-v1','sourcepack_rule_identity')
    need(Path(m['case_metadata']['path'])==workspace/'input/case.json' and Path(m['baseline']['path'])==workspace/'output/native-baseline.json','baseline_paths_identity')
    baseline=document(m['baseline']);case=document(m['case_metadata'])
    need(case['case_id']==m['case_id'] and baseline['preparation']['case_id']==m['case_id']
         and file_ref(workspace/'work/repo/manifest.json')['sha256']==baseline['preparation']['manifest_sha256'],'source_manifest_identity')
    for name,sha in baseline['immutable_inputs'].items():
        path=plain(workspace/name);need(path.is_relative_to(workspace/'input') and file_ref(path)['sha256']==sha,'immutable_input_changed')
    before=native.tree_state(workspace/'work/repo/input');expected=document(m['source_tree'])
    need(before==expected==native.tree_state(old_repo),'source_tree_changed')
    changed=sorted('input/'+p for p in baseline['source'].keys()|before.keys() if baseline['source'].get(p)!=before.get(p))
    need(changed==sorted(agent['modified_paths']),'Agent_paths_tree_mismatch')
    changes=report['candidate']['changes'];need(sorted(r['path'] for r in changes)==changed,'Agent_change_evidence_missing')
    for change in changes:
        relative=change['path'][6:];actual=before.get(relative);after=change.get('after')
        if actual is None:need(after is None,'Agent_deleted_path_evidence')
        elif actual['kind']=='file':need(after and after.get('sha256')==actual['sha256'] and after.get('mode')==actual['mode'],'Agent_bytes_mode_evidence')
        elif actual['kind']=='symlink':need(after and after.get('link')==actual['link'],'Agent_link_evidence')
        else:need(after and after.get('mode')==actual['mode'],'Agent_directory_evidence')
    original_dsc,_=native._dsc(workspace/'input/source',case)
    original_identity=fields(original_dsc)
    need(original_identity['Source']==case['package']['name'] and original_identity['Version']==case['package']['version'],'original_DSC_identity')
    return dict(native=native,sourcepack=sourcepack,workspace=workspace,target=target,case=case,before=before,
                changed=changed,baseline=baseline,original_identity=original_identity,original_dsc=file_ref(original_dsc),rows=rows)


def check_tar(native,path,tree,manifest_sha,root_mode):
    native.inspect_tar(path,allow_identical_duplicates=False)
    with tarfile.open(path) as archive:
        members=archive.getmembers();need({m.name for m in members}=={'manifest.json','input'}|{'input/'+p for p in tree},'archive_members')
        root=archive.getmember('input');need(root.isdir() and root.mode==root_mode,'archive_root_type_or_mode')
        need(hashlib.sha256(archive.extractfile('manifest.json').read()).hexdigest()==manifest_sha,'archive_manifest')
        for name,row in tree.items():
            member=archive.getmember('input/'+name)
            need(member.mode==row['mode'],'archive_mode')
            if row['kind']=='file':need(member.isfile() and hashlib.sha256(archive.extractfile(member).read()).hexdigest()==row['sha256'],'archive_bytes')
            elif row['kind']=='directory':need(member.isdir(),'archive_directory')
            else:need(member.issym() and member.linkname==row['link'],'archive_link')


def product(v,result,archive_path=None):
    n=v['native'];target=v['target'];workspace=v['workspace'];before=v['before']
    need(result['status']=='exported' and result['case_id']==v['case']['case_id'] and result['source_origin']=='candidate'
         and result['target_builds']==0 and result['source_tree_sha256']==n._digest(before)
         and sorted(result['changed_paths'])==v['changed'],'export_result_identity')
    original=plain(result['archive_path']);need(original==target/'candidate.tar' and file_ref(original)['sha256']==result['archive_sha256'],'archive_reference_changed')
    check_tar(n,original,before,v['baseline']['preparation']['manifest_sha256'],stat.S_IMODE((workspace/'work/repo/input').stat().st_mode))
    package=target/'source-package';dsc,parts=n._dsc(package,v['case']);delivery=result['source_package']['delivery']
    need(str(dsc)==delivery['dsc'] and file_ref(dsc)['sha256']==delivery['dsc_sha256']
         and fields(dsc)==v['original_identity'] and delivery['source_origin']=='candidate','derived_DSC_identity')
    canonical=n.tree_state(package/'roundtrip');a=n._content_state(before);b=n._content_state(canonical)
    different=sorted(p for p in a.keys()|b.keys() if a.get(p)!=b.get(p));auto='debian/patches/debian-changes-'+v['case']['package']['version']
    allowed={auto,'debian/patches/series','debian/patches'} if v['original_identity']['Format']=='3.0 (quilt)' else set()
    need(all(p in allowed for p in different) and not any(p[6:] in different for p in v['changed']),'strict_roundtrip_changed')
    if 'debian/patches/series' in different:
        old=workspace/'work/repo/input/debian/patches/series';new=package/'roundtrip/debian/patches/series'
        text=old.read_text() if old.exists() else '';need(new.read_text().startswith(text) and new.read_text()[len(text):].strip()==Path(auto).name,'patch_sequence_changed')
    if archive_path is not None:check_tar(n,archive_path,canonical,v['baseline']['preparation']['manifest_sha256'],stat.S_IMODE((package/'roundtrip').stat().st_mode))
    return canonical,dsc,parts,different


def recover(manifest_ref):
    m=document(manifest_ref);target=plain(m['target']);receipt_path=target/'delivery-recovery-receipt.json'
    if target.exists():need(receipt_path.is_file(),'partial_target_without_receipt')
    v=validate(m,manifest_ref);n=v['native'];before=v['before']
    if receipt_path.exists():
        receipt=document(file_ref(receipt_path))
        need(receipt['schema']==RECEIPT_SCHEMA and receipt['manifest']==manifest_ref
             and receipt['recovery_module']==file_ref(Path(__file__).resolve()),'receipt_identity')
        for reference in receipt['artifacts']:checked(reference)
        result=document(receipt['sourcepack_receipt']);product(v,result,Path(receipt['archive']['path']))
        need(n.tree_state(v['workspace']/'work/repo/input')==before,'tree_changed_after_readback')
        return dict(receipt=file_ref(receipt_path),reused=True)
    result=v['sourcepack'].export_candidate(n,v['workspace'],target,v['case'])
    canonical,dsc,parts,metadata_changes=product(v,result)
    archive=Path(result['archive_path'])
    if n._digest(canonical)!=n._digest(before):
        archive=target/'canonical-candidate.tar'
        with tarfile.open(archive,'x',dereference=False) as bundle:
            bundle.add(v['workspace']/'work/repo/manifest.json',arcname='manifest.json',recursive=False)
            bundle.add(target/'source-package/roundtrip',arcname='input',recursive=False)
            for name in canonical:bundle.add(target/'source-package/roundtrip'/name,arcname='input/'+name,recursive=False)
    check_tar(n,archive,canonical,v['baseline']['preparation']['manifest_sha256'],stat.S_IMODE((target/'source-package/roundtrip').stat().st_mode))
    need(n.tree_state(v['workspace']/'work/repo/input')==before==n.tree_state(plain(m['old_export_repo'])),'tree_changed_during_export')
    for key in REFS:checked(m[key])
    tree_path=target/'verified-canonical-tree.json';tree_path.write_bytes(encoded(canonical))
    paths=[target/'candidate-receipt.json',target/'sourcepack-build-command.json',target/'sourcepack-extract-command.json',
           Path(result['archive_path']),archive,tree_path,dsc,target/'source-package/source-build.log',target/'source-package/roundtrip.log']
    paths.extend(target/'source-package'/p['name'] for p in parts)
    artifacts=[file_ref(p) for p in dict.fromkeys(paths)]
    receipt=dict(schema=RECEIPT_SCHEMA,manifest=deepcopy(manifest_ref),recovery_module=file_ref(Path(__file__).resolve()),
        case_id=m['case_id'],task_id=m['task_id'],request_sha256=m['request_sha256'],original_execution=m['original_execution'],
        sourcepack_module=m['sourcepack_module'],native_module=m['native_module'],sourcepack_receipt=file_ref(target/'candidate-receipt.json'),
        original_DSC=v['original_dsc'],derived_DSC=file_ref(dsc),DSC_identity=v['original_identity'],source_tree_sha256=n._digest(canonical),
        original_Agent_tree_sha256=n._digest(before),canonical_metadata_changes=metadata_changes,
        canonical_tree=file_ref(tree_path),changed_paths=v['changed'],archive=file_ref(archive),artifacts=artifacts,
        original_tree_unchanged=True,original_unknown_preserved=True,models_all_settled=True,Native_intent_ids=sorted(v['rows']),
        delivery_status='candidate_saved',repair_success=None,target_build='not_run',model_calls=0,API_calls=0,Native_leases=0)
    with receipt_path.open('xb') as stream:stream.write(encoded(receipt)+b'\n');stream.flush();os.fsync(stream.fileno())
    receipt_path.chmod(0o600)
    return dict(receipt=file_ref(receipt_path),reused=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--manifest',type=Path,required=True);parser.add_argument('--manifest-sha256',required=True)
    args=parser.parse_args();reference=file_ref(args.manifest);need(reference['sha256']==args.manifest_sha256,'manifest_hash')
    print(json.dumps(recover(reference),ensure_ascii=False))


if __name__=='__main__':main()
