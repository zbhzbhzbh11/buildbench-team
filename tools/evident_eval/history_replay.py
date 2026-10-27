"""Read-only historical diagnostics. Reclassification is never a new build/pass."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import tarfile

from . import case_catalog as c,build_diagnosis as d
from .case_batch import ref,once


def pending(reason,evidence=()):
    value=d.diagnose(dict(evidence=list(evidence)))
    value['reasons']=[reason];return dict(old_status=None,diagnosis=value)


def legacy_sample(receipt_path,log_path,*,request_path=None):
    receipt_path=c.plain(receipt_path);raw=c.read(receipt_path);evidence=[ref(receipt_path)]
    log=''
    if log_path is not None:
        log_path=c.plain(log_path);log=log_path.read_text(encoding='utf-8',errors='replace');evidence.append(ref(log_path))
    identity=None
    if request_path is not None:
        from .vm_bridge import verify_receipt
        request_path=c.plain(request_path);request=c.read(request_path)
        verify_receipt(request,raw,receipt_path.parent);evidence.append(ref(request_path));identity=True
    return dict(old_status=raw.get('status'),raw_returncode=raw.get('returncode'),
                diagnosis=d.adapt_legacy(raw,log=log,evidence=evidence,identity_matches=identity))


def official_sample(folder):
    """Known legacy offline export, distinct from a website result."""
    folder=c.plain(folder);out=folder/'validator-output'
    refs=[ref(folder/'receipt.json'),ref(out/'build-result.json'),ref(out/'build-diagnostics.json'),ref(out/'build.log')]
    receipt,result,diagnostics=(c.read(item['path']) for item in refs[:3])
    log=Path(refs[3]['path']).read_text(encoding='utf-8',errors='replace')
    case=receipt.get('case_id');identity=case is not None and case==result.get('case_id')==diagnostics.get('case_id')
    execution=diagnostics.get('execution',{})
    events=[]
    for line in log.splitlines():
        if '[build-case] [event] ' not in line:continue
        try:
            event=json.loads(line.split('[build-case] [event] ',1)[1])
            if event.get('event')=='stage':events.append(event)
        except ValueError:pass
    complete=bool(events) and events[-1].get('stage')==execution.get('stage')
    artifacts_ok=bool(result.get('artifacts'))
    errors=[]
    for item in result.get('artifacts',[]):
        try:
            c.relative(item['path']);path=c.plain(out/item['path'])
            c.need(path.resolve().is_relative_to(out.resolve()) and path.is_file()
                 and path.stat().st_size==item['size_bytes'] and c.sha(path)==item['sha256'],'artifact_identity_mismatch')
            refs.append(ref(path))
        except (ValueError,OSError,KeyError) as error:
            artifacts_ok=False;errors.append(str(error))
    facts=dict(status=result.get('status'),returncode=result.get('build_exit_code'),
        phase=execution.get('stage','unknown'),launched=execution.get('launched'),
        reached_real_build=execution.get('reached_real_build'),
        dependency_preflight_passed=diagnostics.get('dependency_preflight',{}).get('passed'),
        receipt_complete=complete,log_complete=complete,identity_matches=identity,
        artifacts_verified=result.get('artifact_validation_passed') is True and artifacts_ok,
        necessary_checks_passed=(receipt.get('check_exit_code')==0 and receipt.get('build_exit_code')==0
            and result.get('build_exit_code')==0),log=log,evidence=refs)
    if not complete:
        diagnostic=d.diagnose(dict(evidence=refs,status=result.get('status'),phase=execution.get('stage','unknown')))
        diagnostic['uncertainties'].append('No matching final stage event; historical completeness is not proved.')
    else:diagnostic=d.diagnose(facts)
    diagnostic['uncertainties'].extend(errors)
    return dict(old_status=result.get('status'),raw_returncode=result.get('build_exit_code'),
        wrapper_returncode=receipt.get('build_exit_code'),diagnosis=diagnostic,
        scope='saved_local_build_only_not_official_or_new_Agent_success',
        environment=dict(image_id=receipt.get('runtime_id'),path_kind=receipt.get('path_kind'),
            jobs=receipt.get('jobs'),manifest_timeout_seconds=receipt.get('manifest_timeout_seconds')))


def transfer_sample(report_path,request_path):
    from .vm_link import verify_agent_receipt
    from .vm_posix_archive import validate_receipt_archive
    report=c.read(c.plain(report_path));archive=c.plain(report['raw_archive']['path'])
    c.need(c.sha(archive)==report['raw_archive']['sha256'],'transfer_archive_identity_mismatch')
    with tarfile.open(archive,'r:') as source:
        receipt_bytes=source.extractfile('receipt.json').read();raw=json.loads(receipt_bytes)
    request=c.read(c.plain(request_path));verify_agent_receipt(request,raw)
    import hashlib
    validate_receipt_archive(archive,raw,receipt_sha256=hashlib.sha256(receipt_bytes).hexdigest())
    c.need(report.get('status')=='Case_paused_Runner_transport'
         and report.get('reason')=='host_mirror_symlink_creation_not_authorized_by_Windows',
           'unrecognized_transfer_evidence_format')
    result=d.diagnose(dict(status=report['status'],phase='archive_return',failure_code='transfer_failed',
        evidence=[ref(report_path),ref(request_path),ref(archive)]))
    result['uncertainties'].append('This is the preserved historical Windows transfer failure; later POSIX recovery is a separate record.')
    return dict(old_status=report['status'],diagnosis=result,scope='Runner_transfer_not_source_build')


def retained_unit_sample(report_path,folder,unit,version):
    report=c.read(c.plain(report_path));folder=c.plain(folder)
    c.need(report.get('schema')=='buildbench.libunwind-retained-elf-diagnostics.v1','retained_unit_schema_unknown')
    rows=[row for row in report['runs'] if row.get('name')==unit and row.get('version')==version]
    c.need(len(rows)==1,'retained_unit_identity_missing');row=rows[0]
    stderr=folder/(unit+'-'+version+'.stderr.log');stdout=folder/(unit+'-'+version+'.stdout.log')
    c.need(c.sha(stderr)==row['stderr_sha256'] and c.sha(stdout)==row['stdout_sha256'],'retained_unit_log_identity_mismatch')
    diagnostic=d.diagnose(dict(status='timeout' if row.get('timed_out') else 'build_failed',
        returncode=row.get('exit_code'),phase='test',launched=True,reached_real_build=True,
        dependency_preflight_passed=None,identity_matches=True,receipt_complete=True,log_complete=True,
        log=stderr.read_text(encoding='utf-8',errors='replace'),evidence=[ref(report_path),ref(stderr),ref(stdout)]))
    diagnostic['uncertainties'].append('Retained isolated diagnostic unit, not a full Case; do not infer every ordinary recipe failure has this cause.')
    return dict(old_status=report.get('status'),raw_returncode=row.get('exit_code'),diagnosis=diagnostic,scope='isolated_diagnostic_unit_only')


def replay(workspace):
    workspace=c.plain(workspace)
    env=workspace/'environment/official-validator-vm-20261023'
    old=env/'source-build-validation-20261023T153915Z/exports'
    adaptation=env/'environment-adaptation-20261024095201Z'
    pilot=workspace/'测试结果/pilot-live-20261025T073614Z/vm-agent'
    py=pilot/'pybigwig/round-1/download/workspace/independent-final-workspace/output/vm-2012d66bedf34b44b9ce0fc97a1c479a'
    ect=workspace/'测试结果/runner-posix-return-20261025T105148Z/Ectrans-R1-recovered-acceptance/validation/output/vm-094852aac95c4f14ad9da310d76dcade'
    samples=[
        ('Ectrans-historical-symlink-return',lambda:transfer_sample(pilot/'ectrans/round-1/tar-only-reconciliation/reconciliation.json',pilot/'ectrans/round-1/request.json')),
        ('HTML-old-preparation',lambda:official_sample(old/'html-orig')),
        ('HTML-new-route',lambda:official_sample(adaptation/'exports/html-original-qemu11/payload/case')),
        ('Libunwind-old-full-timeout',lambda:official_sample(old/'lib-case')),
        ('Libunwind-recipe-result-with-target-crash',lambda:official_sample(old/'lib-positive-cpu72-b')),
        ('Libunwind-proved-internal-QEMU-unit',lambda:retained_unit_sample(
            adaptation/'receipts/libunwind-retained-elf-diagnostics.json',adaptation/'exports/libunwind-retained-units-v1/payload','Gtest-concurrent','old')),
        ('Pybigwig-non-PIC',lambda:legacy_sample(py/'receipt.json',py/'build.log',request_path=py/'request.json')),
        ('Ectrans-restored-build',lambda:legacy_sample(ect/'receipt.json',ect/'build.log',request_path=ect/'request.json'))]
    result=[]
    for name,reader in samples:
        try:value=reader()
        except (ValueError,OSError,KeyError,TypeError,tarfile.TarError) as error:
            value=pending('historical_evidence_insufficient:'+str(error))
        result.append(dict(sample=name,**value))
    return dict(schema='buildbench-history-reclassification-v1',samples=result,
        original_records_modified=False,new_model_calls=0,new_Agent_runs=0,new_Case_builds=0,
        interpretation='Read-only compatibility diagnostics; no new repair success and no scoring formula.')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--workspace',required=True);parser.add_argument('--out',required=True)
    args=parser.parse_args();value=replay(Path(args.workspace).absolute());once(Path(args.out).absolute(),value)
    print(json.dumps(dict(schema=value['schema'],samples=[dict(sample=row['sample'],old=row['old_status'],
        new=row['diagnosis']['category']) for row in value['samples']]),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
