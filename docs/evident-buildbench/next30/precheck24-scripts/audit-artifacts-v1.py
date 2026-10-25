import pathlib,json,hashlib,subprocess,tarfile,struct,sys,datetime
from email.parser import Parser
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v28-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());rows=[];controls=[];version=sys.argv[1]
def ident(p):p=pathlib.Path(p);return dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size)
cache={}
for prior in sorted(R.glob('artifact-audit-*.json')):
 for row in json.loads(prior.read_text())['rows']:cache[row['artifact']['sha256']]=(row,ident(prior))
for rp in sorted((N/'runs').glob('*/receipt.json')):
 receipt=json.loads(rp.read_text())
 if receipt['status']!='succeeded':continue
 selected=json.loads((N/'candidates'/receipt['candidate_id']/'selection.json').read_text());contract=json.loads(pathlib.Path(selected['official_contract']['path']).read_text());arch=contract['target_arch'];control=(N/'candidates'/receipt['candidate_id']/'attestation/tree/debian/control').read_text();expected=[];conditional=[]
 for text in control.strip().split('\n\n'):
  stanza=Parser().parsestr(text)
  if not stanza.get('Package'):continue
  arches=stanza.get('Architecture','').split()
  if stanza.get('Build-Profiles'):conditional.append({'package':stanza['Package'],'profiles':stanza['Build-Profiles']});continue
  if 'any' in arches or arch in arches:expected.append(stanza['Package'])
 actual={x['identity']['Package'] for x in receipt['verified_artifacts']};controls.append({'attempt':rp.parent.name,'control':ident(N/'candidates'/receipt['candidate_id']/'attestation/tree/debian/control'),'expected_unconditional_target_binary_packages':expected,'actual_returned_binary_packages':sorted(actual),'missing_unconditional_target_packages':sorted(set(expected)-actual),'conditional_not_inferred':conditional,'all_packages_not_mandatory_here':'Architecture:all depends on actual build mode; generic source/changes/metadata checks still apply.'})
 for artifact in receipt['verified_artifacts']:
  p=rp.parent/'obs-results/artifacts'/artifact['name'];assert ident(p)['sha256']==artifact['sha256'];machine_expected={'amd64':62,'arm64':183}.get(artifact['identity']['Architecture'])
  if artifact['sha256'] in cache:
   previous,proof=cache[artifact['sha256']];assert previous['expected_elf_machine']==machine_expected;rows.append({**previous,'attempt':rp.parent.name,'artifact':artifact,'reused_header_audit_from':proof});continue
  elfs=[];proc=subprocess.Popen(['dpkg-deb','--fsys-tarfile',str(p)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  with tarfile.open(fileobj=proc.stdout,mode='r|') as tar:
   for member in tar:
    if not member.isfile():continue
    head=tar.extractfile(member).read(64)
    if head[:4]!=b'\x7fELF':continue
    endian='<' if head[5]==1 else '>' if head[5]==2 else None;assert endian;machine=struct.unpack(endian+'H',head[18:20])[0];elfs.append({'path':member.name,'machine':machine,'class':head[4],'bytes':member.size})
  proc.stdout.close();err=proc.stderr.read().decode(errors='replace');assert proc.wait()==0,err;mismatched=[e for e in elfs if machine_expected is not None and e['machine']!=machine_expected];rows.append({'attempt':rp.parent.name,'artifact':artifact,'expected_elf_machine':machine_expected,'elf_files':elfs,'mismatches':mismatched,'note':'Read-only supplement, not complete ABI/function proof. Architecture:all inert data is not asserted to be target code.'})
report={'at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'script':ident(__file__),'rows':rows,'declared_package_presence':controls,'missing_package_cases':[x['attempt'] for x in controls if x['missing_unconditional_target_packages']],'elf_mismatch_packages':[x['artifact']['name'] for x in rows if x['mismatches']]}
with (R/('artifact-audit-'+version+'.json')).open('x') as f:json.dump(report,f,ensure_ascii=False,indent=2);f.write('\n')
print('AUDITED',len(rows),'packages',sum(len(x['elf_files']) for x in rows),'ELF; missing',report['missing_package_cases'],'wrong ISA',report['elf_mismatch_packages'])
