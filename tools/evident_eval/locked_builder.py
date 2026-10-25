"""Fail-closed source-package entrypoint. No APT resolution and no automatic fallback."""
import copy
import json
import os
import pathlib
import posixpath
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from email.parser import Parser

from .environment_contract import architecture, digest
from .environment_alignment import write_once, file_identity
from .source import sha
from .validator import verify_artifacts

TREE_ALGORITHM = 'all-paths-type-sha256-executable-link-v1'


def timeout_scope(backend):
    """Published policy is known; the local timer is a narrower measured scope."""
    return {'official_policy_source':'https://matrix.cstcloud.cn/build-bench/releases/build-environment/v1/environment.html',
            'official_new_task_seconds':14400,'official_includes_environment_preparation':True,
            'old_task_policy':'saved task budget retained','local_matches_official_scope':False,
            'local_timer_start':('OBS child process started; includes chroot/bootstrap/package build' if backend=='deb-obs-build'
                                 else 'container timeout process started; includes scratch copy and dpkg-buildpackage'),
            'local_timer_end':'child process exit or deadline; artifact inspection and host final checks follow',
            'local_excluded_stages':['one-time image/dependency acquisition','host source attestation and material copy',
                                     'runtime and dependency preflight before child process','artifact identity and final source verification'],
            'outer_guard':'child budget plus120s from docker launch; not an official whole-task budget',
            'remaining_unknown':'production orchestration exact timer boundaries unavailable locally'}


def tree_manifest(root):
    root = pathlib.Path(root); entries = []
    for path in sorted(root.rglob('*')):
        item = {'path': path.relative_to(root).as_posix()}
        if path.is_symlink():
            if not path.resolve().is_relative_to(root.resolve()):raise ValueError('external_source_link')
            item.update(type='symlink', target=os.readlink(path))
        elif path.is_dir(): item.update(type='directory', executable=bool(path.stat().st_mode & 0o111))
        elif path.is_file(): item.update(type='file', sha256=sha(path), executable=bool(path.stat().st_mode & 0o111))
        else: raise ValueError('unsupported_source_file_type')
        entries.append(item)
    return {'algorithm': TREE_ALGORITHM, 'entries': entries, 'sha256': digest(entries), 'ignored': []}


def verify_dsc(source_dsc):
    dsc = pathlib.Path(source_dsc)
    if dsc.is_symlink() or not dsc.is_file(): raise ValueError('invalid_dsc_path')
    text = dsc.read_text()
    if text.startswith('-----BEGIN PGP SIGNED MESSAGE-----'):
        text = text.split('\n\n', 1)[1].split('\n-----BEGIN PGP SIGNATURE-----', 1)[0]
        text = '\n'.join(line[2:] if line.startswith('- ') else line for line in text.splitlines())
    fields = Parser().parsestr(text)
    refs = []; names = set()
    for line in fields.get('Checksums-Sha256', '').splitlines():
        if not line.strip(): continue
        parts = line.split()
        if len(parts) != 3: raise ValueError('invalid_dsc_reference')
        checksum, size, name = parts
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*', name) or name in names: raise ValueError('unsafe_dsc_reference')
        if not re.fullmatch(r'[a-f0-9]{64}', checksum) or not size.isdigit(): raise ValueError('invalid_dsc_checksum')
        names.add(name); path = dsc.parent/name
        if path.is_symlink() or not path.is_file() or path.stat().st_size != int(size) or sha(path) != checksum:
            raise ValueError('source_checksum_mismatch:'+name)
        refs.append({'name': name, 'sha256': checksum, 'bytes': int(size)})
    if not refs: raise ValueError('missing_dsc_attachments')
    identity = {k: fields.get(k) for k in ('Source', 'Version')}
    if not all(identity.values()): raise ValueError('missing_source_identity')
    return {'dsc': file_identity(dsc), 'identity': identity, 'source_files': refs}


