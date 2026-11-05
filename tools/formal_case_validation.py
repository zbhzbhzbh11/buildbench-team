"""Explicit host Debian validation. Importing performs no subprocess or network work.

Build script/profile adapted from tools/fullfile_validate.py in this repository
at 57e04d777027c3a5f41d933211bdfa0cf2b49152; no Agent/controller/model imports.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import time
import uuid
import zipfile
from decimal import Decimal, InvalidOperation
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

SOURCE_COMMIT = '57e04d777027c3a5f41d933211bdfa0cf2b49152'
SERIES = {'focal':'20.04','groovy':'20.10','hirsute':'21.04','impish':'21.10','jammy':'22.04','kinetic':'22.10',
          'lunar':'23.04','mantic':'23.10','noble':'24.04','oracular':'24.10','plucky':'25.04','questing':'25.10','resolute':'26.04'}
PROTECTED = {'.git','.env','.ssh','manifest.json','task.json','case.json','agent-result.json','build-result.json'}
MAX_SOURCE_BYTES = 2 * 1024 * 1024 * 1024


def _host_module(name):
    spec=importlib.util.spec_from_file_location('_bb_host_'+name,Path(__file__).with_name(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def inspect_deb_payload(package,target,package_arch):
    import tarfile
    try:return _host_module('elf').inspect_deb_payload(package,target,package_arch)
    except tarfile.TarError:raise ValueError('invalid_package_payload') from None


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def tree_digest(entries):
    return digest(json.dumps(entries,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode())


def safe_relative(value):
    if not isinstance(value,str) or not value or len(value)>1024:
        raise ValueError('invalid_relative_path')
    path=PurePosixPath(value)
    if (path.is_absolute() or path.as_posix()!=value or '\\' in value or ':' in value or any(ord(c)<32 for c in value)
            or any(part in {'.','..',''} or part.endswith(('.',' ')) for part in path.parts)):
        raise ValueError('unsafe_relative_path')
    return path


def no_links(path):
    path=Path(path).absolute()
    for part in [*reversed(path.parents),path]:
        try:
            info=part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
            raise ValueError('linked_or_reparse_path')
    return path.resolve()


def ordinary(path):
    path=no_links(path)
    info=path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
        raise ValueError('nonordinary_file')
    return path


def write_json(path,data):
    path=no_links(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        ordinary(path)
    fd,name=tempfile.mkstemp(prefix='.validation-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write((json.dumps(data,sort_keys=True,indent=2,ensure_ascii=False,allow_nan=False)+'\n').encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextmanager
def exclusive(path):
    path=no_links(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    try:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError as exc:
        raise ValueError('validation_meter_locked') from exc
    os.close(fd)
    try:
        yield
    finally:
        ordinary(path).unlink()


class BuildMeter:
    """Reserved attempts never reset; a persistent running slot enforces one build."""
    def __init__(self,path,max_build_calls=9):
        if type(max_build_calls) is not int or max_build_calls<1:
            raise ValueError('invalid_build_cap')
        self.initial_max_build_calls=max_build_calls
        self.path=no_links(path)
        self.lock=self.path.with_name(self.path.name+'.lock')
        self.active=self.path.with_name(self.path.name+'.running')
        with exclusive(self.lock):
            data=self._read()
            data['max_build_calls']=min(max_build_calls,data['max_build_calls'])
            write_json(self.path,data)

    def _read(self):
        if not self.path.exists():
            return {'schema_version':'formal-build-meter.1','max_build_calls':self.initial_max_build_calls,'attempts':[]}
        data=json.loads(ordinary(self.path).read_text(encoding='utf-8'))
        if (not isinstance(data,dict) or data.get('schema_version')!='formal-build-meter.1'
                or type(data.get('max_build_calls')) is not int or data['max_build_calls']<1
                or not isinstance(data.get('attempts'),list)):
            raise ValueError('invalid_build_meter')
        return data

    def reserve(self,kind,identity):
        if kind not in {'baseline','candidate','hello'} or not isinstance(identity,str) or not identity or len(identity)>4096:
            raise ValueError('invalid_build_identity')
        with exclusive(self.lock):
            data=self._read()
            if len(data['attempts'])>=data['max_build_calls']:
                raise ValueError('full_build_cap_exhausted')
            attempt_id=uuid.uuid4().hex
            data['attempts'].append({'id':attempt_id,'kind':kind,'identity':identity,'status':'reserved','reserved_ns':time.time_ns()})
            write_json(self.path,data)
        return attempt_id

    def start(self,attempt_id):
        with exclusive(self.lock):
            data=self._read()
            entry=next((entry for entry in data['attempts'] if entry['id']==attempt_id),None)
            if entry is None or entry['status']!='reserved':
                raise ValueError('invalid_build_start')
            try:
                fd=os.open(no_links(self.active),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            except FileExistsError as exc:
                raise ValueError('full_build_already_running_or_uncertain') from exc
            with os.fdopen(fd,'w',encoding='utf-8') as stream:
                json.dump({'attempt_id':attempt_id},stream)
                stream.flush()
                os.fsync(stream.fileno())
            entry.update(status='running',started_ns=time.time_ns())
            write_json(self.path,data)

    def finish(self,attempt_id,status,*,release=True):
        with exclusive(self.lock):
            data=self._read()
            entry=next((entry for entry in data['attempts'] if entry['id']==attempt_id),None)
            if entry is None or entry['status']!='running' or not isinstance(status,str):
                raise ValueError('invalid_build_finish')
            if json.loads(ordinary(self.active).read_text(encoding='utf-8')).get('attempt_id')!=attempt_id:
                raise ValueError('build_running_slot_mismatch')
            entry.update(status=status,finished_ns=time.time_ns(),cleanup_confirmed=release)
            write_json(self.path,data)
            if release:
                ordinary(self.active).unlink()

    def summary(self):
        with exclusive(self.lock):
            data=self._read()
            return {**data,'build_calls':len(data['attempts']),'max_concurrency':1,'active_or_uncertain':no_links(self.active).exists()}


def tree_state(root):
    root=no_links(root)
    if not root.is_dir():
        raise ValueError('missing_source_directory')
    result,total={},0
    for directory,dirs,files in os.walk(root,followlinks=False):
        for name in sorted(dirs+files):
            path=Path(directory)/name
            relative=path.relative_to(root).as_posix()
            safe_relative(relative)
            info=path.lstat()
            if any(part.casefold()=='.git' for part in PurePosixPath(relative).parts):
                # Upstream submodule pointers are data, never control metadata.
                # Relative gitdir text is retained verbatim and never resolved.
                if name!='.git' or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>4096:
                    raise ValueError('git_metadata_in_source')
                raw=ordinary(path).read_bytes()
                if not re.fullmatch(rb'gitdir: (?!/)[A-Za-z0-9_./+ -]+\r?\n?',raw):
                    raise ValueError('invalid_inert_git_marker')
            if stat.S_ISLNK(info.st_mode):
                target=os.readlink(path)
                try:
                    resolved=path.resolve()
                except (OSError,RuntimeError) as exc:
                    raise ValueError('invalid_source_symlink') from exc
                if Path(target).is_absolute() or not resolved.is_relative_to(root):
                    raise ValueError('source_symlink_escapes_tree')
                result[relative]={'link':target}
            elif getattr(info,'st_file_attributes',0)&0x400:
                raise ValueError('source_reparse_point')
            elif stat.S_ISREG(info.st_mode):
                if info.st_nlink!=1:
                    raise ValueError('source_hardlink')
                total+=info.st_size
                if total>MAX_SOURCE_BYTES or len(result)>=200000:
                    raise ValueError('source_resource_limit')
                result[relative]={'sha256':file_digest(path),'mode':stat.S_IMODE(info.st_mode)}
            elif not stat.S_ISDIR(info.st_mode):
                raise ValueError('nonregular_source_entry')
        dirs[:]=[name for name in dirs if not (Path(directory)/name).is_symlink()]
    return result


def clean_replay(original_repo,modified_repo,output):
    original,modified,output=map(no_links,(original_repo,modified_repo,output))
    if any(output.is_relative_to(repo) or repo.is_relative_to(output) for repo in (original,modified)) or output.exists():
        raise ValueError('replay_requires_new_external_output')
    before,after=tree_state(original),tree_state(modified)
    changed=sorted(path for path in before.keys()|after.keys() if before.get(path)!=after.get(path))
    if not changed:
        raise ValueError('no_net_source_change')
    for name in changed:
        parts=safe_relative(name).parts
        if not name.startswith('input/') or any(part.lower() in PROTECTED or part.lower().startswith('.env') for part in parts):
            raise ValueError('edit_outside_formal_source_or_protected_input')
        old,new=before.get(name),after.get(name)
        if not new or 'link' in new or old and 'link' in old:
            raise ValueError('link_edits_and_deletions_unsupported')
        raw=ordinary(modified/name).read_bytes()
        if b'\0' in raw:
            raise ValueError('binary_source_change')
        text=raw.decode('utf-8')
        old_text=(original/name).read_text(encoding='utf-8') if old else ''
        reject_noop_overrides(old_text,text)
        patterns=(r'\|\|\s*(?:true|:)',r'\b(?:nocheck|skip_tests|skiptests|disable-tests|NDEBUG)\b',
                  r'\b(?:pytest\.skip|pytest\.mark\.(?:skip|skipif|xfail)|unittest\.skip|exit\s+0)\b')
        if any(len(re.findall(pattern,text))>len(re.findall(pattern,old_text)) for pattern in patterns):
            raise ValueError('build_or_test_bypass')
        if name.endswith('/debian/control') and old:
            if re.findall(r'^Package:\s*(\S+)',old_text,re.M)!=re.findall(r'^Package:\s*(\S+)',text,re.M):
                raise ValueError('binary_package_inventory_changed')
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix='formal-diff-') as temporary:
        temporary=Path(temporary)
        shutil.copytree(original,temporary/'original',symlinks=True)
        shutil.copytree(modified,temporary/'modified',symlinks=True)
        proc=subprocess.run(['git','-c','core.autocrlf=false','-c','core.filemode=true','diff','--no-index',
                             '--no-ext-diff','--no-renames','--binary','--','original','modified'],cwd=temporary,
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120)
        if proc.returncode not in {0,1}:
            raise ValueError('git_diff_failed')
        patch_bytes=proc.stdout
    patch_path=output/'repair.diff'
    patch_path.write_bytes(patch_bytes)
    replay=output/'replay'
    shutil.copytree(original,replay,symlinks=True)
    if patch_bytes:
        for check in (True,False):
            proc=subprocess.run(['git','-c','core.autocrlf=false','apply','--no-index','--directory=replay','--binary','-p2',*(['--check'] if check else []),str(patch_path)],cwd=output,
                                stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=120)
            if proc.returncode:
                (output/'replay-error.log').write_bytes(proc.stdout)
                raise ValueError('git_diff_replay_failed')
    # Git tracks executable bits; this independent manifest keeps all mode bits.
    for name in changed:
        ordinary(replay/name).chmod(after[name]['mode'])
    replayed=tree_state(replay)
    if replayed!=after:
        raise ValueError('full_replay_tree_mismatch')
    result={'status':'passed','modified_paths':changed,'replay':str(replay),'diff':str(patch_path),
            'baseline_tree_sha256':tree_digest(before),'tree_sha256':tree_digest(after),'candidate_tree_sha256':tree_digest(after),
            'replay_sha256':tree_digest(replayed),'diff_sha256':digest(patch_bytes),'git_apply_strip':2,'verification_status':'unverified'}
    write_json(output/'replay-check.json',result)
    return result


def reject_noop_overrides(old: str, new: str) -> None:
    pattern = re.compile(r'^(override_dh_auto_(test|build|configure)(?:-(?:arch|indep))?)[^:\n]*:[ \t]*([^\n]*)\n((?:[ \t].*(?:\n|$)|\n)*)', re.M)
    previous = {(m.group(1), m.group(3), m.group(4)) for m in pattern.finditer(old)}
    test_command = re.compile(r'(?:[A-Za-z_]\w*=\S+\s+)*(?:dh_auto_test\b|pytest\b|py\.test\b|nosetests\w*\b|ctest\b|prove\b|python\d*(?:\.\d+)?\s+-m\s+(?:pytest|unittest)\b|(?:make|\$\(MAKE\))\s+.*\b(?:check|tests?)\b)')
    build_command = re.compile(r'(?:[A-Za-z_]\w*=\S+\s+)*(?:dh_auto_(?:build|configure)\b|make\b|\$\(MAKE\)|ninja\b|cmake\b|meson\b|cargo\b|python\d*(?:\.\d+)?\s+setup\.py\s+(?:build|configure)\b)')
    for match in pattern.finditer(new):
        if (match.group(1), match.group(3), match.group(4)) in previous:
            continue
        lines = [match.group(3).lstrip(';'), *match.group(4).splitlines()]
        commands = [line.split('#', 1)[0].strip().lstrip('@+').strip() for line in lines]
        allowed = test_command if match.group(2) == 'test' else build_command
        inactive = re.compile(r"(?:^|[\s'\"])(?:--(?:collect-only|co|show-only|help|version|dry-run|no-act)(?:=\S+)?|-(?:N|h|V))(?=$|[\s'\"])")
        if not any(command and not command.startswith('-') and allowed.match(command) and not inactive.search(command) for command in commands):
            raise ValueError('Build/test override must retain an actual supported build/test command')


def build_profile(case):
    platform=case.get('platform',{})
    arch=_host_module('build_environment').validate_direction(platform)['debian']
    series=platform.get('series')
    if platform.get('distribution')!='ubuntu' or series not in SERIES or arch is None:
        raise ValueError('unsupported_case_build_profile')
    return {'image':'ubuntu:'+SERIES[series],'platform':'linux/'+arch,'series':series,'architecture':arch,
            'binary_build':'all_packages_with_tests','source_commit':SOURCE_COMMIT}


BUILD_SCRIPT = r'''set -eu
printf repositories > /results/phase
opts='-o Acquire::https::CaInfo=/host-ca.crt -o Acquire::Retries=2'
find /etc/apt -maxdepth 2 -type f \( -name '*.sources' -o -name '*.list' \) -exec sed -i 's@http://@https://@g' {} +
if ! apt-get $opts update; then
  rm -f /etc/apt/sources.list.d/ubuntu.sources
  printf 'deb https://old-releases.ubuntu.com/ubuntu/ %s main universe multiverse restricted\ndeb https://old-releases.ubuntu.com/ubuntu/ %s-updates main universe multiverse restricted\n' "$BB_SERIES" "$BB_SERIES" > /etc/apt/sources.list
  apt-get $opts update || exit 11
fi
printf dependencies > /results/phase
apt-get $opts install -y --no-install-recommends build-essential dpkg-dev devscripts equivs fakeroot ca-certificates || exit 12
printf copy > /results/phase
mkdir /build
cp -a /source /build/repo
cd /build/repo
printf dependencies > /results/phase
mk-build-deps --install --remove --tool "apt-get $opts -y --no-install-recommends -o Debug::pkgProblemResolver=yes" debian/control || exit 12
dpkg-checkbuilddeps || exit 13
dpkg-query -W > /results/installed-packages.txt
dpkg-architecture -qDEB_HOST_ARCH > /results/target-architecture.txt
uname -m > /results/kernel-architecture.txt
gcc --version > /results/gcc-version.txt
dpkg --version > /results/dpkg-version.txt
printf build > /results/phase
set +e
PYTHONUNBUFFERED=1 dpkg-buildpackage -b -uc -us
build_exit=$?
set -e
if [ "$build_exit" -ne 0 ]; then exit "$build_exit"; fi
printf artifacts > /results/phase
for file in /build/*.changes /build/*.deb /build/*.ddeb /build/*.buildinfo; do
  if [ -f "$file" ]; then cp "$file" /results/; fi
done
'''


def historical_toolchain_profile(value):
    """Canonical identity for operator-supplied original Debian tool packages."""
    if (type(value) is not dict or set(value)!={'schema_version','packages'}
            or value.get('schema_version')!='historical-toolchain.1'
            or type(value.get('packages')) is not list or not 1<=len(value['packages'])<=32):
        raise ValueError('invalid_historical_toolchain_manifest')
    packages,names,files=[],set(),set()
    patterns={'file':r'[A-Za-z0-9][A-Za-z0-9.+_~-]*\.deb','sha256':r'[a-f0-9]{64}',
              'package':r'[a-z0-9][a-z0-9+.-]*','version':r'[0-9][A-Za-z0-9.+:~-]*',
              'architecture':r'[a-z0-9][a-z0-9-]*'}
    for item in value['packages']:
        if (type(item) is not dict or set(item)!=set(patterns)
                or any(not isinstance(item[key],str) or len(item[key])>255
                       or not re.fullmatch(pattern,item[key]) for key,pattern in patterns.items())):
            raise ValueError('invalid_historical_toolchain_package')
        if item['package'] in names or item['file'].casefold() in files:
            raise ValueError('duplicate_historical_toolchain_package')
        names.add(item['package']);files.add(item['file'].casefold())
        packages.append(dict(item))
    return {'schema_version':'historical-toolchain.1','packages':sorted(packages,key=lambda item:item['package'])}


def load_historical_toolchain(manifest_path):
    """Verify a bounded local bundle; never download, install, or launch commands."""
    manifest_path=ordinary(manifest_path)
    if manifest_path.stat().st_size>1024*1024:
        raise ValueError('historical_toolchain_manifest_too_large')
    profile=historical_toolchain_profile(json.loads(manifest_path.read_text(encoding='utf-8')))
    total=0
    for item in profile['packages']:
        path=ordinary(manifest_path.parent/item['file'])
        total+=path.stat().st_size
        if total>512*1024*1024:
            raise ValueError('historical_toolchain_packages_too_large')
        if file_digest(path)!=item['sha256']:
            raise ValueError('historical_toolchain_package_checksum_mismatch')
        with path.open('rb') as stream:
            if stream.read(8)!=b'!<arch>\n':
                raise ValueError('historical_toolchain_package_format_mismatch')
    return {'manifest':profile,'manifest_path':str(manifest_path),'directory':str(manifest_path.parent)}


def stage_historical_toolchain(bundle,destination):
    destination=no_links(destination)
    if destination.exists():
        raise ValueError('historical_toolchain_staging_requires_new_directory')
    # Validate the whole input before any evidence copy; recheck the copy too.
    checked=load_historical_toolchain(bundle['manifest_path'])
    if checked['manifest']!=bundle['manifest']:
        raise ValueError('historical_toolchain_manifest_changed')
    destination.mkdir()
    for item in checked['manifest']['packages']:
        shutil.copy2(ordinary(Path(checked['directory'])/item['file']),destination/item['file'])
    write_json(destination/'manifest.json',checked['manifest'])
    return load_historical_toolchain(destination/'manifest.json')


def historical_toolchain_hook(profile):
    """Only install checksum-bound .deb files after ordinary build dependencies."""
    profile=historical_toolchain_profile(profile)
    quote=shlex.quote
    packages=profile['packages']
    paths=[quote('/historical-toolchain/'+item['file']) for item in packages]
    checksums='\n'.join(item['sha256']+'  '+item['file'] for item in packages)+'\n'
    lines=['printf historical_toolchain > /results/phase',
           "printf '%s' "+quote(checksums)+' > /results/historical-toolchain-expected-sha256.txt',
           '(cd /historical-toolchain && sha256sum --strict -c /results/historical-toolchain-expected-sha256.txt) || exit 14']
    for item,path in zip(packages,paths):
        for field,key in (('Package','package'),('Version','version'),('Architecture','architecture')):
            lines.extend(['package_field=$(dpkg-deb -f '+path+' '+field+') || exit 14',
                          '[ "$package_field" = '+quote(item[key])+' ] || exit 14'])
    lines.extend(['dpkg -i '+' '.join(paths)+' || exit 14',': > /results/historical-toolchain-installed.txt'])
    for item in packages:
        package=quote(item['package'])
        expected='\t'.join(item[key] for key in ('package','version','architecture'))
        lines.extend(['package_status=$(dpkg-query -W -f=\'${Status}\' '+package+') || exit 14',
                      '[ "$package_status" = \'install ok installed\' ] || exit 14',
                      'installed=$(dpkg-query -W -f=\'${Package}\\t${Version}\\t${Architecture}\' '+package+') || exit 14',
                      '[ "$installed" = '+quote(expected)+' ] || exit 14',
                      'printf \'%s\\n\' "$installed" >> /results/historical-toolchain-installed.txt'])
    lines.extend(['sha256sum '+' '.join(paths)+' > /results/historical-toolchain-package-sha256.txt',
                  "printf '%s\\n' "+quote(json.dumps(profile,sort_keys=True,separators=(',',':')))+' > /results/historical-toolchain-manifest.json',
                  'printf dependencies > /results/phase'])
    return '\n'.join(lines)+'\n'


def historical_build_script(profile=None):
    if profile is None:return BUILD_SCRIPT
    marker='dpkg-checkbuilddeps || exit 13\n'
    if BUILD_SCRIPT.count(marker)!=1:
        raise ValueError('historical_toolchain_hook_location_changed')
    return BUILD_SCRIPT.replace(marker,historical_toolchain_hook(profile)+marker,1)


def build_configuration(*,cpus='2',cpuset_cpus=None,parallel=2,historical_toolchain=None):
    if (not isinstance(cpus,str) or not re.fullmatch(r'(?:[0-7](?:\.[0-9]{1,3})?|8)',cpus)
            or type(parallel) is not int or not 1<=parallel<=8
            or (cpuset_cpus is not None and (not isinstance(cpuset_cpus,str) or not re.fullmatch(r'[0-9]+(?:-[0-9]+)?(?:,[0-9]+(?:-[0-9]+)?)*',cpuset_cpus)))):
        raise ValueError('invalid_build_resources')
    result={'schema_version':'formal-build-configuration.2','build_script_sha256':digest(BUILD_SCRIPT.encode()),
            'cpus':cpus,'cpuset_cpus':cpuset_cpus,'memory':'4g','pids_limit':'1024','parallel':parallel,'source_mount':'read_only',
            'test_command':'dpkg-buildpackage -b -uc -us; original Debian test targets',
            'environment':{'DEBIAN_FRONTEND':'noninteractive','DEB_BUILD_OPTIONS':'parallel='+str(parallel),'PYTHONUNBUFFERED':'1'}}
    if historical_toolchain is not None:
        profile=historical_toolchain_profile(historical_toolchain)
        result.update(schema_version='formal-build-configuration.3',historical_toolchain=profile,
                      build_script_sha256=digest(historical_build_script(profile).encode()))
    return result


def normalize_configuration(configuration=None):
    if configuration is None:return build_configuration()
    if type(configuration) is not dict:raise ValueError('invalid_build_configuration')
    expected=build_configuration(cpus=configuration.get('cpus'),cpuset_cpus=configuration.get('cpuset_cpus'),parallel=configuration.get('parallel'),
                                 historical_toolchain=configuration.get('historical_toolchain'))
    if configuration!=expected:raise ValueError('build_configuration_changed')
    return expected


def configuration_with_toolchain(configuration,bundle,target):
    configuration=normalize_configuration(configuration)
    requested=configuration.get('historical_toolchain')
    if bundle is None:
        if requested is not None:raise ValueError('historical_toolchain_manifest_required')
        return configuration
    profile=bundle['manifest']
    if any(item['architecture'] not in {'all',target} for item in profile['packages']):
        raise ValueError('historical_toolchain_architecture_mismatch')
    if requested is not None and requested!=profile:
        raise ValueError('historical_toolchain_configuration_mismatch')
    return build_configuration(cpus=configuration['cpus'],cpuset_cpus=configuration['cpuset_cpus'],
                               parallel=configuration['parallel'],historical_toolchain=profile)


def audit_historical_toolchain(artifacts,profile):
    packages=profile['packages']
    expected=['\t'.join(item[key] for key in ('package','version','architecture')) for item in packages]
    installed=ordinary(artifacts/'historical-toolchain-installed.txt').read_text(encoding='utf-8').splitlines()
    recorded=json.loads(ordinary(artifacts/'historical-toolchain-manifest.json').read_text(encoding='utf-8'))
    checksums=ordinary(artifacts/'historical-toolchain-package-sha256.txt').read_text(encoding='utf-8').splitlines()
    if (installed!=expected or recorded!=profile
            or [line.split() for line in checksums]!=[[item['sha256'],'/historical-toolchain/'+item['file']] for item in packages]):
        raise ValueError('historical_toolchain_installed_evidence_mismatch')
    return ('historical-toolchain-installed.txt','historical-toolchain-manifest.json','historical-toolchain-package-sha256.txt')


RESOURCE_SCRIPT=r'''printf '__cpu_max__\n'; cat /sys/fs/cgroup/cpu.max
printf '__cpu_stat__\n'; cat /sys/fs/cgroup/cpu.stat
printf '__cpuset__\n'; cat /sys/fs/cgroup/cpuset.cpus.effective
printf '__load__\n'; cat /proc/loadavg
printf '__processes__\n'; ps -e -o pid,ppid,stat,time,comm'''


def resource_snapshot(container):
    """Container-external observation; no wrapped Python or signal interception."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',container):raise ValueError('invalid_container')
    result=subprocess.run(['docker','exec',container,'sh','-c',RESOURCE_SCRIPT],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=10)
    sections={};key=None
    for line in result.stdout[:8192].splitlines():
        if line in ('__cpu_max__','__cpu_stat__','__cpuset__','__load__','__processes__'):
            key=line.strip('_');sections[key]=[]
        elif key:sections[key].append(line)
    stats={}
    for line in sections.get('cpu_stat',[]):
        fields=line.split()
        if len(fields)==2 and fields[0] in ('usage_usec','user_usec','system_usec','nr_periods','nr_throttled','throttled_usec') and fields[1].isdigit():stats[fields[0]]=int(fields[1])
    return {'exit_code':result.returncode,'monotonic':time.monotonic(),'cpu_max':' '.join(sections.get('cpu_max',[])),
            'cpu_stat':stats,'cpuset_cpus_effective':' '.join(sections.get('cpuset',[])),
            'container_loadavg':' '.join(sections.get('load',[])),'processes':sections.get('processes',[])[:80]}


