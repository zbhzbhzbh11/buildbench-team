"""External development builder. Executes current candidate, never writes repairs."""
import hashlib,json,pathlib,re,subprocess,time,tempfile
from email.parser import Parser
from .source import save,sha,clean_replay,inventory
SERIES={'focal':'20.04','jammy':'22.04','kinetic':'22.10','mantic':'23.10','noble':'24.04','oracular':'24.10','plucky':'25.04','questing':'25.10','resolute':'26.04'}
CACHES={'cysignals':'bb-cysignals-buildcache:temp','libbpp-raa':'bb-libbpp-jammy-buildcache:temp','libbpp-core':'bb-libbpp-jammy-buildcache:temp','libbpp-seq':'bb-libbpp-jammy-buildcache:temp','libbpp-popgen':'bb-libbpp-jammy-buildcache:temp','r-cran-digest':'bb-r-digest-aptstate:temp'}
SCRIPT=r'''set -eu
printf dependencies > /results/phase
opts='-o Acquire::https::CaInfo=/host-ca.crt -o Acquire::Retries=2'
mkdir -p /build
build_dir=$(mktemp -d /build/evident.XXXXXXXX)
chmod 755 "$build_dir"
mkdir "$build_dir/repo"
cp -a /source/. "$build_dir/repo/"
diff -qr --no-dereference /source "$build_dir/repo"
printf '%s\n' "$build_dir" > /results/build-directory.txt
cd "$build_dir/repo"
test "$(dpkg --print-architecture)" = "$BB_EXPECTED_ARCH"
if ! dpkg-checkbuilddeps; then
  find /etc/apt -maxdepth 2 -type f \( -name '*.sources' -o -name '*.list' \) -exec sed -i 's@http://@https://@g' {} +
  if ! apt-get $opts update; then
    rm -f /etc/apt/sources.list.d/ubuntu.sources
    printf 'deb https://old-releases.ubuntu.com/ubuntu/ %s main universe multiverse restricted\ndeb https://old-releases.ubuntu.com/ubuntu/ %s-updates main universe multiverse restricted\n' "$BB_SERIES" "$BB_SERIES" > /etc/apt/sources.list
    apt-get $opts update || exit 11
  fi
  apt-get $opts install -y --no-install-recommends build-essential dpkg-dev devscripts equivs fakeroot ca-certificates || exit 12
  mk-build-deps --install --remove --tool "apt-get $opts -y --no-install-recommends" debian/control || exit 12
  dpkg-checkbuilddeps || exit 13
fi
test "$(dpkg-parsechangelog -SSource)" = "$BB_EXPECTED_SOURCE"
test "$(dpkg-parsechangelog -SVersion)" = "$BB_EXPECTED_VERSION"
dpkg-query -W > /results/installed-packages.txt
printf build > /results/phase
DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -b -uc -us
printf artifacts > /results/phase
for file in "$build_dir"/*.changes "$build_dir"/*.deb "$build_dir"/*.ddeb "$build_dir"/*.buildinfo; do
  if [ -f "$file" ]; then cp "$file" /results/; fi
done
'''
def candidate_digest(root):
    # Match the Agent's candidate inventory, which ignores Python runtime caches.
    files={k:v for k,v in inventory(root).items() if '__pycache__' not in pathlib.PurePosixPath(k).parts}
    return hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()