def check_archives(dsc):
    for ref in verify_dsc(dsc)['source_files']:
        path = pathlib.Path(dsc).parent/ref['name']
        if not re.search(r'\.tar(?:\.(?:gz|bz2|xz|lzma|zst))?$', path.name): continue
        with tarfile.open(path) as archive:
            links = []
            for member in archive.getmembers():
                normalized = posixpath.normpath(member.name)
                if member.name.startswith('/') or normalized == '..' or normalized.startswith('../'):
                    raise ValueError('unsafe_archive_path')
                if not (member.isfile() or member.isdir() or member.issym() or member.islnk()): raise ValueError('unsafe_archive_type')
                if member.issym() or member.islnk():
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(normalized) if member.issym() else '', member.linkname))
                    if member.linkname.startswith('/') or target == '..' or target.startswith('../'): raise ValueError('unsafe_archive_link')
                    links.append(normalized)
            for member in archive.getmembers():
                normalized = posixpath.normpath(member.name)
                if any(normalized.startswith(link+'/') for link in links): raise ValueError('archive_write_through_link')


def attest_source(source_dsc, output):
    """Copy verified final bytes, validate tar paths, unpack and record EVERY entry."""
    dsc = pathlib.Path(source_dsc)
    if dsc.is_symlink():raise ValueError('invalid_dsc_path')
    dsc = dsc.resolve(); output = pathlib.Path(output)
    output.mkdir(parents=True, exist_ok=False)
    evidence = verify_dsc(dsc); check_archives(dsc)
    inputs = output/'input'; inputs.mkdir()
    for name in [dsc.name]+[r['name'] for r in evidence['source_files']]: shutil.copy2(dsc.parent/name, inputs/name)
    if verify_dsc(inputs/dsc.name)['source_files'] != evidence['source_files'] or sha(inputs/dsc.name) != evidence['dsc']['sha256']:
        raise ValueError('source_changed_during_snapshot')
    start = time.monotonic()
    with (output/'unpack.log').open('wb') as log:
        process = subprocess.run(['dpkg-source','--no-check','-x',str(inputs/dsc.name),str(output/'tree')], stdout=log, stderr=subprocess.STDOUT, timeout=300)
    if process.returncode: raise ValueError('source_unpack_failed')
    evidence.update(tree=tree_manifest(output/'tree'), unpack_seconds=time.monotonic()-start)
    write_once(output/'source-identity.json', evidence)
    return evidence


def verify_materials(contract, materials):
    verified = []
    for dep in contract['dependencies']:
        path = pathlib.Path(materials.get(dep['sha256'], '/nonexistent'))
        if not path.is_file() or path.is_symlink(): raise ValueError('dependency_unavailable:'+dep['filename'] if 'filename' in dep else 'dependency_unavailable:'+dep['package'])
        if sha(path) != dep['sha256']: raise ValueError('dependency_checksum_mismatch:'+dep['package'])
        meta = subprocess.check_output(['dpkg-deb','-f',str(path),'Package','Version','Architecture'], text=True).splitlines()
        parsed = dict(line.split(': ',1) for line in meta)
        if any(parsed.get(k) != dep[v] for k,v in [('Package','package'),('Version','version'),('Architecture','arch')]):
            raise ValueError('dependency_metadata_mismatch:'+dep['package'])
        verified.append({**dep, 'path': str(path)})
    return verified


def cache_key(**components):
    return digest(components)


def runtime_code_identity():
    root = pathlib.Path(__file__).resolve().parent
    return [file_identity(root/name) for name in ('locked_builder.py','source.py','validator.py','environment_contract.py','environment_alignment.py')]


def verify_runtime_code(expected):
    actual = runtime_code_identity()
    if actual != expected: raise ValueError('runtime_code_changed')
    return actual


def dependency_directory(contract, arch):
    directories = [pathlib.PurePosixPath(p) for p in contract['build']['dependency_dirs'] if p.endswith('-'+arch)]
    if len(directories) != 1: raise ValueError('ambiguous_dependency_layout:'+arch)
    directory = directories[0]
    if directory.is_absolute() or '..' in directory.parts: raise ValueError('unsafe_dependency_directory')
    return directory


def execution_manifest(manifest, contract):
    derived = copy.deepcopy(manifest)
    derived['build']['timeout_seconds'] = contract['build']['effective_timeout_seconds']
    derived['build']['jobs'] = contract['build']['jobs']
    return derived


