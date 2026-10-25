import pathlib,json,hashlib,subprocess,tarfile,struct,sys,datetime
W=pathlib.Path('/mnt/d/竞赛/build-bench');R=pathlib.Path((W/'tmp/replay-v24-run.txt').read_text());N=pathlib.Path((R/'native-root.txt').read_text());rows=[]
for rp in sorted((N/'runs').glob('*/receipt.json')):
 receipt=json.loads(rp.read_text())
 if receipt['status']!='succeeded':continue
 for artifact in receipt['verified_artifacts']:
  p=rp.parent/'obs-results/artifacts'/artifact['name'];digest=hashlib.sha256(p.read_bytes()).hexdigest();assert digest==artifact['sha256'];arch=artifact['identity']['Architecture'];expected={'amd64':62,'arm64':183}.get(arch);elfs=[]
  proc=subprocess.Popen(['dpkg-deb','--fsys-tarfile',str(p)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  with tarfile.open(fileobj=proc.stdout,mode='r|') as tar:
   for member in tar:
    if not member.isfile():continue
    stream=tar.extractfile(member);head=stream.read(64)
    if head[:4]!=b'\x7fELF':continue
    endian='<' if head[5]==1 else '>' if head[5]==2 else None;assert endian,'invalid ELF endian';machine=struct.unpack(endian+'H',head[18:20])[0];elfs.append({'path':member.name,'machine':machine,'class':head[4],'executable_mode':bool(member.mode&0o111),'bytes':member.size})
  proc.stdout.close();err=proc.stderr.read().decode(errors='replace');assert proc.wait()==0,err
  mismatched=[e for e in elfs if expected is not None and e['machine']!=expected];assert not mismatched,(p,mismatched)
  rows.append({'attempt':rp.parent.name,'artifact':artifact,'expected_target_machine':expected,'elf_files':elfs,'target_payload_architecture_matches':not mismatched if expected else None,'note':'Read-only ELF header audit supplement. Architecture:all payloads can contain inert test/source data, so no target-machine assertion is made for them. This does not claim complete ABI/function quality.'})
report={'at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'script_sha256':hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),'rows':rows};dest=R/('artifact-elf-audit-'+sys.argv[1]+'.json');assert not dest.exists();dest.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print('AUDITED',len(rows),'packages',sum(len(r['elf_files']) for r in rows),'ELF headers; target-specific packages match')
