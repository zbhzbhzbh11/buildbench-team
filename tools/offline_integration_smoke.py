"""Linux native synthetic integration smoke. Zero external model/API calls.

The scripted provider only repairs this generated fixture. It is not imported
by the Agent, a repair template, a cross-architecture score or a real Case test.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agent'))
from src.budget import Ledger,CaseBudget
from src.case_loader import Workspace
from src.common import digest,json_bytes,write_json
from src.direct_controller import specs
from src.providers import Provider
from .development_runner import DevelopmentRunner,FullBuildBackend
from . import formal_case_validation as host


class FixtureProvider(Provider):
    def __init__(self):
        super().__init__('https://api.deepseek.com','synthetic-key','scripted-fixture',provider_id='deepseek',
            protocol='responses',mode='native',parameters={},tool_specs=specs())
        self.calls=0

    def complete_prepared(self,body):
        self.calls+=1;phase=(self.calls-1)%3;attempt=(self.calls-1)//3
        if phase==0:name,args='read_file',{'path':'input/value.c'}
        elif phase==1:
            name,args='apply_edits',{'edits':[{'kind':'edit','path':'input/value.c',
                'old_text':'first_value' if attempt==0 else 'second_value','new_text':'0',
                'reason':'Resolve the observed undefined identifier while preserving the generated fixture behavior.'}]}
        else:name,args='finish',{}
        return self.parse({'status':'completed','usage':{'input_tokens':100,'output_tokens':20},
            'output':[{'type':'function_call','call_id':'synthetic-'+str(self.calls),'name':name,'arguments':json.dumps(args)}]})


def run(output,docker_profile=None):
    output=Path(output).resolve()
    if output.exists():raise ValueError('preserve_previous_smoke_output')
    for tool in ('gcc','dpkg-deb','dpkg-architecture'):
        if not shutil.which(tool):raise ValueError('native_smoke_requires_'+tool)
    arch=subprocess.check_output(['dpkg-architecture','-qDEB_HOST_ARCH'],text=True).strip()
    target={'amd64':'x86_64','arm64':'aarch64','riscv64':'riscv64'}.get(arch)
    if target is None:raise ValueError('unsupported_native_smoke_arch')
    native_arch=target
    profile=json.loads(Path(docker_profile).read_text()) if docker_profile else None
    if profile:target=host._host_module('build_environment').architecture_profile(profile['architecture'])['name']
    for name in ('input','work/repo/input/debian','output'):(output/name).mkdir(parents=True)
    source=output/'work/repo/input/value.c'
    source.write_bytes(b'#include <stdio.h>\nint main(void) { puts("synthetic_fixture_ok"); return first_value + second_value; }\n')
    control='Source: synthetic-058\nSection: misc\nPriority: optional\nMaintainer: Fixture <fixture@example.invalid>\nBuild-Depends: build-essential, dpkg-dev\nRules-Requires-Root: no\nStandards-Version: 4.6.2\n\nPackage: synthetic-058\nArchitecture: any\nDescription: Offline integration fixture\n'
    (source.parent/'debian/control').write_text(control)
    (source.parent/'Makefile').write_text('all: program\nprogram: value.c\n\t$(CC) -Wall -Werror value.c -o program\ncheck: program\n\t./program > outcome.txt\n\tgrep -qx synthetic_fixture_ok outcome.txt\nclean:\n\trm -f program outcome.txt\n')
    (source.parent/'debian/source').mkdir()
    (source.parent/'debian/source/format').write_text('3.0 (native)\n')
    (source.parent/'debian/changelog').write_text('synthetic-058 (1.0) unstable; urgency=low\n\n  * Offline fixture.\n\n -- Fixture <fixture@example.invalid>  Tue, 20 Oct 2026 00:00:00 +0000\n')
    rules=source.parent/'debian/rules'
    rules.write_text('#!/usr/bin/make -f\n.PHONY: clean build build-arch build-indep binary binary-arch binary-indep\n'
        'clean:\n\t$(MAKE) clean\n\trm -rf debian/synthetic-058 debian/files\n'
        'build build-arch:\n\t$(MAKE) check\nbuild-indep binary-indep:\n\t:\n'
        'binary: binary-arch\nbinary-arch: build\n'
        '\tmkdir -p debian/synthetic-058/DEBIAN debian/synthetic-058/usr/bin\n'
        '\tcp program debian/synthetic-058/usr/bin/\n'
        '\tdpkg-gencontrol -Pdebian/synthetic-058\n'
        '\tdpkg-deb --build --root-owner-group debian/synthetic-058 ../synthetic-058_1.0_$(shell dpkg --print-architecture).deb\n'
        '\tdpkg-distaddfile synthetic-058_1.0_$(shell dpkg --print-architecture).deb misc optional\n')
    rules.chmod(0o755)
    case={'case_id':'synthetic-offline-058','package':{'name':'synthetic-058','version':'1.0'},
          'platform':{'distribution':'ubuntu','series':profile['series'] if profile else 'noble','source_arch':native_arch,'target_arch':target}}
    write_json(output/'input/case.json',case)
    original=subprocess.run(['gcc','-Wall','-Werror',str(source),'-o',str(output/'original-binary')],capture_output=True)
    if original.returncode==0:raise ValueError('expected_original_failure')
    (output/'input/initial-build.log').write_bytes(original.stdout+original.stderr)
    environment={'target_arch':target,'kind':'native_synthetic_smoke','compiler':subprocess.check_output(['gcc','--version'],text=True).splitlines()[0]}
    if profile:environment.update(kind='pinned_docker_synthetic_smoke',build_profile=profile)
    builds=[]
    def build(candidate):
        directory=Path(candidate['attempt_output'])/'native-build';directory.mkdir()
        current=Path(candidate['replay'])/'input';binary=directory/'synthetic-058';log=directory/'build.log'
        proc=subprocess.run(['gcc','-Wall','-Werror',str(current/'value.c'),'-o',str(binary)],capture_output=True)
        log.write_bytes(proc.stdout+proc.stderr);status='failed';artifacts=[]
        if proc.returncode==0:
            executed=subprocess.run([str(binary)],capture_output=True)
            with log.open('ab') as stream:stream.write(executed.stdout+executed.stderr)
            if executed.returncode or executed.stdout!=b'synthetic_fixture_ok\n':raise ValueError('synthetic_runtime_check_failed')
            package_root=directory/'payload';(package_root/'DEBIAN').mkdir(parents=True);(package_root/'usr/bin').mkdir(parents=True)
            shutil.copy2(binary,package_root/'usr/bin/synthetic-058')
            (package_root/'DEBIAN/control').write_text('Package: synthetic-058\nVersion: 1.0\nArchitecture: '+arch+'\nMaintainer: Fixture <fixture@example.invalid>\nDescription: Offline integration fixture\n')
            package=directory/('synthetic-058_1.0_'+arch+'.deb')
            subprocess.run(['dpkg-deb','--build','--root-owner-group',str(package_root),str(package)],capture_output=True,check=True)
            raw=package.read_bytes();sha=digest(raw);md5=hashlib.md5(raw).hexdigest()
            (directory/'synthetic.changes').write_text('Source: synthetic-058\nVersion: 1.0\nArchitecture: '+arch+'\nBinary: synthetic-058\nChecksums-Sha256:\n '+sha+' '+str(len(raw))+' '+package.name+'\nFiles:\n '+md5+' '+str(len(raw))+' misc optional '+package.name+'\n')
            audit=host.audit_artifacts(directory,case,current,exit_code=0)
            if not any(row.get('elf_payload') for row in audit['artifacts']):raise ValueError('expected_verified_elf')
            artifacts=[{'kind':'deb','path':str(package),'size':len(raw),'sha256':sha,'target_arch':target}];status='succeeded'
        builds.append(status)
        return {'candidate_sha256':candidate['candidate_sha256'],'environment_sha256':digest(json_bytes(environment)),
            'target_arch':target,'status':status,'exit_code':0 if status=='succeeded' else proc.returncode,
            'exit_reason':status,'log_summary':log.read_text(errors='replace')[-4000:] or status,
            'log_path':str(log),'log_sha256':digest(log.read_bytes()),'artifacts':artifacts}
    provider=FixtureProvider()
    if profile:
        backend=FullBuildBackend(Workspace.load(output,development=False),case,output/'output/session',environment,
                                 timeout=180,preparation_timeout=120,build_environment=profile)
        def build(candidate):
            feedback=backend(candidate);builds.append(feedback['status']);return feedback
    result=DevelopmentRunner(Workspace.load(output,development=False),provider,
        Ledger(output/'output/synthetic-accounting.json',max_cny=8),
        CaseBudget(seconds=600 if profile else 120,token_limit=2000000,max_calls=20,state_path=output/'output/capacity.json'),
        output/'output/session',environment,build,max_iterations=4,
        run_options={'rag_enabled':False,'candidate_review_enabled':False}).run()
    summary={'status':result['status'],'model_api_calls':0,'model':'deterministic_fixture_only',
             'original_compiler_exit':original.returncode,'candidate_builds':builds,'native_arch':native_arch,'target_arch':target,
             'fixture_executed':result['status']=='verified_success','real_case_repair_rate':None}
    summary['build_backend']='production_pinned_docker' if profile else 'native_synthetic_callback'
    write_json(output/'smoke-result.json',summary)
    if result['status']!='verified_success' or builds!=['failed','succeeded']:raise ValueError('synthetic_integration_failed')
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path);p.add_argument('--docker-profile',type=Path)
    args=p.parse_args();print(json.dumps(run(args.output,args.docker_profile)))