def backend_status(observed, diagnostics):
    """The published backend uses 'failed' for both setup and package failures."""
    if observed.get('timed_out') is True: return 'timeout'
    status_map = {'succeeded':'succeeded','build_failed':'build_failed','timed_out':'timeout','timeout':'timeout',
                  'artifact_invalid':'invalid_artifacts','artifact_validation_failed':'invalid_artifacts'}
    status = observed.get('status')
    if status != 'failed': return status_map.get(status,'environment_error')
    execution = diagnostics.get('execution',{})
    reached = (diagnostics.get('dependency_preflight',{}).get('passed') is True and
               execution.get('launched') is True and execution.get('reached_real_build') is True and
               execution.get('stage') == 'package_build' and execution.get('resolver_unresolved_count') == 0)
    code = observed.get('build_exit_code')
    if reached and type(code) is int:
        if code != 0: return 'build_failed'
        if observed.get('artifact_validation_passed') is False: return 'invalid_artifacts'
    return 'environment_error'


def run_obs_backend(contract, execution, output, source, dependencies, receipt):
    """Run the acquired OBS backend. The launcher is local and explicitly different.

    No host Provider, agent ZIP, rolling repositories or Docker socket is mounted.
    The official backend owns clean rootfs preparation from verified DEBs.
    """
    verify_runtime_code(execution.get('runtime_code', []))
    image = execution['image_id']
    if image != contract['runtime']['effective_image']: raise ValueError('runtime_image_mismatch')
    image_info = json.loads(subprocess.check_output(['docker','image','inspect',image]))[0]
    if image_info['Id'] != image or image_info['Architecture'] != 'arm64': raise ValueError('runtime_image_identity_mismatch')
    wrapper = pathlib.Path(execution['wrapper'])
    if sha(wrapper) != contract['verification']['wrapper_sha256']: raise ValueError('wrapper_checksum_mismatch')
    template = pathlib.Path(execution['case_template']).resolve()
    manifest = json.loads((template/'manifest.json').read_text())
    if sha(template/'manifest.json') != contract['checksums']['manifest']: raise ValueError('manifest_checksum_mismatch')
    if manifest['case_id'] != contract['case_id'] or architecture(manifest['build']['architecture']) != contract['target_arch']:
        raise ValueError('case_template_identity_mismatch')
    case = output/'case'; case.mkdir()
    original_manifest_identity = file_identity(template/'manifest.json')
    manifest = execution_manifest(manifest,contract)
    write_once(case/'manifest.json',manifest)
    for kind in ('buildconfig','dependency_lock'):
        name = pathlib.PurePosixPath(contract['build'][kind])
        if name.is_absolute() or '..' in name.parts: raise ValueError('unsafe_config_path')
        path = template/name
        if path.is_symlink() or sha(path) != contract['checksums'][kind]: raise ValueError('config_checksum_mismatch:'+kind)
        dest = case/name; dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(path,dest)
    for dep in dependencies:
        target = case/dependency_directory(contract,dep['arch'])/dep['filename']; target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(dep['path'],target)
        if sha(target) != dep['sha256']: raise ValueError('dependency_changed_during_copy')
    shutil.copytree(output/'source/input',case/'input')
    recipe = pathlib.PurePosixPath(contract['build']['recipe']).name
    if not (case/'input'/recipe).exists(): raise ValueError('official_recipe_filename_mismatch')
    prepared_identity = tree_manifest(case)
    result = output/'obs-results'; container = 'bb-align-obs-'+os.urandom(8).hex()
    resources = {'cpus': execution.get('cpus',2),'memory':execution.get('memory','8g'),'pids':execution.get('pids',2048),'network':'none'}
    command = ['docker','run','--rm','--name',container,'--privileged','--platform','linux/arm64',
               '--network','none','--cpus',str(resources['cpus']),'--memory',resources['memory'],'--pids-limit',str(resources['pids']),
               '-e','HOME=/tmp','-e','TMPDIR=/tmp','-e','BUILD_CASE_ISOLATED_WORKER=1','-e','BUILD_CASE_VM_TYPE=chroot',
               '-v',str(case.resolve())+':'+str(case.resolve())+':ro','-v',str(output.resolve())+':'+str(output.resolve()),
               image,'--input',str(case.resolve()),'--output',str(result.resolve())]
    receipt.update(backend='acquired-deb-obs-build-local-launcher-v1',validation_level='locked-local',dependency_status='verified',
                   command=command,wrapper_reference=file_identity(wrapper),runtime_code=runtime_code_identity(),
                   observed={'image':{k:image_info.get(k) for k in ('Id','RepoDigests','Architecture','RootFS')},'resources':resources},
                   differences=['local Docker Desktop/WSL x86_64 host and emulated ARM64 runtime',
                                'local direct launcher derived from verified wrapper; network disabled; explicit local quotas'],
                   cache_key=cache_key(source=source['tree']['sha256'],contract=contract['contract_sha256'],dependencies=dependencies,
                                       backend=image,architecture=contract['target_arch'],options=manifest['build'],execution=command,resources=resources))
    receipt['execution_manifest'] = {'origin':'derived timeout/jobs override after verifying original raw manifest',
                                     'original':original_manifest_identity,'derived':file_identity(case/'manifest.json'),
                                     'timeout_configured':contract['build']['timeout_seconds'],
                                     'timeout_effective':contract['build']['effective_timeout_seconds']}
    receipt['expected_timeout_scope'] = 'current matrix environment page: four hours includes environment preparation'
    receipt['timeout_scope'] = timeout_scope('deb-obs-build')
    receipt['differences'].append('host source verification/copy precedes backend timer; outer guard is backend limit +120s')
    write_once(output/'launch.json',receipt)
    start = time.monotonic()
    guard=execution.get('practical_wall_guard_seconds')
    if guard is not None and (not contract.get('practical_overlay') or guard!=3600):
        raise ValueError('practical_guard_requires_explicit_overlay')
    try:
        with (output/'build.log').open('wb') as log:
            process = subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=guard or contract['build']['effective_timeout_seconds']+120)
        receipt['exit_code'] = process.returncode
    except subprocess.TimeoutExpired:
        subprocess.run(['docker','kill',container],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        receipt['build_status']='environment_error' if guard else 'timeout'
        receipt['practical_diagnostic_guard_reached']=bool(guard)
        receipt['blockers'].append('local_diagnostic_guard_inconclusive' if guard else 'outer_guard_timeout'); return
    receipt['execution_seconds'] = time.monotonic()-start
    if result.exists():
        # Same ownership restoration as the verified public wrapper. Use the
        # already-pinned image; no host password or rolling cleanup image.
        subprocess.run(['docker','run','--rm','--platform','linux/arm64','--network','none',
                        '-v',str(result.resolve())+':/result','--entrypoint','sh',image,'-c',
                        'chown -R "$1:$2" /result && chmod -R u+rwX,go+rX /result',
                        'sh',str(os.getuid()),str(os.getgid())],check=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=120)
    if tree_manifest(case) != prepared_identity: raise ValueError('prepared_input_changed_during_build')
    verify_runtime_code(execution['runtime_code'])
    if not (result/'build-result.json').is_file(): raise ValueError('backend_receipt_missing')
    observed = json.loads((result/'build-result.json').read_text())
    receipt['backend_receipt'] = observed
    receipt['observed']['backend_receipt_sha256'] = sha(result/'build-result.json')
    if observed['case_id'] != contract['case_id'] or architecture(observed['target_arch']) != contract['target_arch']:
        raise ValueError('backend_receipt_identity_mismatch')
    diagnostics_path = result/'build-diagnostics.json'
    diagnostics = json.loads(diagnostics_path.read_text()) if diagnostics_path.is_file() else {}
    if diagnostics:
        if diagnostics.get('case_id') != contract['case_id'] or architecture(diagnostics.get('target_arch')) != contract['target_arch']:
            raise ValueError('backend_diagnostics_identity_mismatch')
        receipt['backend_diagnostics'] = diagnostics
        receipt['observed']['backend_diagnostics_sha256'] = sha(diagnostics_path)
    receipt['build_status'] = backend_status(observed,diagnostics)
    if receipt['build_status'] == 'succeeded':
        try:
            receipt['artifacts'] = verify_artifacts(result/'artifacts',contract,contract['target_arch'],output/'source/tree',source_evidence_path=output/'source-changes-verification.json')
            if (output/'source-changes-verification.json').is_file():receipt['observed']['source_changes_verification']=file_identity(output/'source-changes-verification.json')
        except (ValueError,OSError,subprocess.CalledProcessError) as exc:
            receipt['build_status']='invalid_artifacts';receipt['blockers'].append(str(exc))


OBSERVE = r'''set -eu
dpkg --print-architecture > /results/architecture
dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\t${db:Status-Status}\n' > /results/installed.tsv
uname -a > /results/uname.txt
for cmd in gcc g++ cc ld make go ocamlc ocamlobjinfo dpkg-buildflags; do
  if command -v "$cmd" >/dev/null; then
    command -v "$cmd"; readlink -f "$(command -v "$cmd")"; "$cmd" --version 2>&1 | head -2 || true
    sha256sum "$(readlink -f "$(command -v "$cmd")")" || true
  fi
done > /results/toolchain.txt
dpkg-buildflags > /results/buildflags.txt
cat /proc/self/limits > /results/limits.txt
cat /proc/cpuinfo > /results/cpuinfo.txt
'''

BUILD = r'''set -eu
scratch=$(mktemp -d /tmp/alignment.XXXXXXXX)
chmod 755 "$scratch"
mkdir "$scratch/repo"
cp -a /source/. "$scratch/repo/"
cd "$scratch/repo"
test "$(dpkg-parsechangelog -SSource)" = "$BB_SOURCE"
test "$(dpkg-parsechangelog -SVersion)" = "$BB_VERSION"
test "$(dpkg --print-architecture)" = "$BB_ARCH"
dpkg-checkbuilddeps
printf build > /results/phase
DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -b -uc -us
printf artifacts > /results/phase
find "$scratch" -maxdepth 1 -type f -exec cp '{}' /results/ \;
'''


def build_source(source_dsc, contract, output, *, source_origin, execution):
    """execution is a reviewed local lock, never silently derived from expectations.

    This backend intentionally cannot assert official equivalence. It consumes an
    immutable image; official contracts additionally require every locked DEB and
    an installed payload attestation before running. No reuse of build results.
    """
    output = pathlib.Path(output); output.mkdir(parents=True, exist_ok=False)
    receipt = {'case_id': contract['case_id'], 'source_origin': source_origin, 'source_verification': 'unverified',
               'official_coverage': contract.get('coverage', 'not_in_official_catalog'), 'validation_level': 'exploratory',
               'dependency_status': 'unverified', 'execution_consistency': 'known_difference', 'build_status': 'environment_error',
               'backend': 'local-frozen-image-dpkg-v1', 'expected': contract, 'observed': {},
               'differences': ['local dpkg-buildpackage substitute for deb-obs-build', 'Docker isolated container rather than official chroot'],
               'unknowns': ['official resources', 'official emulation', 'official orchestration exact timer boundaries'], 'blockers': [],
               'timeout_scope': timeout_scope('local-frozen-image-dpkg-v1'),
               'runtime_code': runtime_code_identity()}
    started = time.monotonic(); name = 'bb-align-'+os.urandom(8).hex()
    try:
        verify_runtime_code(execution.get('runtime_code', []))
        if source_origin not in ('original','candidate','original_fallback'): raise ValueError('source_origin_required')
        source = attest_source(source_dsc, output/'source')
        receipt['source_identity'] = source
        if source['identity'] != {'Source': contract['package']['name'], 'Version': contract['package']['version']}: raise ValueError('source_identity_mismatch')
        pin = execution.get('source_sha256')
        if not pin or pin != source['dsc']['sha256']: raise ValueError('source_attestation_mismatch')
        receipt['source_verification'] = 'verified'
        deps = verify_materials(contract, execution.get('materials', {}))
        if execution.get('backend') == 'deb-obs-build':
            run_obs_backend(contract, execution, output, source, deps, receipt)
            if verify_dsc(source_dsc)['dsc']['sha256'] != pin: raise ValueError('source_changed_during_build')
            receipt['total_seconds'] = time.monotonic()-started
            write_once(output/'receipt.json',receipt)
            return receipt
        image = execution['image_id']
        if not re.fullmatch(r'sha256:[a-f0-9]{64}', image): raise ValueError('immutable_image_required')
        inspected = json.loads(subprocess.check_output(['docker','image','inspect',image]))[0]
        receipt['observed']['image'] = {k: inspected.get(k) for k in ('Id','RepoDigests','Architecture','RootFS')}
        arch = architecture(contract['target_arch'])
        if inspected['Architecture'] != arch: raise ValueError('target_architecture_mismatch')
        resources = {'cpus': execution.get('cpus',2), 'memory':execution.get('memory','4g'), 'pids':execution.get('pids',1024), 'network':'none'}
        receipt['observed']['resources'] = resources
        flags = ['--platform','linux/'+arch,'--network','none','--cpus',str(resources['cpus']),'--memory',resources['memory'],'--pids-limit',str(resources['pids']),
                 '-v',str(output.resolve())+':/results']
        probe_command = ['docker','run','--rm',*flags,image,'sh','-c',OBSERVE]
        with (output/'environment.log').open('wb') as log:
            subprocess.run(probe_command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=120)
        actual_arch = (output/'architecture').read_text().strip()
        if actual_arch != arch: raise ValueError('observed_architecture_mismatch')
        installed = []
        for line in (output/'installed.tsv').read_text().splitlines():
            package,version,dep_arch,status = line.split('\t')
            if status == 'installed': installed.append({'package':package,'version':version,'arch':dep_arch})
        receipt['observed']['installed'] = installed
        receipt['observed']['installed_sha256'] = digest(installed)
        if digest(installed) != execution.get('installed_sha256'): raise ValueError('installed_packages_changed')
        if deps:
            actual = {(d['package'],d['arch']):d['version'] for d in installed}
            if any(actual.get((d['package'],d['arch'])) != d['version'] for d in deps): raise ValueError('installed_dependency_mismatch')
            # A version list alone cannot prove installed payload provenance.
            raise ValueError('installed_payload_attestation_unavailable_use_official_backend')
        if contract.get('coverage') == 'covered': raise ValueError('official_dependencies_cannot_be_empty')
        receipt['cache_key'] = cache_key(source=source['tree']['sha256'],contract=contract['contract_sha256'],dependencies=deps,
                                        backend=digest(BUILD),architecture=arch,options=['parallel=2'],execution=receipt['observed'],resources=resources)
        command = ['docker','run','--rm','--name',name,*flags,'-v',str((output/'source/tree').resolve())+':/source:ro',
                   '-e','BB_SOURCE='+contract['package']['name'],'-e','BB_VERSION='+contract['package']['version'],'-e','BB_ARCH='+arch,
                   image,'timeout',str(contract['build'].get('effective_timeout_seconds',14400)),'sh','-c',BUILD]
        receipt['command'] = command
        receipt['observed']['environment'] = {'DEB_BUILD_OPTIONS':'parallel=2', 'credentials_forwarded':False}
        compile_start = time.monotonic()
        with (output/'build.log').open('wb') as log:
            process = subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=contract['build'].get('effective_timeout_seconds',14400)+120)
        receipt['build_seconds'] = time.monotonic()-compile_start
        phase = (output/'phase').read_text() if (output/'phase').exists() else 'environment'
        receipt['build_status'] = 'timeout' if process.returncode == 124 else ('build_failed' if phase == 'build' else 'environment_error') if process.returncode else 'invalid_artifacts'
        if process.returncode == 0:
            try:
                receipt['artifacts'] = verify_artifacts(output,contract,arch,output/'source/tree')
                receipt['build_status'] = 'succeeded'
            except (ValueError, OSError, subprocess.CalledProcessError) as exc:
                receipt['blockers'].append('artifact_verification:'+str(exc))
        if verify_dsc(source_dsc)['dsc']['sha256'] != pin: raise ValueError('source_changed_during_build')
    except subprocess.TimeoutExpired:
        subprocess.run(['docker','kill',name],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
        receipt['build_status'] = 'timeout'; receipt['blockers'].append('outer_guard_timeout')
    except (ValueError, OSError, subprocess.CalledProcessError, KeyError, tarfile.TarError) as exc:
        receipt['blockers'].append(str(exc)); receipt['build_status'] = 'environment_error'
    receipt['total_seconds'] = time.monotonic()-started
    write_once(output/'receipt.json',receipt)
    return receipt