def verify_orig_only_source_refs(out,dsc,source_audit,refs,repo,evidence_path):
    """dpkg-genchanges -si/-sd may omit orig archives, never Debian changes."""
    from .locked_builder import attest_source,tree_manifest
    from .environment_alignment import file_identity,write_once
    omitted=[ref['name'] for ref in source_audit['source_files'] if ref['name'] not in refs]
    if any(ref['name'] in refs and refs[ref['name']]!=ref['sha256'] for ref in source_audit['source_files']):
        raise ValueError('source_package_changes_mismatch')
    if not omitted:return
    if any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*\.orig(?:-[A-Za-z0-9.+_-]+)?\.tar\.(?:gz|bz2|xz|lzma|zst)',name) for name in omitted):
        raise ValueError('source_package_changes_mismatch')
    text=dsc.read_text()
    if text.startswith('-----BEGIN PGP SIGNED MESSAGE-----'):
        text=text.split('\n\n',1)[1].split('\n-----BEGIN PGP SIGNATURE-----',1)[0]
        text='\n'.join(line[2:] if line.startswith('- ') else line for line in text.splitlines())
    format_file=repo/'debian/source/format';expected_format=format_file.read_text().strip() if format_file.exists() else '1.0'
    if Parser().parsestr(text).get('Format')!=expected_format:raise ValueError('source_package_format_mismatch')
    expected=tree_manifest(repo)
    with tempfile.TemporaryDirectory(prefix='bb-source-equivalence-') as directory:
        observed=attest_source(dsc,pathlib.Path(directory)/'source')['tree']
    same=observed==expected
    before={entry['path']:entry for entry in expected['entries']};after={entry['path']:entry for entry in observed['entries']}
    proof={'schema_version':'buildbench.orig-source-changes-proof.v1','policy_source':'https://manpages.debian.org/trixie/dpkg-dev/dpkg-genchanges.1.en.html',
           'basis':'orig archives may be omitted by dpkg-genchanges -si/-sd; every byte still verified by DSC plus exact full-tree equality',
           'backend_dsc':file_identity(dsc),'source_attachments':[file_identity(out/ref['name']) for ref in source_audit['source_files']],
           'dsc_only_attachments':sorted(omitted),'source_identity':source_audit['identity'],'source_format':expected_format,
           'submitted_tree_sha256':expected['sha256'],'backend_tree_sha256':observed['sha256'],'same_full_tree':same,
           'differences':[{'path':name,'submitted':before.get(name),'backend':after.get(name)} for name in sorted(set(before)|set(after)) if before.get(name)!=after.get(name)]}
    if evidence_path is not None:write_once(evidence_path,proof)
    if not same:raise ValueError('source_package_tree_mismatch')