def resource_delta(before,after):
    return {key:after['cpu_stat'][key]-value for key,value in before.get('cpu_stat',{}).items() if key in after.get('cpu_stat',{})}


def run_observed_command(command,stream,timeout,container,evidence):
    """Only the host observes; original child stdout and signal handling stay intact."""
    started=time.monotonic();samples=[];clocks=[];last=-10;code=None
    process=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT)
    try:
        while True:
            code=process.poll()
            if code is not None:return subprocess.CompletedProcess(command,code)
            now=time.monotonic()
            clocks.append({'monotonic':now,'wall_clock':time.time()})
            if now-started>timeout:raise subprocess.TimeoutExpired(command,timeout)
            if now-last>=5:
                try:
                    sample=resource_snapshot(container)
                    load=Path('/proc/loadavg')
                    sample['host_loadavg']=load.read_text()[:256].strip() if load.exists() else None
                    samples.append(sample)
                except (OSError,subprocess.SubprocessError):
                    samples.append({'monotonic':now,'status':'unavailable'})
                last=now
            time.sleep(.25)
    finally:
        if code is None:
            process.kill();process.wait(timeout=10)
        usable=[x for x in samples if x.get('exit_code')==0 and x.get('cpu_stat')]
        try:
            write_json(evidence,{'schema_version':'external-resource-observation.1','samples':samples,
                'clock_samples':clocks,'max_wall_monotonic_step_seconds':max((abs((b['wall_clock']-a['wall_clock'])-(b['monotonic']-a['monotonic'])) for a,b in zip(clocks,clocks[1:])),default=0),
                'elapsed_seconds':time.monotonic()-started,
                'sampled_cpu_delta':resource_delta(usable[0],usable[-1]) if len(usable)>1 else {},
                'delta_scope':'first to last available live-container sample; excludes exited interval'})
        except OSError:
            pass  # Observation cannot replace the actual command result.


