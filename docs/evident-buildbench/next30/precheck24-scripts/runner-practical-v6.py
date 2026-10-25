import pathlib,json,hashlib,sys,shutil,subprocess,time,datetime,os,concurrent.futures,re
W=pathlib.Path('/mnt/d/竞赛/build-bench');G=W/'buildbench-team';sys.path.insert(0,str(G));R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());D=G/'docs/evident-buildbench/next30'
from tools.evident_eval.locked_builder import tree_manifest,verify_dsc,verify_materials,runtime_code_identity,backend_status
from tools.evident_eval.validator import verify_artifacts
def read(p):return json.loads(pathlib.Path(p).read_text(encoding='utf-8-sig'))
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
def identity(p):p=pathlib.Path(p);return dict(path=str(p),sha256=sha(p),bytes=p.stat().st_size)
def save(p,o):pathlib.Path(p).write_text(json.dumps(o,ensure_ascii=False,indent=2)+'\n')
def utc():return datetime.datetime.now(datetime.timezone.utc).isoformat()
IMAGE='sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641'
TEMPLATES={'noble':W/'测试结果/evident-next30-20261016T091107Z/digest-comparison-current-noble-arm64-buildconfig','jammy':pathlib.Path('/home/han/buildbench-alignment-cache/development-v1/cases/launchpad-jammy-arm64-amd64-libbpp-core-13069fd09280/config/ubuntu-jammy-proposed-amd64-buildconfig')}
OBSERVER=r'''import pathlib,subprocess,json,hashlib,time
roots=[p for p in pathlib.Path('/tmp').glob('build-case-root-*') if (p/'usr/bin/dpkg-query').exists()]
result={'at_epoch':time.time(),'roots':[]}
script='''+repr('''set +e
printf '\\n=== ARCH ===\\n'; dpkg --print-architecture; uname -a
printf '\\n=== INSTALLED ===\\n'; dpkg-query -W -f='${Package}\\t${Version}\\t${Architecture}\\t${db:Status-Status}\\n'
printf '\\n=== TOOLS ===\\n'; for c in gcc g++ go ocamlc ocamlobjinfo dpkg-buildflags; do if command -v "$c" >/dev/null; then command -v "$c"; readlink -f "$(command -v "$c")"; case "$c" in go) "$c" version;; ocamlc) "$c" -version;; ocamlobjinfo) :;; dpkg-buildflags) "$c";; *) "$c" --version | head -2;; esac; sha256sum "$(readlink -f "$(command -v "$c")")"; fi; done
printf '\\n=== QTLS ===\\n'; dpkg-query -W '*qtls*'; find /usr/share/gocode/src/github.com/marten-seemann -maxdepth 2 -type f 2>/dev/null | head -12
printf '\\n=== OCAML OBJECTS ===\\n'; find /usr/lib/ocaml/jane-street-headers -maxdepth 1 -type f -exec sha256sum '{}' ';' 2>/dev/null
printf '\\n=== CPU ===\\n'; head -32 /proc/cpuinfo; cat /proc/self/limits
printf '\\n=== CGROUP ===\\n'; for f in /sys/fs/cgroup/cpu.max /sys/fs/cgroup/memory.max /sys/fs/cgroup/pids.max; do cat "$f" 2>/dev/null; done
''')+r'''
for root in roots:
 q=subprocess.run(['chroot',str(root),'/bin/sh','-c',script],capture_output=True,text=True,timeout=25)
 result['roots'].append({'path':str(root),'exit_code':q.returncode,'stdout':q.stdout,'stderr':q.stderr})
print(json.dumps(result))
'''

