"""Actual architecture-specific synthetic operations through Capture.run_build."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import time
import types
from unittest.mock import patch

from tools.evident_eval.tests.layered_semantic_compare import RULES,SEMANTIC_FIELDS


def driver():
    root=Path('/work');time.sleep(.7)
    phases={}
    commands={
        'compile':['/usr/bin/gcc-13','-O0','-g','-ffile-prefix-map=/input=.','-c','/input/probe.c','-o','/work/probe.o'],
        'link':['/usr/bin/gcc-13','-Wl,--build-id=none','/work/probe.o','-o','/work/probe'],
        'program':['/work/probe'],'crash':['/input/crash'],
        'filesystem':['/input/filesystem']}
    for name,argv in commands.items():
        command=['/usr/sbin/chroot','/fixture',*argv]
        result=subprocess.run(command,capture_output=True)
        (root/(name+'.stdout')).write_bytes(result.stdout);(root/(name+'.stderr')).write_bytes(result.stderr)
        phases[name]=dict(command=command,exit=result.returncode if result.returncode>=0 else None,
                          signal=-result.returncode if result.returncode<0 else None)
        (root/'phases.json').write_text(json.dumps(phases,indent=2))
        expected=-11 if name=='crash' else 7 if name=='program' else 0
        assert result.returncode==expected,(name,result.returncode,result.stderr)
    command=['/usr/bin/tar','--format=ustar','--sort=name','-cf','/work/archive.tar','-C','/work','data']
    result=subprocess.run(command,capture_output=True)
    (root/'tar.stdout').write_bytes(result.stdout);(root/'tar.stderr').write_bytes(result.stderr)
    phases['tar']=dict(command=command,exit=result.returncode if result.returncode>=0 else None,
                       signal=-result.returncode if result.returncode<0 else None)
    (root/'phases.json').write_text(json.dumps(phases,indent=2))
    assert result.returncode==0,result.stderr


def sample(mode,architecture,image):
    sys.path.insert(0,'/code/tools/evident_eval/tests/fixtures/official_runtime')
    from build_case.manifest import BuildSettings
    from build_case.workspace import Workspace
    from tools.evident_eval.layered_official import Capture
    from tools.evident_eval.tests.layered_runtime_measure import counters
    root=Path('/work')
    shared=json.loads((Path(__file__).parent/'fixtures/layered_acceptance/semantic_shared_tools.json').read_bytes())
    assert shared['image']==image
    for name,pin in shared['tools'].items():
        path=Path(name);data=path.read_bytes()
        assert str(path.resolve())==pin['resolved']
        assert hashlib.sha256(data).hexdigest()==pin['sha256']
        assert int.from_bytes(data[18:20],'little')==pin['elf_machine']==183
    (root/'shared-tools.json').write_text(json.dumps(shared,indent=2))
    recipe=root/'x.spec';recipe.write_text('# synthetic semantic fixture\n')
    build=root/'build';build.write_text('#!/bin/sh\ncd /code\nexec /usr/bin/python3 -B -m tools.evident_eval.tests.layered_semantic_runtime --driver\n');build.chmod(0o755)
    identity=dict(build_id='I09-'+architecture+'-'+mode,case_id='synthetic-I09',candidate_hash='pinned-input',
                  environment='fixed593',origin='baseline',trace_mode=mode,image=image,
                  build_entry=dict(path=str(build),sha256=hashlib.sha256(build.read_bytes()).hexdigest()))
    capture=Capture(identity,('/native/loader','--library-path','/native/lib','/native/bin/strace'))
    manifest=types.SimpleNamespace(case_id='synthetic-I09',package_type='rpm',
        build=BuildSettings(recipe,root/'conf',(),architecture,90,1,'chroot'))
    before=counters();started=time.monotonic()
    with patch('tools.evident_eval.layered_diagnostics.LayeredDiagnostics.request',side_effect=AssertionError('no automatic diagnostic')) as diagnostic:
        result=capture.run_build(manifest,root,Workspace(root,root/'fs'),root/'build.log',build)
    elapsed=time.monotonic()-started;after=counters();capture.sender.close()
    audit=dict(mode=mode,capture_policy=capture.capture_policy,diagnostic_requests=diagnostic.call_count,architecture=architecture,outcome=capture.outcome,trace=capture.trace_snapshot,
               cgroup_before=before,cgroup_after=after,wall_seconds=elapsed,models=0,official_cases=0)
    (root/'capture.json').write_text(json.dumps(audit,indent=2))
    assert result.exit_code==0,audit
    diagnostic.assert_not_called()
    phases=json.loads((root/'phases.json').read_bytes())
    files=['probe.o','probe'];artifacts={name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in files}
    elf={}
    for name in files:
        data=(root/name).read_bytes();assert data[:6]==b'\x7fELF\x02\x01'
        elf[name]=dict(machine=int.from_bytes(data[18:20],'little'),type=int.from_bytes(data[16:18],'little'))
        assert elf[name]['machine']==RULES['architectures'][architecture]['elf_machine']
        assert elf[name]['type']==(1 if name=='probe.o' else 3)
    directory=[]
    for path in [root/'data',*sorted((root/'data').rglob('*'))]:
        info=path.lstat()
        directory.append(dict(relative_path=str(path.relative_to(root)),type='symlink' if path.is_symlink() else 'directory' if path.is_dir() else 'file',
                              mode=stat.S_IMODE(info.st_mode),link_target=os.readlink(path) if path.is_symlink() else None))
    assert sorted(item['relative_path'] for item in directory)==sorted(RULES['fixtures']['mkdir-symlink-tar']['expected_paths'])
    assert (root/'data/dir/input').read_bytes()==b'stable-data'
    assert (root/'filesystem.stdout').read_bytes()==b'filesystem-ok:stable-data\n'
    members=[]
    with tarfile.open(root/'archive.tar') as archive:
        for member in archive.getmembers():
            data=archive.extractfile(member).read() if member.isfile() else None
            members.append(dict(name=member.name,type=member.type.decode(),mode=member.mode,uid=member.uid,gid=member.gid,
                uname=member.uname,gname=member.gname,linkname=member.linkname,
                file_payload_sha256=hashlib.sha256(data).hexdigest() if data is not None else None,mtime=member.mtime))
    assert sorted(x['name'].rstrip('/') for x in members)==sorted(RULES['fixtures']['mkdir-symlink-tar']['expected_paths'])
    outputs={name:{stream:(root/(name+'.'+stream)).read_bytes().hex() for stream in ('stdout','stderr')} for name in phases}
    stats=(capture.trace_snapshot or {}).get('capture',{})
    def cpu(value):return int(dict(line.split() for line in value.splitlines())['usage_usec'])
    record=dict(**SEMANTIC_FIELDS,architecture=architecture,artifacts=artifacts,elf=elf,
        phases={key:{field:phases[key][field] for field in ('exit','signal')} for key in ('compile','link','program','crash')},
        functional_output=json.dumps(outputs,sort_keys=True),enosys=stats.get('enosys_calls',[]),unexpected_crashes=[],
        directory=directory,tar=members,resource_report=dict(wall_seconds=elapsed,
            cpu_seconds=(cpu(after['cpu.stat'])-cpu(before['cpu.stat']))/1e6,peak_rss=int(after['memory.peak'])))
    (root/'semantic.json').write_text(json.dumps(record,indent=2))
    from tools.evident_eval.layered_diagnostics import LayeredDiagnostics
    service=LayeredDiagnostics(root/'diagnostic-unavailable','/native','fixed593',capture_policy=capture.capture_policy)
    unsupported=service.request(dict(kind='test_crash',step_id=architecture+'-no-contract',question='declared capability boundary'),900)
    assert unsupported['status']=='unavailable' and unsupported['real_diagnostic_runs']==0
    assert service.state['runs']==0 and not service.contracts
    (root/'architecture-diagnostic-gap.json').write_text(json.dumps(dict(actual_target_architecture=architecture,
        payload_elf_machine=elf['probe']['machine'],result=unsupported,capabilities=service.capabilities()),indent=2))
    raw={p.name:dict(bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in root.iterdir()
         if p.is_file() and p.name!='raw-manifest.json'}
    (root/'raw-manifest.json').write_text(json.dumps(raw,indent=2))
    assert not stats.get('enosys_records',0),audit
    if mode!='off':
        assert capture.outcome['observer']['status']=='attached',audit
        assert stats['input_bytes']>0 and stats['records']>0,audit
        assert stats['parser_status']=='ready',audit
    else:assert capture.outcome['observer']['status']=='observation_disabled',audit


if __name__=='__main__':
    if sys.argv[1]=='--driver':driver()
    else:sample(*sys.argv[1:4])
