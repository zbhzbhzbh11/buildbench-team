"""Verified local rootfs materialization, kept distinct from official contracts."""
import copy
import gzip
import hashlib
import json
import os
import pathlib
import re
import struct
import subprocess
import tempfile
from email.parser import Parser

from .delivery import DeliveryBuilder,verify_evidence_files
from .environment_alignment import file_identity,write_once
from .environment_contract import digest
from .source import sha

CD_SIGNER='843938DF228D22F7B3742BC0D94AA3F0EFE21092'


def verify_records(records):
    for record in records:
        path=pathlib.Path(record['path'])
        if path.is_symlink() or not path.is_file() or path.stat().st_size!=record['bytes'] or sha(path)!=record['sha256']:
            raise ValueError('local_material_changed:'+path.name)


def verified_deltas(step,keyring):
    root=pathlib.Path(step['directory']);receipt=json.loads(pathlib.Path(step['receipt_path']).read_text())
    expected={}
    for release in sorted((root/'observed/apt-lists').glob('*InRelease')):
        check=subprocess.run(['gpgv','--keyring',keyring,str(release)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
        if check.returncode:raise ValueError('local_archive_signature_invalid')
        text=release.read_text().split('\n\n',1)[1].split('\n-----BEGIN PGP SIGNATURE-----',1)[0]
        fields=Parser().parsestr(text)
        hashes={line.split()[2]:(line.split()[0],int(line.split()[1])) for line in fields['SHA256'].splitlines() if line.strip()}
        for index in (root/'observed/apt-lists').glob(release.name.replace('InRelease','')+'*Packages*'):
            relative=index.name[len(release.name)-len('InRelease'):].replace('_','/').removesuffix('.lz4')
            raw=subprocess.check_output(['/usr/lib/apt/apt-helper','cat-file',str(index)],timeout=60)
            if hashes.get(relative)!=(hashlib.sha256(raw).hexdigest(),len(raw)):raise ValueError('local_signed_index_mismatch')
            for block in raw.decode().split('\n\n'):
                entry=Parser().parsestr(block)
                if entry.get('Package'):expected.setdefault(tuple(entry.get(k) for k in ['Package','Version','Architecture']),set()).add(entry.get('SHA256'))
    result=[]
    for dep in receipt['debs']:
        path=root/'debs'/dep['filename']
        fields=Parser().parsestr(subprocess.check_output(['dpkg-deb','-f',str(path),'Package','Version','Architecture'],text=True,timeout=30))
        identity=tuple(fields[k] for k in ['Package','Version','Architecture'])
        if sha(path)!=dep['sha256'] or dep['sha256'] not in expected.get(identity,set()):raise ValueError('local_delta_not_in_signed_index')
        result.append({'package':identity[0],'version':identity[1],'arch':identity[2]})
    return result


def failure_matches(text,markers):
    lines=text.splitlines()
    if not markers:return False
    if any(line.lstrip().startswith(('CMake Error at ','CMake Error:')) and
           all(marker in '\n'.join(lines[max(0,index-2):index+3]) for marker in markers)
           for index,line in enumerate(lines)):return True
    return any(all(marker in line for marker in markers) and
                                ('error:' in line or re.search(r'\b(?:strip|objcopy):',line))
                                for line in lines)


def functional_result(code,output,check):
    expected=check.get('expected_exit_code',0)
    if type(expected) is not int or not 0<=expected<=255:raise ValueError('invalid_functional_exit_status')
    return code==expected and bool(check['expected_output']) and check['expected_output'] in output


def validate_functional_check(check):
    relative=pathlib.PurePosixPath(check['executable'])
    if relative.is_absolute() or '..' in relative.parts or not relative.parts:raise ValueError('unsafe_local_functional_path')
    program=check.get('image_program')
    if program and (not pathlib.PurePosixPath(program).is_absolute() or '..' in pathlib.PurePosixPath(program).parts):
        raise ValueError('unsafe_local_image_program')
    if not isinstance(check['arguments'],list) or any(not isinstance(arg,str) for arg in check['arguments']):raise ValueError('invalid_functional_arguments')
    if not isinstance(check['expected_output'],str) or not check['expected_output']:raise ValueError('empty_functional_expectation')
    if type(check['timeout_seconds']) is not int or not 1<=check['timeout_seconds']<=300:raise ValueError('invalid_functional_timeout')
    functional_result(None,'',check)
    environment=check.get('environment',{})
    if not isinstance(environment,dict) or set(environment)-{'LD_LIBRARY_PATH','R_LIBS','R_LIBS_USER'} or any(not isinstance(value,str) for value in environment.values()):
        raise ValueError('invalid_functional_environment')


def functional_argv(check):
    validate_functional_check(check)
    return [check.get('image_program') or '/payload/'+check['executable'],*check['arguments']]


def riscv_elf_abi(header):
    if len(header)<64 or header[:6]!=b'\x7fELF\x02\x01' or struct.unpack_from('<H',header,18)[0]!=243:
        raise ValueError('local_functional_elf_architecture_mismatch')
    flags=struct.unpack_from('<I',header,48)[0]
    if flags&6!=4:raise ValueError('local_functional_elf_abi_mismatch')
    return {'class':'ELF64','endianness':'little','machine':243,'flags':flags,'abi':'lp64d'}


def verify_micro_materials(micro,execution):
    from .locked_builder import verify_dsc,tree_manifest
    dsc=pathlib.Path(micro['source_identity']['dsc']['path']);source=verify_dsc(dsc)
    if source['dsc']['sha256']!=micro['source_identity']['dsc']['sha256']:raise ValueError('local_micro_source_changed')
    roots=[pathlib.Path(arg.removesuffix(':/results')) for arg in micro['command'] if arg.endswith(':/results')]
    if len(roots)!=1:raise ValueError('local_micro_output_binding_missing')
    root=roots[0];tree=tree_manifest(root/'source/tree')
    if tree['sha256']!=micro['source_identity']['tree']['sha256']:raise ValueError('local_micro_tree_changed')
    files=[dsc,*[dsc.parent/item['name'] for item in source['source_files']]]
    files.extend(root/'source/tree'/item['path'] for item in tree['entries'] if item['type']=='file')
    for artifact in micro['artifacts']:
        path=root/artifact['name']
        if path.is_symlink() or not path.is_file() or sha(path)!=artifact['sha256']:raise ValueError('local_micro_artifact_changed')
        files.append(path)
    mounts=[arg.split(',src=',1)[1].split(',dst=/payload',1)[0] for arg in execution['command'] if ',src=' in arg and ',dst=/payload,' in arg]
    programs=[arg.removeprefix('/payload/') for arg in execution['command'] if arg.startswith('/payload/')]
    if len(mounts)!=1 or len(programs)!=1:raise ValueError('local_micro_execution_binding_missing')
    relative=pathlib.PurePosixPath(programs[0])
    if relative.is_absolute() or '..' in relative.parts:raise ValueError('local_micro_execution_path')
    actual=pathlib.Path(mounts[0])/relative
    with tempfile.TemporaryDirectory(prefix='bb-micro-audit-') as directory:
        for artifact in micro['artifacts']:
            subprocess.run(['dpkg-deb','-x',str(root/artifact['name']),directory],check=True,capture_output=True,timeout=60)
        extracted=pathlib.Path(directory)/relative
        if actual.is_symlink() or not actual.is_file() or sha(extracted)!=sha(actual):raise ValueError('local_micro_executed_payload_changed')
        observed=riscv_elf_abi(extracted.read_bytes()[:64])
    files.append(actual)
    return {'observed_elf':observed,'files':[file_identity(path) for path in sorted(set(files))]}


def image_info(image):
    if not re.fullmatch(r'sha256:[a-f0-9]{64}',image):raise ValueError('local_immutable_image_required')
    info=json.loads(subprocess.check_output(['docker','image','inspect',image]))[0]
    if info['Id']!=image or info['Architecture']!='riscv64':raise ValueError('local_image_identity_mismatch')
    return info


def installed_packages(image):
    command=['docker','run','--rm','--platform','linux/riscv64','--network','none','--read-only',
             '--cpus','1','--memory','512m','--pids-limit','128','--cap-drop','ALL',image,
             'dpkg-query','-W','-f=${Package}\t${Version}\t${Architecture}\t${db:Status-Status}\n']
    text=subprocess.check_output(command,text=True,timeout=120)
    result=[]
    for line in text.splitlines():
        package,version,arch,status=line.split('\t')
        if status=='installed':result.append({'package':package,'version':version,'arch':arch})
    return result


def verify_profile(path,expected_sha256,case_id):
    path=pathlib.Path(path)
    if path.is_symlink() or sha(path)!=expected_sha256:raise ValueError('local_profile_sha256_mismatch')
    profile=json.loads(path.read_text())
    if profile.get('schema_version')!='buildbench.local-materialized-profile.v1':raise ValueError('local_profile_schema')
    if profile.get('case',{}).get('case_id')!=case_id:raise ValueError('local_profile_case_mismatch')
    if profile.get('acceptance')!='passed_full_materialization':raise ValueError('local_profile_not_accepted')
    if profile['case']['platform']['target_arch']!='riscv64':raise ValueError('local_profile_architecture')
    if not profile.get('functional_checks'):raise ValueError('local_functional_checks_required')
    for check in profile['functional_checks']:validate_functional_check(check)
    required=[profile[key] for key in ['materialization_review','micro_receipt','micro_execution','original_receipt','original_log','initial_log']]
    required.extend(profile['base'][key] for key in ['archive','keyring','signature','sums'])
    frozen={pathlib.Path(record['path']).resolve() for record in profile['files']}
    if not set(map(lambda p:pathlib.Path(p).resolve(),required))<=frozen:raise ValueError('local_profile_missing_file_binding')
    verify_records(profile['files'])
    review=json.loads(pathlib.Path(profile['materialization_review']).read_text())
    if review.get('status')!='materialization_closure_verified':raise ValueError('local_materialization_not_verified')
    base=profile['base'];info=image_info(base['image_id'])
    signature=subprocess.run(['gpgv','--status-fd','1','--keyring',base['keyring'],base['signature'],base['sums']],text=True,capture_output=True,timeout=30)
    if signature.returncode or '[GNUPG:] VALIDSIG '+CD_SIGNER not in signature.stdout:raise ValueError('local_rootfs_signature_invalid')
    sums={line.split()[1].lstrip('*'):line.split()[0] for line in pathlib.Path(base['sums']).read_text().splitlines() if line.strip()}
    archive=pathlib.Path(base['archive'])
    if sums.get(archive.name)!=sha(archive):raise ValueError('local_rootfs_sha256_mismatch')
    with gzip.open(archive,'rb') as stream:layer='sha256:'+hashlib.file_digest(stream,'sha256').hexdigest()
    if info['RootFS']['Layers']!=[layer]:raise ValueError('local_rootfs_image_payload_mismatch')
    previous=base['image_id'];layers=info['RootFS']['Layers']
    expected={(p['package'],p['arch']):p['version'] for p in installed_packages(previous)}
    if len(profile['image_chain'])!=len(profile['steps']):raise ValueError('local_step_count_mismatch')
    for image,step in zip(profile['image_chain'],profile['steps']):
        child=image_info(image)
        if child.get('Parent')!=previous or child['RootFS']['Layers'][:-1]!=layers:raise ValueError('local_image_chain_mismatch')
        step_root=pathlib.Path(step['directory'])
        needed=[pathlib.Path(step['receipt_path']),step_root/'bootstrap.sh']
        needed.extend(p for p in (step_root/'debs').glob('*.deb'))
        needed.extend(p for p in (step_root/'observed/apt-lists').iterdir() if p.is_file() and ('Packages' in p.name or p.name.endswith('InRelease')))
        if not {p.resolve() for p in needed}<=frozen:raise ValueError('local_step_missing_file_binding')
        receipt=json.loads(pathlib.Path(step['receipt_path']).read_text())
        if receipt['commit']['output'].strip()!=image:raise ValueError('local_step_receipt_image_mismatch')
        for dep in verified_deltas(step,base['keyring']):expected[(dep['package'],dep['arch'])]=dep['version']
        previous=image;layers=child['RootFS']['Layers']
    if previous!=profile['image_id']:raise ValueError('local_final_image_mismatch')
    installed=installed_packages(previous)
    if digest(installed)!=profile['installed_sha256']:raise ValueError('local_installed_packages_changed')
    if {(p['package'],p['arch']):p['version'] for p in installed}!=expected:raise ValueError('local_installed_closure_mismatch')
    micro=json.loads(pathlib.Path(profile['micro_receipt']).read_text())
    execution=json.loads(pathlib.Path(profile['micro_execution']).read_text())
    original=json.loads(pathlib.Path(profile['original_receipt']).read_text())
    if (micro.get('build_status')!='succeeded' or micro.get('source_verification')!='verified' or
        micro['observed']['image']['Id']!=previous or not micro.get('artifacts') or execution.get('passed') is not True or
        previous not in execution['command']):raise ValueError('local_micro_not_verified')
    if original.get('build_status')!='build_failed' or original['observed']['image']['Id']!=previous:
        raise ValueError('local_original_not_reproduced')
    original_log=pathlib.Path(profile['original_log']).read_text(errors='replace')
    initial_log=pathlib.Path(profile['initial_log']).read_text(errors='replace')
    if not failure_matches(original_log,profile['failure_markers']) or not failure_matches(initial_log,profile['failure_markers']):
        raise ValueError('local_original_failure_mismatch')
    micro_materials=verify_micro_materials(micro,execution)
    return profile,{'scope':'verified local materialization, no official coverage','profile_sha256':expected_sha256,
                    'image_id':previous,'installed_sha256':digest(installed),'installed':installed,
                    'review_sha256':sha(profile['materialization_review']),'base_layer':layer,
                    'source_baseline_sha256':sha(profile['original_receipt']),'micro_materials':micro_materials}


class LocalDeliveryBuilder(DeliveryBuilder):
    def __init__(self,workspace,case,run,*,profile_path,profile_sha256,allowed_case_ids):
        if case['case_id'] not in allowed_case_ids:raise ValueError('environment_not_released:'+case['case_id'])
        profile,verification=verify_profile(profile_path,profile_sha256,case['case_id'])
        if profile['case']!=case:raise ValueError('local_profile_input_mismatch')
        self.profile=profile;self.profile_path=pathlib.Path(profile_path);self.profile_sha256=profile_sha256
        self.verification=verification;self.verifier_identity=file_identity(pathlib.Path(__file__));self.local_results={}
        contract={'case_id':case['case_id'],'package':case['package'],'target_arch':'riscv64','coverage':'not_in_official_catalog',
                  'dependencies':[],'dependency_model':'signed immutable rootfs plus reviewed frozen DEB deltas',
                  'materialized_dependencies':verification['installed'],'local_materialization':verification,
                  'build':{'effective_timeout_seconds':profile['timeout_seconds']}}
        contract['contract_sha256']=digest(contract)
        execution={'image_id':profile['image_id'],'installed_sha256':profile['installed_sha256'],**profile['resources']}
        super().__init__(workspace,contract,run,execution_template=execution,allowed_case_ids=allowed_case_ids)

    def initial_feedback(self,candidate):
        from .locked_builder import verify_dsc,tree_manifest
        original=json.loads(pathlib.Path(self.profile['original_receipt']).read_text())
        dscs=list((self.workspace/'input/source').glob('*.dsc'))
        if len(dscs)!=1 or verify_dsc(dscs[0])['dsc']['sha256']!=original['source_identity']['dsc']['sha256']:
            raise ValueError('local_original_input_dsc_mismatch')
        if tree_manifest(self.workspace/'work/repo')['sha256']!=original['source_identity']['tree']['sha256']:
            raise ValueError('local_original_input_tree_mismatch')
        return {'candidate_hash':candidate,'environment_hash':self.contract['contract_sha256'],'status':'build_failed',
                'validator':'same_source_verified_local_original_control','log_path':self.profile['original_log'],
                'validation_level':'verified-local-materialization','observed_environment':self.verification,
                'environment_differences':self.profile['limits'],'original_control_receipt':self.profile['original_receipt'],
                'original_control_receipt_sha256':sha(self.profile['original_receipt'])}

    def check_profile_files(self):
        if sha(self.profile_path)!=self.profile_sha256 or file_identity(pathlib.Path(__file__))!=self.verifier_identity:
            raise ValueError('local_profile_runtime_changed')
        verify_records(self.profile['files'])
        verify_records(self.verification.get('micro_materials',{}).get('files',[]))

    def __call__(self,candidate):
        self.check_profile_files()
        feedback=super().__call__(candidate)
        if feedback.get('duplicate_validation') and candidate in self.local_results:
            cached=copy.deepcopy(self.local_results[candidate]);verify_evidence_files(cached['verified_evidence_files'])
            cached.update(duplicate_validation=True,reuse_reason=feedback['reuse_reason']);return cached
        if feedback.get('status') not in ('success','review_required'):
            if feedback.get('build_receipt'):
                self.check_profile_files()
                return self.record_verified_feedback(candidate,feedback,self.workspace/'output'/('delivery-%03d'%self.attempt),[])
            return feedback
        out=self.workspace/'output'/('delivery-%03d'%self.attempt);payload=out/'local-functional-payload';payload.mkdir()
        build=out/'build'
        for artifact in feedback['artifacts']:
            subprocess.run(['dpkg-deb','-x',str(build/artifact['name']),str(payload)],check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60)
        checks=[]
        for number,check in enumerate(self.profile['functional_checks']):
            relative=pathlib.PurePosixPath(check['executable'])
            if relative.is_absolute() or '..' in relative.parts:raise ValueError('unsafe_local_functional_path')
            executable=payload/relative
            if executable.is_symlink() or not executable.is_file():raise ValueError('local_functional_executable_missing')
            observed_elf=riscv_elf_abi(executable.read_bytes()[:64])
            container='bb-riscv-functional-'+os.urandom(8).hex()
            environment=[part for name,value in check.get('environment',{}).items() for part in ['-e',name+'='+value]]
            command=['docker','run','--rm','--name',container,'--platform','linux/riscv64','--network','none','--read-only','--cpus','1','--memory','512m','--pids-limit','128',
                     '--cap-drop','ALL','--security-opt','no-new-privileges','--tmpfs','/tmp:rw,nosuid,nodev,size=64m,mode=1777','--mount',f'type=bind,src={payload.resolve()},dst=/payload,readonly',
                     *environment,self.profile['image_id'],*functional_argv(check)]
            log=out/('functional-%02d.log'%number)
            try:
                with log.open('wb') as stream:process=subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,timeout=check['timeout_seconds'])
                passed=functional_result(process.returncode,log.read_text(errors='replace'),check)
                code=process.returncode
            except subprocess.TimeoutExpired:
                subprocess.run(['docker','kill',container],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=30)
                passed=False;code=None
            checks.append({'command':command,'elf64_riscv_verified':True,'observed_elf':observed_elf,'exit_code':code,'expected_exit_code':check.get('expected_exit_code',0),'passed':passed,'log':str(log),'log_sha256':sha(log)})
        self.check_profile_files()
        return self.record_verified_feedback(candidate,feedback,out,checks)

    def record_verified_feedback(self,candidate,feedback,out,checks):
        passed=bool(checks) and all(check['passed'] for check in checks)
        audit={'candidate_hash':candidate,'submitted_dsc_sha256':feedback['submitted_dsc_sha256'],'verification':self.verification,
               'raw_build_receipt':feedback['build_receipt'],'raw_build_receipt_sha256':sha(feedback['build_receipt']),
               'checks':checks,'passed':passed,'limits':self.profile['limits'],'verifier_identity':self.verifier_identity}
        write_once(out/'local-profile-verification.json',audit)
        feedback.update(local_profile_verification=str(out/'local-profile-verification.json'),
                        validation_level='verified-local-materialization',dependency_status='verified-local-rootfs-and-deltas',
                        local_functional_checks=checks,official_environment=False)
        feedback['verified_evidence_files'].extend([file_identity(out/'local-profile-verification.json'),*[file_identity(pathlib.Path(c['log'])) for c in checks]])
        if checks and not passed:feedback.update(status='functional_check_failed',valid_repair=False,failure_stage='target_execution',log_path=checks[-1]['log'])
        write_once(out/'verified-local-feedback.json',feedback)
        self.local_results[candidate]=copy.deepcopy(feedback)
        return feedback