def capture_test_diagnostics(container,output):
    """Only fixed test/build files, collected before cleanup; never change build status."""
    output=no_links(output)
    output.mkdir()
    names=('rundoctests.py','debian/rules','debian/adhoc/tests/check-doctest',
           'build/dh-test-auto_build-bare.sh','build/dh-test-auto_build-pari.sh',
           'src/cysignals/alarm.pyx','src/cysignals/pselect.pyx','src/cysignals/pysignals.pyx','src/cysignals/signals.pyx')
    files=[]
    for name in names:
        destination=output/name
        destination.parent.mkdir(parents=True,exist_ok=True)
        # Stream the archive under a fixed cap instead of buffering arbitrary
        # container output. Archives are retained as evidence, never extracted.
        archive=destination.with_name(destination.name+'.tar')
        with tempfile.TemporaryFile() as stream:
            proc=subprocess.run(['docker','cp',container+':/build/repo/'+name,'-'],stdout=stream,stderr=subprocess.DEVNULL,timeout=30)
            stream.seek(0)
            data=stream.read(2*1024*1024+1)
            code=proc.returncode
        if len(data)>2*1024*1024:
            files.append({'name':name,'status':'size_limit'})
            continue
        if code==0:
            archive.write_bytes(data)
            files.append({'name':name,'status':'collected','bytes':len(data),'sha256':digest(data)})
        else:
            files.append({'name':name,'status':'unavailable','exit_code':code})
    return {'status':'collected','files':files}