def verify_artifacts(out,case,arch,repo,*,source_evidence_path=None):
    changes=sorted(out.glob('*.changes'))
    if len(changes)!=1:raise ValueError('expected_one_changes')
    fields=Parser().parsestr(changes[0].read_text())
    source=case['package']['name'];version=case['package']['version']
    source_field=fields.get('Source','').split()
    architectures=set(fields.get('Architecture','').split())
    if not source_field or source_field[0]!=source or fields.get('Version')!=version or not architectures or not architectures<={arch,'all','source'} or not architectures&{arch,'all'}:
        raise ValueError('changes_identity_mismatch')
    declared=set(re.findall(r'^Package:\s*(\S+)\s*$',(repo/'debian/control').read_text(),re.M))
    listed=set(fields.get('Binary','').replace(',',' ').split());refs={}
    for line in fields.get('Checksums-Sha256','').splitlines():
        if not line.strip():continue
        parts=line.split()
        if len(parts)!=3:raise ValueError('invalid_changes_checksum')
        digest,size,name=parts
        if not re.fullmatch(r'[a-fA-F0-9]{64}',digest) or not size.isdigit() or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+_~-]*',name) or name in refs:
            raise ValueError('invalid_changes_checksum')
        p=out/name
        if p.is_symlink() or not p.is_file() or p.stat().st_size!=int(size) or sha(p)!=digest.lower():
            raise ValueError('changes_checksum_mismatch')
        refs[name]=digest.lower()
    if 'source' in architectures:
        from .locked_builder import verify_dsc
        dscs=list(out.glob('*.dsc'))
        if len(dscs)!=1 or dscs[0].name not in refs:raise ValueError('source_package_missing')
        source_audit=verify_dsc(dscs[0])
        if source_audit['identity']!={'Source':source,'Version':version}:raise ValueError('source_package_identity_mismatch')
        verify_orig_only_source_refs(out,dscs[0],source_audit,refs,repo,source_evidence_path)
    packages=sorted([*out.glob('*.deb'),*out.glob('*.ddeb')])
    if not packages or not refs:raise ValueError('missing_verified_artifacts')
    artifacts=[]
    for p in packages:
        if p.name not in refs:raise ValueError('unreferenced_binary_artifact')
        data=subprocess.run(['dpkg-deb','--field',str(p)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
        meta=Parser().parsestr(data.stdout.decode('utf-8'))
        package=meta.get('Package','');binary_source=meta.get('Source',package).split()
        source_version=re.search(r'\(([^)]+)\)',meta.get('Source',''))
        allowed=package in declared or (package.endswith('-dbgsym') and package[:-7] in declared)
        listed_package=package in listed or (package.endswith('-dbgsym') and package[:-7] in listed)
        if (not binary_source or binary_source[0]!=source or meta.get('Version')!=version or
            (source_version and source_version[1]!=version) or meta.get('Architecture') not in architectures or
            meta.get('Architecture') not in (arch,'all') or not allowed or not listed_package):
            raise ValueError('binary_identity_mismatch')
        identity={'Package':package,'Source':source,'Version':version,'Architecture':meta['Architecture']}
        artifacts.append({'name':p.name,'sha256':refs[p.name],'bytes':p.stat().st_size,'identity':identity})
    return artifacts

class Builder:
    def __init__(self,workspace,case,run,timeout=3600):self.workspace=workspace;self.case=case;self.run=run;self.timeout=timeout;self.attempt=0
    def __call__(self,candidate):
        self.attempt+=1;out=self.workspace/'output'/('build-%02d'%self.attempt);out.mkdir()
        replay=clean_replay(self.workspace,out/'clean-replay')
        if candidate_digest(out/'clean-replay/replay')!=candidate:raise ValueError('build_candidate_hash_mismatch')
        platform=self.case['platform'];arch={'x86_64':'amd64','aarch64':'arm64'}[platform['target_arch']]
        image=CACHES.get(self.case['package']['name'],'ubuntu:'+SERIES[platform['series']])
        inspect=subprocess.run(['docker','image','inspect',image],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        identity=None
        if inspect.returncode==0:
            info=json.loads(inspect.stdout)[0]
            if info['Architecture']!=arch:image='ubuntu:'+SERIES[platform['series']]
            else:identity=info['Id'];image=identity
        name='bb-evident-'+hashlib.sha256((str(self.workspace)+str(self.attempt)).encode()).hexdigest()[:20]
        cmd=['docker','run','--rm','--name',name,'--platform','linux/'+arch,'--cpus','2','--memory','4g','--pids-limit','1024',
            '-e','DEBIAN_FRONTEND=noninteractive','-e','BB_SERIES='+platform['series'],
            '-e','BB_EXPECTED_SOURCE='+self.case['package']['name'],'-e','BB_EXPECTED_VERSION='+self.case['package']['version'],
            '-e','BB_EXPECTED_ARCH='+arch,
            '-v','/etc/ssl/certs/ca-certificates.crt:/host-ca.crt:ro','-v',str(out/'clean-replay/replay')+':/source:ro',
            '-v',str(out)+':/results',image,'timeout',str(self.timeout),'sh','-c',SCRIPT]
        save(out/'launch.json',{'command':cmd,'candidate_hash':candidate,'image':image,'official_environment':False})
        start=time.monotonic();status='environment_error';code=None;artifacts=[];verification_error=None
        try:
            with (out/'build.log').open('wb') as f:proc=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=self.timeout+120)
            code=proc.returncode;phase=(out/'phase').read_text() if (out/'phase').is_file() else 'starting'
            if code==124:status='timeout'
            elif code:status='build_failed' if phase=='build' else 'environment_error'
            else:
                try:
                    artifacts=verify_artifacts(out,self.case,arch,out/'clean-replay/replay');status='success'
                except (ValueError,OSError,subprocess.CalledProcessError) as exc:
                    verification_error=str(exc)[:300]
        except subprocess.TimeoutExpired:
            subprocess.run(['docker','kill',name],stdout=subprocess.PIPE,stderr=subprocess.STDOUT);status='timeout'
        feedback={'candidate_hash':candidate,'validator':'local_docker_apt_development','status':status,'exit_code':code,
                  'log_path':str(out/'build.log'),'artifacts':artifacts,'image':image,'elapsed_seconds':round(time.monotonic()-start,3),'official_environment':False,
                  'verification_error':verification_error}
        save(out/'feedback.json',feedback)
        meter_path=self.run/'build-meter.json';meter=json.loads(meter_path.read_text()) if meter_path.exists() else {'attempts':[]}
        meter['attempts'].append({'case_id':self.case['case_id'],'candidate_hash':candidate,'feedback':str(out/'feedback.json'),'status':status});save(meter_path,meter)
        print('build',self.case['case_id'],self.attempt,status,feedback['elapsed_seconds'],flush=True)
        return feedback