def run(item,revision):
 assert runtime_code_identity()==read(R/'scope-freeze.json')['strict_modules'];key=item['id'];out=N/'runs'/(key+'-'+revision);out.mkdir(parents=True);mirror=R/(key+'-'+revision);mirror.mkdir();start=time.monotonic();started=utc();contract=read(item['official_contract']['path']);case=out/'case';case.mkdir();rawmanifest=pathlib.Path(item['manifest']['path']);assert sha(rawmanifest)==item['manifest']['sha256'];manifest=read(rawmanifest);manifest['build']['timeout_seconds']=14400
 assert sha(item['official_contract']['path'])==item['official_contract']['sha256'];source=read(N/'candidates'/key/'attestation/source-identity.json');assert tree_manifest(N/'candidates'/key/'attestation/tree')==source['tree'];shutil.copytree(N/'candidates'/key/'attestation/input',case/'input');assert verify_dsc(next((case/'input').glob('*.dsc')))['dsc']['sha256']==source['dsc']['sha256']
 series=contract['original_platform']['series'];deps=read(item['verified_dependencies']['path']);available={d['package'] for d in deps};deltas=[]
 if item.get('exact_buildconfig'):
  exact=item['exact_buildconfig'];base=pathlib.Path(exact['path']);assert sha(base)==exact['sha256']==contract['checksums']['buildconfig'];cfg=base.read_bytes()
 else:
  modern=series in ['noble','oracular','plucky','questing','resolute'];base=TEMPLATES['noble' if modern else 'jammy'];cfg=base.read_bytes();originalseries='noble' if modern else 'jammy';originalversion='2404' if modern else '2204';versions={'focal':'2004','jammy':'2204','kinetic':'2210','mantic':'2310','noble':'2404','oracular':'2410','plucky':'2504','questing':'2510','resolute':'2604'}
  cfg=cfg.replace(('%ubuntu_version '+originalversion).encode(),('%ubuntu_version '+versions[series]).encode()).replace(('%ubuntu_codename '+originalseries).encode(),('%ubuntu_codename '+series).encode())
  if series!=originalseries:deltas.append('Borrowed '+originalseries+' template distribution macros changed to '+series+'; official exact buildconfig unavailable.')
  lines=[]
  for line in cfg.decode().splitlines():
   if line.startswith(('Preinstall:','Required:','VMinstall:')):
    label,raw=line.split(':',1);tokens=raw.split();missing=[t for t in tokens if t not in available]
    if missing:
     deltas.append('Remove borrowed-template-only '+label+' requirements absent from published closure: '+', '.join(missing)+'. Exact closure, DSC Build-Depends and candidate are unchanged.');tokens=[t for t in tokens if t in available]
    if tokens:lines.append(label+': '+' '.join(tokens))
   else:lines.append(line)
  cfg=('\n'.join(lines)+'\n').encode()
 if not item.get('exact_buildconfig') and 'x11-common' in available:
  assert 'init-system-helpers' in available,'Missing provider of x11-common postinst update-rc.d'
  preinstalled={token for line in cfg.decode().splitlines() if line.startswith('Preinstall:') for token in line.split()[1:]}
  if 'init-system-helpers' not in preinstalled:
   assert cfg.count(b'\nMacros:')==1;cfg=cfg.replace(b'\nMacros:',b'\nPreinstall: init-system-helpers\n\nMacros:');deltas.append('Preinstall exact locked init-system-helpers before x11-common postinst calls update-rc.d. Repair borrowed bootstrap ordering; no package or test is removed.')
 if not item.get('exact_buildconfig') and {'libncurses-dev','libncurses5-dev'} <= available:
  prefs={token for line in cfg.decode().splitlines() if line.startswith('Prefer:') for token in line.split()[1:]}
  if 'libncurses5-dev' not in prefs:
   assert cfg.count(b'\nMacros:')==1;cfg=cfg.replace(b'\nMacros:',b'\nPrefer: libncurses5-dev\n\nMacros:');deltas.append('Prefer exact libncurses5-dev when libncurses-dev also provides that virtual name. The selected transitional package requires libncurses-dev, retaining both locked versions as seen unpacked/configured in the archived official pyml log. No dependency is removed or upgraded.')
 if not item.get('exact_buildconfig') and 'libsub-override-perl' not in available:
  lines=[];removed=False
  for line in cfg.decode().splitlines():
   if line.startswith('Support:') and 'libsub-override-perl' in line.split()[1:]:
    line='Support: '+' '.join(t for t in line.split()[1:] if t!='libsub-override-perl');removed=True
   lines.append(line)
  if removed:cfg=('\n'.join(lines)+'\n').encode();deltas.append('Remove stale borrowed Support libsub-override-perl: absent from exact published closure and not a dependency of its newer libfile-stripnondeterminism-perl. Source Build-Depends, all payloads and tests remain unchanged.')
 if not item.get('exact_buildconfig') and 'bash-completion' not in available:
  lines=[];removed=False
  for line in cfg.decode().splitlines():
   if line.startswith('Support:') and 'bash-completion' in line.split()[1:]:
    tokens=[t for t in line.split()[1:] if t!='bash-completion'];removed=True
    if not tokens:continue
    line='Support: '+' '.join(tokens)
   lines.append(line)
  if removed:cfg=('\n'.join(lines)+'\n').encode();deltas.append('Remove extra borrowed Support bash-completion where absent from published closure. DSC and all locked strong dependencies do not require it; source, payloads and test commands unchanged.')
 if not item.get('exact_buildconfig') and {'libjpeg-dev','libjpeg8-dev','libjpeg-turbo8-dev'} <= available:
  prefs={token for line in cfg.decode().splitlines() if line.startswith('Prefer:') for token in line.split()[1:]}
  if 'libjpeg-dev' not in prefs:
   assert cfg.count(b'\nMacros:')==1;cfg=cfg.replace(b'\nMacros:',b'\nPrefer: libjpeg-dev\n\nMacros:');deltas.append('Prefer real libjpeg-dev when libjpeg-turbo8-dev also provides its virtual name. Real libjpeg-dev requires libjpeg8-dev then libjpeg-turbo8-dev; keep all exact locked payloads. Official installed-set evidence for this fragment is unavailable, so this is an explicit substitute resolution choice, not a claim of official installation equality.')
 if series in ['focal','jammy','kinetic','mantic']:
  previous=cfg;cfg=cfg.replace(b'buildengine: debootstrap',b'buildengine: dsc')
  if cfg!=previous:deltas.append('Explicit OBS supported direct dsc initialization for legacy distribution; source, locked closure and tests unchanged. Not official preparation-path equivalence.')
 configpath=case/manifest['build']['buildconfig'];configpath.parent.mkdir(parents=True);configpath.write_bytes(cfg);lock=case/manifest['build']['dependency_lock'];assert sha(item['dependency_lock']['path'])==item['dependency_lock']['sha256'];shutil.copy2(item['dependency_lock']['path'],lock);save(case/'manifest.json',manifest)
 deps=read(item['verified_dependencies']['path']);verify_materials(contract,{d['sha256']:d['path'] for d in deps})
 for dep in deps:
  dirs=[p for p in manifest['build']['dependency_dirs'] if p.endswith('-'+dep['arch'])];assert len(dirs)==1;dest=case/dirs[0]/dep['filename'];dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dep['path'],dest);assert sha(dest)==dep['sha256']
 save(out/'observer.py',{}) if False else (out/'observer.py').write_text(OBSERVER)
 before=tree_manifest(case);name='bb-replay-'+key+'-'+revision
 cmd=['docker','run','--rm','--pull=never','--name',name,'--privileged','--platform','linux/arm64','--network','none','--cpus','2','--memory','8g','--pids-limit','2048','-e','HOME=/tmp','-e','TMPDIR=/tmp','-e','BUILD_CASE_ISOLATED_WORKER=1','-e','BUILD_CASE_VM_TYPE=chroot','-v',str(case)+':'+str(case)+':ro','-v',str(out)+':'+str(out),IMAGE,'--input',str(case),'--output',str(out/'obs-results')]
 freeze={'case_id':item['case_id'],'candidate':item,'started_at_utc':started,'preparation_seconds':time.monotonic()-start,'base_verifier_commit':read(R/'scope-freeze.json')['start_commit'],'runner_script':identity(__file__),'production_helpers':runtime_code_identity(),'strict_official_contract':identity(item['official_contract']['path']),'experimental_profile':{'kind':'explicit separate borrowed-buildconfig locked-DEB OBS experiment','buildconfig_source':identity(base),'buildconfig_actual':identity(configpath),'official_expected_buildconfig_sha256':contract['checksums']['buildconfig'],'exact_config_source_used':bool(item.get('exact_buildconfig')),'manifest_kind':item['manifest_kind'],'official_hash_not_modified':True,'deltas':deltas,'limits':['exact Case buildconfig unavailable','local WSL/Docker/emulation and whole-task clocks differ; no official equivalence claim']},'manifest_original':item['manifest'],'manifest_derived':identity(case/'manifest.json'),'dependency_count':len(deps),'source_identity':source,'prepared_input_tree_sha256':before['sha256'],'command':cmd,'hypothesis':'Replaying the exact uploaded '+item['role']+' under the fixed locked closure should predict its archived official verdict. Record the first effective error and tests; matching status alone never establishes equivalence.','stop_conditions':['one complete build or concrete first environment failure','3600s local diagnostic wall guard, not official equivalent timeout','no source edits, dependency upgrade or result hardcoding'],'child_timeout_seconds':14400,'wall_guard_seconds':3600}
 save(out/'freeze.json',freeze);save(mirror/'freeze.json',freeze);print('START',key,revision,'deps',len(deps),flush=True);backendstart=time.monotonic();observed=False;guard=False;lastprogress=0
 with (out/'build.log').open('wb') as log:
  proc=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT)
  while proc.poll() is None:
   elapsed=time.monotonic()-backendstart
   if elapsed>3600:
    guard=True;subprocess.run(['docker','kill',name],capture_output=True,timeout=30);proc.wait(timeout=30);break
   if elapsed-lastprogress>=15:
    active_log=out/'obs-results/build.log';text=(active_log if active_log.exists() else out/'build.log').read_text(errors='replace');lines=text.splitlines();save(mirror/'progress.json',{'at_utc':utc(),'seconds':elapsed,'lines':len(lines),'tail':lines[-4:],'last_test_lines':[s for s in lines if re.search(r'\.\.\.|PASS:|SKIP:|test.*ok',s)][-4:]});lastprogress=elapsed
    if not observed and 'dpkg-buildpackage: info: source package' in text:
     q=subprocess.run(['docker','exec',name,'python3',str(out/'observer.py')],capture_output=True,text=True,timeout=40);save(out/'installed-observation.json',{'exit_code':q.returncode,'stdout':q.stdout,'stderr':q.stderr});shutil.copy2(out/'installed-observation.json',mirror/'installed-observation.json');observed=True
   time.sleep(2)
 elapsed=time.monotonic()-backendstart;result=out/'obs-results'
 if result.exists():subprocess.run(['docker','run','--rm','--pull=never','--platform','linux/arm64','--network','none','-v',str(result)+':/result','--entrypoint','sh',IMAGE,'-c','chown -R "$1:$2" /result && chmod -R u+rwX,go+rX /result','sh',str(os.getuid()),str(os.getgid())],check=True,capture_output=True,timeout=120)
 changed=tree_manifest(case)!=before;assert not changed,'prepared input changed';verify_materials(contract,{d['sha256']:d['path'] for d in deps});assert sha(item['official_contract']['path'])==item['official_contract']['sha256']
 diagnostics=read(result/'build-diagnostics.json') if (result/'build-diagnostics.json').exists() else {};backend=read(result/'build-result.json') if (result/'build-result.json').exists() else {};status='inconclusive_diagnostic_guard' if guard else backend_status(backend,diagnostics) if backend else 'environment_error';artifacts=[];artifact_error=None
 if status=='succeeded':
  try:artifacts=verify_artifacts(result/'artifacts',contract,contract['target_arch'],N/'candidates'/key/'attestation/tree',source_evidence_path=out/'source-changes-verification.json')
  except Exception as exc:artifact_error=str(exc);status='invalid_artifacts'
 receipt={'case_id':item['case_id'],'candidate_id':key,'revision':revision,'started_at_utc':started,'ended_at_utc':utc(),'preparation_seconds':freeze['preparation_seconds'],'backend_seconds':elapsed,'postflight_and_total_seconds':time.monotonic()-start,'exit_code':proc.returncode,'status':status,'backend_result':backend,'backend_diagnostics':diagnostics,'artifact_error':artifact_error,'verified_artifacts':artifacts,'official_equivalence':False,'candidate_unchanged':not changed,'locked_dependencies_pre_post_verified':True,'quality_status':'separate review, not altered by build verdict','source_identity':source,'freeze':identity(out/'freeze.json'),'build_log':identity(result/'build.log') if (result/'build.log').exists() else None,'launcher_log':identity(out/'build.log'),'diagnostic_guard_reached':guard,'installed_observation_available':observed}
 save(out/'receipt.json',receipt);save(mirror/'receipt.json',receipt)
 for fn in ['build-result.json','build-diagnostics.json','build-events.jsonl','build-events.ndjson','build.log']:
  if (result/fn).exists():shutil.copy2(result/fn,mirror/('backend-'+fn))
 shutil.copy2(out/'build.log',mirror/'launcher.log');print('DONE',key,status,round(elapsed,1),flush=True);return receipt

if __name__=='__main__':
 revision=sys.argv[1];wanted=sys.argv[2:];items=[i for i in read(R/'selection-freeze-v1.json') if any(w in i['id'] for w in wanted)];assert items
 script=R/('runner-'+revision+'.py');assert not script.exists() or sha(script)==sha(__file__);shutil.copy2(__file__,script)
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
  for result in pool.map(lambda i:run(i,revision),items):pass