PREFLIGHT_SCRIPT = r'''printf preflight > /results/phase
mkdir -p /tmp/bb-preflight
printf probe > /tmp/bb-preflight/probe
tar -cf /tmp/bb-probe.tar -C /tmp/bb-preflight probe
tar -xf /tmp/bb-probe.tar -C /tmp/bb-preflight
test "$(cat /tmp/bb-preflight/probe)" = probe
dpkg-deb --version > /results/dpkg-deb-version.txt
python3 -c 'import os, subprocess, tempfile; f=tempfile.TemporaryFile(); f.write(b"probe"); f.flush(); os.fsync(f.fileno()); assert subprocess.run(["/bin/true"]).returncode == 0'
python3 --version > /results/python-version.txt
printf 'int main(void) {return 0;}\n' > /tmp/bb-preflight/probe.c
gcc /tmp/bb-preflight/probe.c -o /tmp/bb-preflight/compiler-probe
/tmp/bb-preflight/compiler-probe
printf passed > /results/preflight-status
'''


def prepared_preflight_script():
    # Python is used only for an extra filesystem/exec probe, not by the host
    # controller inside this image. Package-required Python is still enforced
    # by dpkg-checkbuilddeps. A C-only prepared image must not need Python just
    # to satisfy an optional validator probe.
    return PREFLIGHT_SCRIPT.replace('python3 -c ',
        'if command -v python3 >/dev/null 2>&1; then\npython3 -c ',1).replace(
        'python3 --version > /results/python-version.txt',
        'python3 --version > /results/python-version.txt\n'
        'else\nprintf unavailable_optional_probe > /results/python-version.txt\n/bin/true\nfi',1)


def execution_script(configuration,preparation_timeout=1800,build_timeout=1800):
    for value in (preparation_timeout,build_timeout):
        if type(value) is not int or value<1:
            raise ValueError('invalid_phase_timeout')
    script=historical_build_script(configuration.get('historical_toolchain'))
    prepare,build=script.split('printf build > /results/phase\n',1)
    prepare=prepare.replace('fakeroot ca-certificates ||','fakeroot ca-certificates python3 ||')
    # Run the platform probe after tools are installed, before source is copied.
    prepare=prepare.replace('printf copy > /results/phase\n',PREFLIGHT_SCRIPT+'printf copy > /results/phase\n')
    lines=['set -eu', 'export GIT_DIR=/nonexistent-buildbench-git',
           'export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null']
    for phase,limit,body in (('preparation',preparation_timeout,prepare),
                             ('build',build_timeout,'set -eu\ncd /build/repo\nprintf build > /results/phase\n'+build)):
        lines.extend(['cat /proc/uptime > /results/'+phase+'-start','set +e',
                      'timeout '+str(limit)+' sh -c '+shlex.quote(body),'phase_exit=$?', 'set -e',
                      'cat /proc/uptime > /results/'+phase+'-end',
                      'if [ "$phase_exit" -ne 0 ]; then exit "$phase_exit"; fi'])
    return '\n'.join(lines)+'\n'


def phase_timings(artifacts):
    result={'preparation_seconds':None,'build_seconds':None,'clock':'linux_proc_uptime_monotonic'}
    for phase in ('preparation','build'):
        try:
            start,end=(Decimal(ordinary(Path(artifacts)/(phase+'-'+event)).read_text().split()[0]) for event in ('start','end'))
            if start.is_finite() and end.is_finite() and end>=start>=0:
                result[phase+'_seconds']=float(end-start)
        except (OSError,ValueError,IndexError,InvalidOperation):
            pass
    return result


