"""Read only, pinned VM, global lock and exact ten-case inventory."""
from pathlib import Path
import sys,json,shlex,datetime
OUT=Path(__file__).resolve().parent;BASE=OUT.parents[1];REPO=BASE/'tmp/official-ten-fixed-eval'
sys.path.insert(0,str(REPO))
from tools.evident_eval import vm_bridge as bridge,case_batch as b
from tools.evident_eval.vm_authority import HostSerialGuard,host_lock
from tools.evident_eval.vm_resources import host_check
old=json.loads((BASE/'测试结果/pilot-live-20261025T073614Z/run-config.json').read_text(encoding='utf-8'))
materials=json.loads((OUT/'adopted-materials.json').read_text(encoding='utf-8'))
vm=old['vm_runner'];route=vm['routes'][bridge.PYBIGWIG]
spec=dict(ids=[r['case_id'] for r in materials['cases']],root=route['root'],frozen_files=route['frozen_files'],native_proof=route['native_proof'],native_script=route['script'],native_script_sha256=route['script_sha256'],vm_uuid=bridge.VM_UUID,engine=bridge.ENGINE,lock=bridge.GLOBAL_LOCK,image=bridge.CORE_IMAGE)
code=r'''import json,sys,pathlib,hashlib,subprocess,fcntl,os,shutil,time
p=pathlib.Path;q=json.loads(sys.argv[1])
def sha(path):
 with open(path,'rb') as s:return hashlib.file_digest(s,'sha256').hexdigest()
def run(args):return subprocess.check_output(args,timeout=30).decode()
fd=os.open(q['lock'],os.O_RDWR);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
docker=['/usr/bin/docker','--host','unix:///var/run/docker.sock']
info=json.loads(run(docker+['info','--format','{{json .}}']))
assert p('/sys/class/dmi/id/product_uuid').read_text().strip().lower()==q['vm_uuid'] and info['ID']==q['engine']
assert not run(docker+['ps','-q']).split(),'active_containers'
processes=[]
for x in p('/proc').iterdir():
 if not x.name.isdecimal():continue
 try:argv=[os.fsdecode(v) for v in (x/'cmdline').read_bytes().split(b'\0') if v]
 except FileNotFoundError:continue
 if {p(v).name for v in argv}.intersection({'worker.py','vm_worker.py','vm_agent.py','run.sh','build-case-docker','run-native-amd64-composite-build-v1.sh'}):processes.append(dict(pid=int(x.name),argv=argv))
assert not processes,'active_case_processes'
for row in q['frozen_files']:
 f=p(q['root'])/row['path'];assert f.stat().st_size==row['bytes'] and sha(f)==row['sha256']
proof=q['native_proof'];assert sha(proof['path'])==proof['sha256'] and sha(proof['verifier_path'])==proof['verifier_sha256']
assert sha(q['native_script'])==q['native_script_sha256']
boot=p('/proc/sys/kernel/random/boot_id').read_text().strip();assert proof['boot_id']==boot,'native_proof_boot_mismatch'
handler=p('/proc/sys/fs/binfmt_misc/qemu-aarch64');text=handler.read_text()
interp=next(line.split(' ',1)[1] for line in text.splitlines() if line.startswith('interpreter '))
binary=p('/usr/bin/qemu-aarch64-static');assert p(interp).resolve()==binary.resolve(),'binfmt_interpreter_binary_differs'
emulator=dict(binary=str(binary),qemu_sha256=sha(binary),handler_path=str(handler),handler_sha256=sha(handler),interpreter_path=str(binary.resolve()),model=None)
cases=[]
for cid in q['ids']:
 case=p(q['root'])/'cases'/cid;rows=[]
 for f in sorted(case.rglob('*')):
  assert not f.is_symlink()
  if f.is_file():rows.append(dict(path=f.relative_to(case).as_posix(),bytes=f.stat().st_size,sha256=sha(f)))
 cases.append(dict(case_id=cid,inventory=rows,manifest=json.loads((case/'manifest.json').read_text())))
image=json.loads(run(docker+['image','inspect',q['image']]))[0]
mem=int(dict(v.split(':',1) for v in p('/proc/meminfo').read_text().splitlines())['MemAvailable'].split()[0])*1024
free=shutil.disk_usage('/opt/buildbench-results').free;assert free>=15*2**30 and mem>=2*2**30
print(json.dumps(dict(schema='official-ten-vm-probe-v1',observed_at=time.time(),vm_uuid=q['vm_uuid'],engine_id=info['ID'],boot_id=boot,root=q['root'],native_proof=proof,native_script=q['native_script'],native_script_sha256=q['native_script_sha256'],emulator=emulator,resources=dict(free_bytes=free,mem_available_bytes=mem),image=dict(Id=image['Id'],Architecture=image['Architecture'],Os=image['Os']),frozen_files=q['frozen_files'],cases=cases)))
'''
b.once(OUT/('host-resources-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json'),host_check())
with host_lock(bridge.HOST_SERIAL.with_suffix('.lock')):
    assert HostSerialGuard()._state()['active'] is None,'existing_host_claim_active'
    client=bridge.SshTransport(vm)._connect()
    try:
        command='/usr/bin/sudo -n /usr/bin/python3 -I -B -c '+shlex.quote(code)+' '+shlex.quote(json.dumps(spec))
        _,stdout,stderr=client.exec_command(command,timeout=60)
        raw=stdout.read();err=stderr.read();status=stdout.channel.recv_exit_status()
        (OUT/'vm-probe.stderr.log').write_bytes(err)
        assert status==0,err.decode(errors='replace')[-1500:]
        result=json.loads(raw)
    finally:client.close()
b.once(OUT/'vm-probe.json',result)
print(json.dumps(dict(cases=len(result['cases']),resources=result['resources'],emulator=result['emulator'],native_proof_boot_matches=True),ensure_ascii=False))