def docker_command(source_dir,artifacts,case,container,timeout=1800,*,configuration=None,historical_toolchain_manifest=None,preparation_timeout=1800,build_environment=None):
    if type(timeout) is not int or timeout<1 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',container):
        raise ValueError('invalid_build_timeout_or_container')
    profile=build_profile(case)
    bundle=load_historical_toolchain(historical_toolchain_manifest) if historical_toolchain_manifest is not None else None
    config=configuration_with_toolchain(configuration,bundle,profile['architecture'])
    prepared=_host_module('build_environment').BuildEnvironment.from_dict(build_environment,case) if build_environment is not None else None
    if prepared and prepared.timeout_seconds is not None:timeout=min(timeout,prepared.timeout_seconds)
    if prepared and bundle:raise ValueError('prepared_environment_cannot_install_toolchain')
    script=execution_script(config,preparation_timeout,timeout)
    if prepared:
        _,build=script.split('cat /proc/uptime > /results/build-start',1)
        preparation='''set -eu
test "$(dpkg --print-architecture)" = "$BB_EXPECTED_ARCH"
. /etc/os-release
test "$ID" = "$BB_EXPECTED_DISTRIBUTION"
test "$VERSION_ID" = "$BB_EXPECTED_RELEASE"
'''+prepared_preflight_script()+'''printf copy > /results/phase
mkdir /build
cp -a /source /build/repo
diff -qr --no-dereference /source /build/repo
cd /build/repo
printf dependencies > /results/phase
dpkg-checkbuilddeps
dpkg-query -W > /results/installed-packages.txt
dpkg-architecture -qDEB_HOST_ARCH > /results/target-architecture.txt
uname -m > /results/kernel-architecture.txt
gcc --version > /results/gcc-version.txt
dpkg --version > /results/dpkg-version.txt
'''
        script='set -eu\nexport GIT_DIR=/nonexistent-buildbench-git GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null\ncat /proc/uptime > /results/preparation-start\ntimeout '+str(preparation_timeout)+' sh -c '+shlex.quote(preparation)+'\ncat /proc/uptime > /results/preparation-end\ncat /proc/uptime > /results/build-start'+build
    return ['docker','run',*(['--pull','never','--network','none'] if prepared else []),'--name',container,'--platform',profile['platform'],'--cpus',config['cpus'],'--memory',config['memory'],'--pids-limit',config['pids_limit'],
            *(['--cpuset-cpus',config['cpuset_cpus']] if config['cpuset_cpus'] else []),
            *[item for key,value in config['environment'].items() for item in ('-e',key+'='+value)],'-e','BB_SERIES='+profile['series'],
            *(['-e','BB_EXPECTED_ARCH='+profile['architecture'],'-e','BB_EXPECTED_DISTRIBUTION='+prepared.distribution,'-e','BB_EXPECTED_RELEASE='+prepared.release] if prepared else ['-v','/etc/ssl/certs/ca-certificates.crt:/host-ca.crt:ro']),'-v',str(no_links(source_dir))+':/source:ro',
            '-v',str(no_links(artifacts))+':/results',
            *(['-v',bundle['directory']+':/historical-toolchain:ro'] if bundle else []),
            prepared.image if prepared else profile['image'],'timeout',str(preparation_timeout+timeout+30),'sh','-c',script]


def deb822(text):
    fields,current={},None
    for line in text.splitlines():
        if not line or line.startswith('#'):
            continue
        if line.startswith((' ','\t')):
            if current is None:
                raise ValueError('invalid_debian_continuation')
            fields[current]+='\n'+line.strip()
        elif ':' in line:
            current,value=line.split(':',1)
            if current in fields:
                raise ValueError('duplicate_debian_field')
            fields[current]=value.strip()
    return fields


def expected_packages(source_dir,target):
    control=ordinary(Path(source_dir)/'debian/control').read_text(encoding='utf-8')
    result={}
    for paragraph in re.split(r'\n\s*\n',control):
        fields=deb822(paragraph)
        if 'Package' not in fields:
            continue
        architecture=fields.get('Architecture','').split()
        if any(item in {'any','all','linux-any','any-'+target,target} for item in architecture):
            if fields['Package'] in result:
                raise ValueError('duplicate_control_binary_package')
            result[fields['Package']]='all' if architecture==['all'] else target
    if not result:
        raise ValueError('missing_expected_binary_packages')
    return result


def audit_artifacts(artifacts,case,source_dir,*,exit_code):
    if type(exit_code) is not int or exit_code!=0:
        raise ValueError('build_did_not_exit_successfully')
    artifacts=no_links(artifacts)
    target=build_profile(case)['architecture']
    changes=list(artifacts.glob('*.changes'))
    if len(changes)!=1:
        raise ValueError('expected_one_changes_file')
    fields=deb822(ordinary(changes[0]).read_text(encoding='utf-8'))
    if fields.get('Source','').split(' ',1)[0]!=case['package']['name'] or fields.get('Version')!=case['package']['version']:
        raise ValueError('changes_source_or_version_mismatch')
    architectures=set(fields.get('Architecture','').split())
    if not architectures or not architectures<={target,'all'}:
        raise ValueError('changes_architecture_mismatch')
    expected=expected_packages(source_dir,target)
    entries,binary,package_architectures=[],{},set()
    rows=fields.get('Checksums-Sha256','').strip().splitlines()
    if not rows or not fields.get('Files'):
        raise ValueError('changes_missing_checksums')
    names=set()
    for row in rows:
        parts=row.split()
        if len(parts)!=3 or not re.fullmatch(r'[a-f0-9]{64}',parts[0]) or not parts[1].isdigit():
            raise ValueError('malformed_changes_checksum')
        checksum,size,name=parts
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name) or name in names:
            raise ValueError('invalid_or_duplicate_artifact_name')
        names.add(name)
        path=ordinary(artifacts/name)
        if path.stat().st_size!=int(size) or file_digest(path)!=checksum:
            raise ValueError('artifact_digest_mismatch')
        entry={'name':name,'bytes':int(size),'sha256':checksum}
        if name.endswith(('.deb','.ddeb')):
            proc=subprocess.run(['dpkg-deb','-f',str(path),'Package','Version','Architecture'],stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE,text=True,timeout=30)
            if proc.returncode:
                raise ValueError('dpkg_deb_control_unavailable')
            package=deb822(proc.stdout)
            pkg,arch=package.get('Package'),package.get('Architecture')
            if arch not in {target,'all'} or package.get('Version')!=case['package']['version']:
                raise ValueError('binary_version_or_architecture_mismatch')
            entry.update(package=pkg,architecture=arch)
            entry['elf_payload']=inspect_deb_payload(path,target,arch)
            if name.endswith('.deb') and not (pkg or '').endswith('-dbgsym'):
                if pkg in binary or pkg not in expected or expected[pkg]!=arch:
                    raise ValueError('unexpected_or_duplicate_binary_package')
                binary[pkg]=arch
                package_architectures.add(arch)
            elif not isinstance(pkg,str) or not pkg.endswith('-dbgsym') or pkg[:-7] not in expected:
                raise ValueError('unexpected_debug_package')
        entries.append(entry)
    actual={path.name for path in artifacts.iterdir() if path.name.endswith(('.deb','.ddeb'))}
    if actual!={name for name in names if name.endswith(('.deb','.ddeb'))}:
        raise ValueError('unlisted_binary_artifact')
    files_names={row.split()[-1] for row in fields['Files'].strip().splitlines() if len(row.split())==5}
    if files_names!=names or set(binary)!=set(expected) or package_architectures!=architectures:
        raise ValueError('missing_binary_package_or_changes_inventory_mismatch')
    if set(fields.get('Binary','').split())!=set(expected):
        raise ValueError('changes_binary_inventory_mismatch')
    return {'status':'success','exit_code':0,'target_arch':target,'binary_packages':sorted(binary),
            'changes_sha256':file_digest(changes[0]),'artifacts':entries}


def prepare_case(archive,case,root,*,archive_sha256=None):
    root=no_links(root)
    with exclusive(root.with_name(root.name+'.preparation.lock')):
        if root.exists():
            raise ValueError('workspace_already_exists')
        started=time.monotonic()
        try:
            result=_prepare_case(archive,case,root,archive_sha256=archive_sha256)
        except (Exception,KeyboardInterrupt) as exc:
            write_json(root/'output/preparation.json',{
                'schema_version':'formal-source-preparation.1','status':'preparation_failed',
                'case_id':case.get('case_id'),'reason':type(exc).__name__+':'+str(exc)[:300],
                'elapsed_seconds':round(time.monotonic()-started,3),'clock':'monotonic',
                'attempt_id':uuid.uuid4().hex})
            raise
        result.update(elapsed_seconds=round(time.monotonic()-started,3),clock='monotonic',
                      attempt_id=uuid.uuid4().hex,case_id=case.get('case_id'))
        write_json(root/'output/preparation.json',result)
        return result


def _prepare_case(archive,case,root,*,archive_sha256=None):
    archive,root=no_links(archive),no_links(root)
    ordinary(archive)
    if root.exists():
        raise ValueError('workspace_already_exists')
    case_id=case.get('case_id')
    if not isinstance(case_id,str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*',case_id):
        raise ValueError('invalid_case_id')
    base=f"{safe_relative(case['release']['dataset'])}/cases/{safe_relative(case['platform']['direction'])}/{case_id}/"
    paths=case['paths']
    for key in ('source_input','source_input_checksums','target_failure_log'):
        safe_relative(paths[key])
    archive_hash=file_digest(archive)
    expected_archive=archive_sha256 or case.get('integrity',{}).get('archive_sha256')
    if not isinstance(expected_archive,str) or not re.fullmatch(r'[a-f0-9]{64}',expected_archive):
        raise ValueError('trusted_archive_checksum_required')
    if expected_archive!=archive_hash:
        raise ValueError('archive_checksum_mismatch')
    with zipfile.ZipFile(archive) as zipped:
        names=zipped.namelist()
        if len(names)!=len(set(names)):
            raise ValueError('duplicate_zip_members')
        # Only this Case's read/extract paths become local paths. Unselected
        # members can legitimately contain Debian epoch ':' in their filenames.
        checksums=json.loads(zipped.read(base+paths['source_input_checksums']))
        if (checksums.get('case_id')!=case_id or checksums.get('algorithm')!='sha256' or
                checksums.get('source_input_dir')!=paths['source_input'] or
                checksums.get('aggregate_sha256')!=case['integrity']['source_input_aggregate_sha256']):
            raise ValueError('source_checksum_metadata_mismatch')
        entries=checksums.get('files')
        if not isinstance(entries,list) or not entries:
            raise ValueError('missing_source_checksum_entries')
        prefix=base+paths['source_input']+'/'
        actual={name[len(prefix):] for name in names if name.startswith(prefix) and not name.endswith('/')}
        listed=[entry.get('path') for entry in entries]
        if len(listed)!=len(set(listed)) or set(listed)!=actual:
            raise ValueError('source_inventory_mismatch')
        source=root/'input/source'
        source.mkdir(parents=True)
        (root/'output').mkdir()
        (root/'work/repo').mkdir(parents=True)
        total=0
        for entry in entries:
            name=entry['path']
            if len(safe_relative(name).parts)!=1:
                raise ValueError('unsafe_source_archive_name')
            member=zipped.getinfo(prefix+name)
            if stat.S_ISLNK(member.external_attr>>16) or type(entry.get('bytes')) is not int or entry['bytes']<0:
                raise ValueError('invalid_zip_source_entry')
            total+=entry['bytes']
            if total>MAX_SOURCE_BYTES or member.file_size!=entry['bytes']:
                raise ValueError('source_archive_size_mismatch_or_limit')
            data=zipped.read(member)
            if digest(data)!=entry['sha256']:
                raise ValueError('source_archive_checksum_mismatch')
            (source/name).write_bytes(data)
        log_name=base+paths['target_failure_log']
        if zipped.getinfo(log_name).file_size>256*1024*1024:
            raise ValueError('failure_log_too_large')
        log=zipped.read(log_name)
    write_json(root/'input/case.json',case)
    (root/'input/initial-build.log').write_bytes(log)
    dscs=list(source.glob('*.dsc'))
    if len(dscs)!=1:
        raise ValueError('expected_one_dsc')
    repo=root/'work/repo/input'
    proc=subprocess.run(['dpkg-source','-x','--',str(dscs[0]),str(repo)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=180)
    (root/'output/extraction.log').write_bytes(proc.stdout)
    if proc.returncode or not (repo/'debian').is_dir():
        raise ValueError('dpkg_source_extract_failed')
    source_state=tree_state(repo)
    for path in (root/'input').rglob('*'):
        if path.is_file():
            ordinary(path).chmod(0o444)
    result={'status':'prepared','workspace':str(root),'repo':str(root/'work/repo'),'archive_sha256':archive_hash,
            'source_tree_sha256':tree_digest(source_state),'source_input_aggregate_sha256':checksums['aggregate_sha256']}
    write_json(root/'output/preparation.json',result)
    return result


def source_roundtrip_equivalent(before,after):
    if before==after:return True
    # dpkg-source normalizes group-write permission under the extracting umask.
    # Real Linux reproduction: unchanged debian/rules 0755 became 0775. This
    # grants no content/executable/special-bit changes and is recorded explicitly.
    return (isinstance(before,dict) and isinstance(after,dict) and set(before)==set(after)=={'sha256','mode'} and
            before['sha256']==after['sha256'] and type(before['mode']) is int and type(after['mode']) is int and
            (before['mode']^after['mode'])==0o020)


def source_roundtrip(workspace,output,modified_paths,*,remaining=None):
    workspace,output=no_links(workspace),no_links(output)
    source=workspace/'work/repo/input'
    original=tree_state(source)
    if not isinstance(modified_paths,list) or any(not isinstance(path,str) or not path.startswith('input/') for path in modified_paths):
        raise ValueError('invalid_roundtrip_modified_paths')
    if not modified_paths:
        raise ValueError('no_net_source_change')
    for name in modified_paths:
        safe_relative(name)
        ordinary(workspace/'work/repo'/name)
    if output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError('roundtrip_output_overlaps_source')
    output.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='formal-source-') as temporary:
        temporary=Path(temporary)
        candidate=temporary/'candidate'
        shutil.copytree(source,candidate,symlinks=True)
        for orig in (workspace/'input/source').glob('*orig*.tar.*'):
            shutil.copy2(ordinary(orig),temporary/orig.name)
        format_path=candidate/'debian/source/format'
        if format_path.exists():
            source_format=ordinary(format_path).read_text(encoding='utf-8').strip()
        else:
            dscs=list((workspace/'input/source').glob('*.dsc'))
            if len(dscs)!=1:
                raise ValueError('missing_source_format')
            source_format=deb822(ordinary(dscs[0]).read_text(encoding='utf-8')).get('Format')
        built=subprocess.run(['dpkg-source',*(['--auto-commit'] if source_format=='3.0 (quilt)' else []),'-b','candidate'],
                             cwd=temporary,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=min(180,remaining()) if remaining else 180)
        (output/'repackage.log').write_bytes(built.stdout)
        dscs=list(temporary.glob('*.dsc'))
        if built.returncode or len(dscs)!=1:
            raise ValueError('source_repack_failed')
        extracted=subprocess.run(['dpkg-source','-x','--',dscs[0].name,'roundtrip'],cwd=temporary,
                                 stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=min(180,remaining()) if remaining else 180)
        (output/'source-roundtrip.log').write_bytes(extracted.stdout)
        if extracted.returncode:
            raise ValueError('source_reextract_failed')
        after=tree_state(temporary/'roundtrip')
        different=sorted(name for name in original.keys()|after.keys() if original.get(name)!=after.get(name))
        generated=[];permission_normalizations=[]
        for name in different:
            if source_roundtrip_equivalent(original.get(name),after.get(name)):
                permission_normalizations.append({'path':name,'before':original[name]['mode'],'after':after[name]['mode'],
                                                  'reason':'dpkg_source_group_write_normalization'})
            elif name.startswith('.pc/') or name.startswith('debian/patches/debian-changes') and name not in original:
                generated.append(name)
            elif name=='debian/patches/series' and 'input/'+name not in modified_paths:
                before_text=(source/name).read_text(encoding='utf-8') if name in original else ''
                after_text=(temporary/'roundtrip'/name).read_text(encoding='utf-8')
                appended=after_text[len(before_text):] if after_text.startswith(before_text) else ''
                if not appended.strip() or any(not line.strip().startswith('debian-changes') for line in appended.splitlines() if line.strip()):
                    raise ValueError('source_roundtrip_series_mismatch')
                generated.append(name)
            else:
                raise ValueError('source_roundtrip_bytes_or_modes_mismatch:'+name)
        for path in modified_paths:
            name=path[len('input/'):]
            if not source_roundtrip_equivalent(original.get(name),after.get(name)):
                raise ValueError('intended_patch_missing_from_source_package')
        packaged=output/'source-package'
        packaged.mkdir()
        package_parts={dscs[0].name:None}
        dsc_fields=deb822(ordinary(dscs[0]).read_text(encoding='utf-8'))
        for row in dsc_fields.get('Checksums-Sha256','').strip().splitlines():
            parts=row.split()
            if len(parts)!=3 or not re.fullmatch(r'[a-f0-9]{64}',parts[0]) or not parts[1].isdigit():
                raise ValueError('invalid_repacked_source_checksums')
            checksum,size,name=parts
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name) or name in package_parts:
                raise ValueError('invalid_repacked_source_part')
            package_parts[name]={'sha256':checksum,'bytes':int(size)}
        retained=[]
        for name,expected in sorted(package_parts.items()):
            part=ordinary(temporary/name)
            info={'name':name,'sha256':file_digest(part),'bytes':part.stat().st_size,'path':str(packaged/name)}
            if expected and (info['sha256']!=expected['sha256'] or info['bytes']!=expected['bytes']):
                raise ValueError('repacked_source_part_checksum_mismatch')
            shutil.copy2(part,packaged/name)
            if file_digest(packaged/name)!=info['sha256']:
                raise ValueError('retained_source_part_mismatch')
            retained.append(info)
        result={'status':'repacked','source_format':source_format,'dsc':dscs[0].name,'dsc_sha256':file_digest(dscs[0]),
                'source_tree_sha256':tree_digest(original),'roundtrip_tree_sha256':tree_digest(after),
                'modified_paths':modified_paths,'generated_quilt_metadata':generated,
                'permission_normalizations':permission_normalizations,
                'source_package_dir':str(packaged),'source_package_files':retained}
    if tree_state(source)!=original:
        raise ValueError('candidate_changed_during_roundtrip')
    write_json(output/'source-package-check.json',result)
    return result


def to_build_feedback(validation,output):
    """Read a host validation record into development feedback; launch/write nothing.

    Package control was audited by validate_target. Recheck retained bytes here so
    missing or changed evidence cannot become verified feedback after conversion.
    """
    if not isinstance(validation,dict):
        raise ValueError('validation_record_must_be_object')
    output=no_links(output)
    identities={key:validation.get(key) for key in ('candidate_sha256','environment_sha256')}
    if any(not isinstance(value,str) or not re.fullmatch(r'[a-f0-9]{64}',value) for value in identities.values()):
        raise ValueError('feedback_requires_candidate_and_environment_hashes')
    profile=validation.get('profile')
    package_target=profile.get('architecture') if isinstance(profile,dict) else None
    target={'amd64':'x86_64','arm64':'aarch64','riscv64':'riscv64'}.get(package_target)
    if target is None:
        raise ValueError('feedback_requires_supported_target_profile')
    status={'success':'succeeded','build_failed':'failed','environment_error':'environment_error',
            'cancelled':'cancelled'}.get(validation.get('status'),'unverified')
    exit_code=validation.get('exit_code')
    if exit_code is not None and type(exit_code) is not int:
        exit_code=None
        status='unverified'
    if status=='failed' and exit_code in (None,0):
        status='unverified'
    reasons={'succeeded':'Target build completed and package artifacts were audited.',
             'failed':'Target build exited unsuccessfully.',
             'environment_error':'Target build environment did not complete validation.',
             'cancelled':'Target build was cancelled.',
             'unverified':'Target build evidence is unverified.'}
    reason=validation.get('reason')
    reason=reason[:3500] if isinstance(reason,str) and reason.strip() else reasons[status]
    log_path,log_sha256,summary=None,None,'Target build log evidence is unavailable.'
    try:
        log=ordinary(output/'target-build.log')
        actual_log_hash=file_digest(log)
        expected_log_hash=validation.get('build_log_sha256')
        if expected_log_hash is not None and expected_log_hash!=actual_log_hash:
            raise ValueError('feedback_log_checksum_mismatch')
        with log.open('rb') as stream:
            stream.seek(max(0,log.stat().st_size-16384))
            tail=stream.read(16384).decode('utf-8',errors='replace')
        summary='\n'.join(tail.splitlines()[-40:])[-4000:].strip() or 'Target build log is empty.'
        log_path,log_sha256=str(log),actual_log_hash
    except (OSError,ValueError):
        pass
    artifacts=[]
    if status=='succeeded':
        build=validation.get('build')
        try:
            if (validation.get('verification_status')!='verified' or exit_code!=0 or log_sha256 is None
                    or validation.get('build_log_sha256')!=log_sha256 or not isinstance(build,dict)
                    or build.get('status')!='success' or build.get('exit_code')!=0
                    or build.get('target_arch')!=package_target or not isinstance(build.get('artifacts'),list)):
                raise ValueError('feedback_missing_audited_build_evidence')
            seen=set()
            for entry in build['artifacts']:
                if not isinstance(entry,dict) or not isinstance(entry.get('name'),str):
                    raise ValueError('feedback_invalid_artifact_record')
                name=entry['name']
                if not name.endswith('.deb'):
                    continue
                if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name) or name in seen
                        or entry.get('architecture') not in {package_target,'all'}
                        or type(entry.get('bytes')) is not int or entry['bytes']<=0
                        or not isinstance(entry.get('sha256'),str) or not re.fullmatch(r'[a-f0-9]{64}',entry['sha256'])):
                    raise ValueError('feedback_invalid_binary_artifact')
                path=ordinary(output/'artifacts'/name)
                if path.stat().st_size!=entry['bytes'] or file_digest(path)!=entry['sha256']:
                    raise ValueError('feedback_artifact_bytes_changed')
                with path.open('rb') as stream:
                    if stream.read(8)!=b'!<arch>\n':
                        raise ValueError('feedback_artifact_package_format_mismatch')
                seen.add(name)
                artifacts.append({'path':str(path),'size':entry['bytes'],'sha256':entry['sha256'],'kind':'deb',
                                  'target_arch':target,'package_architecture':entry['architecture'],
                                  'package':entry.get('package')})
            if not artifacts or len(artifacts)>100:
                raise ValueError('feedback_requires_bounded_binary_artifacts')
        except (OSError,ValueError,KeyError,TypeError):
            status,artifacts='unverified',[]
            reason='Target build evidence is missing, invalid, or changed.'
    feedback={'schema_version':'build-feedback.1','status':status,**identities,'target_arch':target,
              'exit_code':exit_code,'exit_reason':reason,'log_path':log_path,'log_sha256':log_sha256,
              'log_summary':summary,'artifacts':artifacts,
              'verification_status':'verified' if status=='succeeded' and artifacts else 'unverified'}
    if isinstance(validation.get('validation_environment_sha256'),str):
        feedback['validation_environment_sha256']=validation['validation_environment_sha256']
    return feedback


def validate_target(source_dir,case,output,meter,candidate_sha256,environment_sha256,kind='candidate',timeout=1800,*,environment=None,diagnostics=False,configuration=None,resource_observation=False,historical_toolchain_manifest=None,preparation_timeout=1800,build_environment=None,session_timeout=None):
    """Explicitly launch one counted full target build, then audit its evidence."""
    source,output=no_links(source_dir),no_links(output)
    if output.exists() or output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError('build_output_requires_new_external_directory')
    for value in (candidate_sha256,environment_sha256):
        if not isinstance(value,str) or not re.fullmatch(r'[a-f0-9]{64}',value):
            raise ValueError('missing_candidate_or_environment_hash')
    profile=build_profile(case)
    prepared=_host_module('build_environment').BuildEnvironment.from_dict(build_environment,case) if build_environment is not None else None
    if prepared and prepared.timeout_seconds is not None:timeout=min(timeout,prepared.timeout_seconds)
    if type(diagnostics) is not bool or type(resource_observation) is not bool:
        raise ValueError('invalid_diagnostics_option')
    if session_timeout is not None and (type(session_timeout) not in (int,float) or not 0<session_timeout<float('inf')):
        raise ValueError('invalid_session_timeout')
    process_timeout=min(preparation_timeout+timeout+120,session_timeout) if session_timeout is not None else preparation_timeout+timeout+120
    bundle=load_historical_toolchain(historical_toolchain_manifest) if historical_toolchain_manifest is not None else None
    configuration=configuration_with_toolchain(configuration,bundle,profile['architecture'])
    source_inventory=tree_state(source)
    actual_candidate=tree_digest({'input/'+name:info for name,info in source_inventory.items()})
    if actual_candidate!=candidate_sha256:
        raise ValueError('candidate_hash_does_not_match_actual_source')
    if not isinstance(environment,dict):
        raise ValueError('formal_environment_profile_required')
    actual_environment=digest((json.dumps(environment,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode())
    target=_host_module('build_environment').architecture_profile(environment.get('target_arch'))['debian']
    if actual_environment!=environment_sha256 or target!=profile['architecture']:
        raise ValueError('formal_environment_hash_or_target_mismatch')
    container='bb-formal-'+uuid.uuid4().hex
    output.mkdir(parents=True)
    artifacts=output/'artifacts'
    artifacts.mkdir()
    staged=stage_historical_toolchain(bundle,output/'historical-toolchain') if bundle else None
    command=docker_command(source,artifacts,case,container,timeout,configuration=configuration,preparation_timeout=preparation_timeout,
                           build_environment=build_environment,
                           **({'historical_toolchain_manifest':staged['manifest_path']} if staged else {}))
    prepared=_host_module('build_environment').BuildEnvironment.from_dict(build_environment,case) if build_environment is not None else None
    attempt_id=meter.reserve(kind,json.dumps({'case_id':case.get('case_id'),'candidate_sha256':candidate_sha256,
                                             'environment_sha256':environment_sha256},sort_keys=True))
    meter.start(attempt_id)
    result={'schema_version':'formal-target-validation.1','case_id':case.get('case_id'),'attempt_id':attempt_id,
            'source_dir':str(source),
            'candidate_sha256':candidate_sha256,'environment_sha256':environment_sha256,'source_tree_sha256':tree_digest(source_inventory),
            'profile':profile,'container':container,'timeout_seconds':timeout,'preparation_timeout_seconds':preparation_timeout,'command':command,
            'execution_script_sha256':digest(command[-1].encode()),'dependency_cache':'disabled_unlocked_dependencies',
            'build_configuration':configuration,'build_configuration_sha256':tree_digest(configuration),
            'status':'environment_error','verification_status':'unverified'}
    if bundle:
        result['historical_toolchain']={'manifest':bundle['manifest'],'input_manifest':bundle['manifest_path'],
                                        'staged_directory':staged['directory']}
    if prepared:
        result.update(dependency_cache='pinned_offline_prepared_image',build_environment=build_environment)
    write_json(output/'launch.json',result)
    started,executable_missing,cleanup_ok=time.monotonic(),False,False
    log=output/'target-build.log'
    try:
        with log.open('wb') as stream:
            launched=(run_observed_command(command,stream,process_timeout,container,output/'resources.json') if resource_observation
                else subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,timeout=process_timeout))
        inspected=subprocess.run(['docker','inspect',container],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=30)
        if inspected.returncode:
            raise ValueError('docker_container_state_unavailable')
        container_state=json.loads(inspected.stdout)[0]
        host=container_state.get('HostConfig',{})
        result['actual_resources']={k:host.get(k) for k in ('NanoCpus','CpuQuota','CpuPeriod','CpusetCpus','Memory','PidsLimit')}
        if (host.get('NanoCpus')!=int(Decimal(configuration['cpus'])*1000000000)
                or host.get('CpusetCpus')!=(configuration['cpuset_cpus'] or '')
                or host.get('Memory')!=4294967296 or host.get('PidsLimit')!=1024):
            raise ValueError('actual_build_resources_mismatch')
        state=container_state['State']
        result.update(exit_code=state['ExitCode'],image_sha256=container_state['Image'],oom_killed=state.get('OOMKilled',False))
        if prepared and container_state['Image']!=prepared.image:raise ValueError('prepared_image_identity_mismatch')
        if resource_observation:
            result['resource_observation_sha256']=file_digest(output/'resources.json') if (output/'resources.json').exists() else None
        if state.get('Status')!='exited' or launched.returncode!=state['ExitCode'] or type(state['ExitCode']) is not int:
            raise ValueError('docker_exit_evidence_mismatch')
        image_command=['docker','image','inspect','--platform',profile['platform'],container_state['Image']]
        result['image_inspection']={'command':image_command,'platform':profile['platform'],'reference':container_state['Image']}
        image=subprocess.run(image_command,stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE,text=True,timeout=30)
        image_state=json.loads(image.stdout)[0] if image.returncode==0 else {}
        result['image']={key:image_state.get(key) for key in ('Id','Os','Architecture','RepoDigests')}
        if image_state.get('Architecture')!=profile['architecture'] or image_state.get('Os')!='linux':
            raise ValueError('target_image_architecture_mismatch')
        phase=ordinary(artifacts/'phase').read_text().strip() if (artifacts/'phase').exists() else 'starting'
        result['phase']=phase
        toolchain_names=('installed-packages.txt','gcc-version.txt','dpkg-version.txt','kernel-architecture.txt',
                         'python-version.txt','dpkg-deb-version.txt','preflight-status')
        if all((artifacts/name).exists() for name in (*toolchain_names,'target-architecture.txt')):
            if bundle:
                toolchain_names+=audit_historical_toolchain(artifacts,bundle['manifest'])
            if ordinary(artifacts/'target-architecture.txt').read_text().strip()!=profile['architecture']:
                raise ValueError('target_toolchain_architecture_mismatch')
            if ordinary(artifacts/'preflight-status').read_text().strip()!='passed':
                raise ValueError('target_environment_preflight_failed')
            result['toolchain']={name:file_digest(ordinary(artifacts/name)) for name in toolchain_names}
            result['validation_environment_sha256']=tree_digest({'profile':profile,'image':result['image'],'toolchain':result['toolchain'],
                                                                'build_configuration':configuration,'execution_script_sha256':result['execution_script_sha256']})
        if state['ExitCode']!=0:
            environment=state['ExitCode'] in {124,137} or phase in {'starting','repositories','dependencies','copy','historical_toolchain','preflight'}
            result.update(status='environment_error' if environment else 'build_failed',reason='target_build_exit_'+str(state['ExitCode']))
        else:
            if ordinary(artifacts/'target-architecture.txt').read_text().strip()!=profile['architecture']:
                raise ValueError('target_toolchain_architecture_mismatch')
            result['build']=audit_artifacts(artifacts,case,source,exit_code=0)
            if 'validation_environment_sha256' not in result:
                raise ValueError('target_toolchain_evidence_missing')
            if tree_state(source)!=source_inventory:
                raise ValueError('source_changed_during_target_build')
            result.update(status='success',verification_status='verified')
    except FileNotFoundError as exc:
        executable_missing=str(getattr(exc,'filename',''))=='docker'
        result.update(status='invalid_artifacts' if result.get('exit_code')==0 else 'environment_error',
                      reason='required_host_command_or_evidence_missing')
    except subprocess.TimeoutExpired:
        result.update(status='environment_error',reason='target_build_timeout')
    except KeyboardInterrupt:
        result.update(status='cancelled',reason='target_build_cancelled')
        raise
    except (ValueError,KeyError,IndexError,TypeError,OSError) as exc:
        result.update(status='invalid_artifacts' if result.get('exit_code')==0 else 'environment_error',
                      reason=type(exc).__name__+':'+str(exc)[:300])
    finally:
        if diagnostics:
            try:
                result['diagnostics']=capture_test_diagnostics(container,output/'test-diagnostics')
            except (OSError,ValueError,subprocess.SubprocessError):
                result['diagnostics']={'status':'collection_failed'}
        try:
            removed=subprocess.run(['docker','rm','-f',container],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
            cleanup_ok=removed.returncode==0
        except (OSError,subprocess.SubprocessError):
            cleanup_ok=executable_missing
        result['phase_timings']=phase_timings(artifacts)
        result.update(cleanup_confirmed=cleanup_ok,elapsed_seconds=round(time.monotonic()-started,3),
                      build_log_sha256=file_digest(log) if log.exists() else None)
        meter.finish(attempt_id,result['status'],release=cleanup_ok)
        write_json(output/'validation.json',result)
        write_json(output/'build-feedback.json',to_build_feedback(result,output))
    return result
