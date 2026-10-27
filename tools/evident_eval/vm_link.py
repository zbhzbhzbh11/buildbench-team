"""Pinned VM staging, reverse loopback transport and immutable Agent retrieval."""
import contextlib
import hashlib
import io
import json
import os
import pathlib
import select
import shlex
import shutil
import socket
import tarfile
import threading
import time

from .source import sha,save
from .vm_bridge import SshTransport,VM_UUID,ENGINE,REMOTE,request_bytes


def digest(value): return hashlib.sha256(request_bytes(value)).hexdigest()


def remote_child(root,name):
    from .vm_bridge import safe_relative
    safe_relative(name)
    if not root.startswith(REMOTE+'/sessions/') or '..' in pathlib.PurePosixPath(root).parts:
        raise ValueError('new_VM_session_root_required')
    return root.rstrip('/')+'/'+name


def rebase(value,old,new):
    if isinstance(value,dict):return {k:rebase(v,old,new) for k,v in value.items()}
    if isinstance(value,list):return [rebase(v,old,new) for v in value]
    if isinstance(value,str):
        normal=value.replace('\\','/'); prefix=old.replace('\\','/').rstrip('/')
        if normal==prefix:return new
        if normal.startswith(prefix+'/'):return new.rstrip('/')+normal[len(prefix):]
    return value


def verify_agent_receipt(request,raw):
    if (raw.get('schema')!='evident-vm-agent-receipt-v1' or raw.get('request_sha256')!=digest(request)
            or any(raw.get(k)!=request[k] for k in ('attempt_id','case_id','round','config_sha256','config_binding_sha256'))
            or raw.get('binding')!=request['broker']['binding']
            or raw.get('vm_uuid')!=VM_UUID or raw.get('engine_id')!=ENGINE
            or type(raw.get('agent_process',{}).get('exit_code')) is not int
            or raw.get('agent_process',{}).get('cleanup_error') is not None):
        raise ValueError('VM_Agent_terminal_identity_changed')
    probe=raw.get('final_probe',{})
    if probe.get('complete') is not True or probe.get('processes')!=[] or probe.get('containers')!=[]:
        raise ValueError('VM_Agent_terminal_not_quiescent')
    return raw


class VMLink:
    def __init__(self,vm,remote_root):
        self.vm,self.root=vm,remote_root
        remote_child(remote_root,'scope-check')
        self.client=None

    def __enter__(self):
        self.client=SshTransport(self.vm)._connect();return self

    def __exit__(self,*args):self.client.close()

    def python(self,code,*args,timeout=120,stdin=b''):
        command='/usr/bin/sudo -n /usr/bin/python3 -I -B -c '+shlex.quote(code)
        command+=''.join(' '+shlex.quote(str(arg)) for arg in args)
        channel=self.client.get_transport().open_session(timeout=15)
        try:
            channel.settimeout(timeout);channel.exec_command(command)
            if stdin:channel.sendall(stdin)
            channel.shutdown_write();out=bytearray();err=bytearray();end=time.monotonic()+timeout
            while True:
                if time.monotonic()>end:raise TimeoutError('VM_link_unknown_no_automatic_replay')
                if channel.recv_ready():out.extend(channel.recv(1048576))
                if channel.recv_stderr_ready():err.extend(channel.recv_stderr(1048576))
                if channel.exit_status_ready() and not channel.recv_ready() and not channel.recv_stderr_ready():break
                time.sleep(.01)
            code=channel.recv_exit_status()
            if code!=0:
                # No stdin or credential ever appears in this diagnostic.
                raise ValueError('VM_link_command_failed:'+str(code)+':'+err.decode('utf-8',errors='replace')[-2000:])
            return bytes(out)
        finally:channel.close()

    def prepare(self):
        code='''import os,pathlib,pwd,sys
p=pathlib.Path(sys.argv[1]);base=pathlib.Path('/opt/buildbench-results/runner-vm-v1')
assert p.is_relative_to(base/'sessions') and '..' not in p.parts
u=pwd.getpwnam('bbvalidator')
for x in [base,base/'sessions',pathlib.Path(str(base)+'-serial'),p,p/'staged',p/'staged/runner',p/'staged/data',p/'jobs',p/'prepared-source']:
 if not x.exists(): x.mkdir();os.chown(x,u.pw_uid,u.pw_gid);x.chmod(0o750)
 assert not x.is_symlink()
print('prepared')'''
        return self.python(code,self.root).decode().strip()

    def put(self,local,name,expected_sha):
        local=pathlib.Path(local);dest=remote_child(self.root,name)
        if local.suffix.lower() in ('.key','.pem','.vhdx') or 'keys' in local.parts:
            raise ValueError('credential_or_disk_transfer_forbidden')
        if sha(local)!=expected_sha:raise ValueError('staged_local_identity_changed')
        with self.client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            current=self.root
            for part in pathlib.PurePosixPath(name).parts[:-1]:
                current+='/'+part
                try:sftp.mkdir(current)
                except OSError:
                    if not __import__('stat').S_ISDIR(sftp.lstat(current).st_mode):raise
            try:
                existing=sftp.stat(dest)
            except FileNotFoundError:existing=None
            if existing is None:
                with local.open('rb') as source,sftp.open(dest,'wx') as target:
                    shutil.copyfileobj(source,target,length=1048576)
            with sftp.open(dest,'rb') as source:
                h=hashlib.sha256()
                for block in iter(lambda:source.read(1048576),b''):h.update(block)
                if h.hexdigest()!=expected_sha:raise ValueError('staged_VM_readback_changed')
        return dest

    def write(self,name,value):
        dest=remote_child(self.root,name);raw=request_bytes(value)
        with self.client.open_sftp() as sftp:
            current=self.root
            for part in pathlib.PurePosixPath(name).parts[:-1]:
                current+='/'+part
                try:sftp.mkdir(current)
                except OSError:pass
            with sftp.open(dest,'wx') as output:output.write(raw)
            with sftp.open(dest,'rb') as source:
                if source.read()!=raw:raise ValueError('VM_JSON_readback_changed')
        return dest

    def install_feedback(self,bundle):
        """Install only derived prior-round evidence, never source or Agent code."""
        from .vm_bridge import safe_relative
        import uuid
        workspace=bundle['workspace']
        if not workspace.startswith(self.root+'/jobs/') or not workspace.endswith('/workspace'):
            raise ValueError('VM_feedback_workspace_scope_changed')
        stage=pathlib.Path(bundle['stage_dir']).resolve();names=set()
        transfer='feedback-transfer/'+uuid.uuid4().hex
        for item in bundle['files']:
            name=item['path'];safe_relative(name)
            allowed=(name in ('output/local-quality.json','output/local-build-intent.json','output/local-build-feedback.json')
                or name.startswith('independent-final-workspace/output/')
                or name=='independent-final-workspace/input/delivered-source.json')
            path=stage/name
            if not allowed or name in names or path.is_symlink() or not path.resolve().is_relative_to(stage):
                raise ValueError('VM_feedback_source_or_scope_mutation_forbidden')
            if path.stat().st_size!=item['bytes'] or sha(path)!=item['sha256']:
                raise ValueError('VM_feedback_staged_evidence_changed')
            names.add(name);self.put(path,transfer+'/'+name,item['sha256'])
        code='''import hashlib,json,pathlib,shutil,sys
root=pathlib.Path(sys.argv[1]);src=pathlib.Path(sys.argv[2]);ws=pathlib.Path(sys.argv[3]);rows=json.loads(sys.stdin.buffer.read())
assert ws.is_relative_to(root/'jobs') and ws.name=='workspace' and src.is_relative_to(root/'feedback-transfer')
for row in rows:
 rel=pathlib.PurePosixPath(row['path']);assert not rel.is_absolute() and '..' not in rel.parts
 allowed=str(rel) in ('output/local-quality.json','output/local-build-intent.json','output/local-build-feedback.json','independent-final-workspace/input/delivered-source.json') or str(rel).startswith('independent-final-workspace/output/')
 assert allowed
 p=src/str(rel);dest=ws/str(rel)
 for q in [p,dest,*dest.parents]:
  if q==ws:break
  assert not q.is_symlink()
 with p.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==row['sha256']
 if dest.exists():
  with dest.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==row['sha256']
 else:dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,dest)
print(json.dumps({'installed':len(rows),'source_modified':False,'idempotent':True}))'''
        return json.loads(self.python(code,self.root,remote_child(self.root,transfer),workspace,
                                      stdin=request_bytes(bundle['files']),timeout=180))

    @contextlib.contextmanager
    def reverse(self,host_port):
        transport=self.client.get_transport();channels=[]
        def handler(channel,origin,server):
            channels.append(channel)
            def pump():
                try:
                    with socket.create_connection(('127.0.0.1',host_port),timeout=10) as sock:
                        while True:
                            ready,_,_=select.select([channel,sock],[],[],1)
                            if channel in ready:
                                block=channel.recv(65536)
                                if not block:break
                                sock.sendall(block)
                            if sock in ready:
                                block=sock.recv(65536)
                                if not block:break
                                channel.sendall(block)
                finally:channel.close()
            threading.Thread(target=pump,daemon=True).start()
        port=transport.request_port_forward('127.0.0.1',0,handler=handler)
        try:yield port
        finally:
            transport.cancel_port_forward('127.0.0.1',port)
            for channel in channels:channel.close()

    def start_agent(self,request,token,*,claim=None):
        job=remote_child(self.root,'jobs/'+request['attempt_id'])
        if claim is not None:
            expected=dict(attempt_id=request['attempt_id'],case_id=request['case_id'],round=request['round'],candidate_hash=digest(request))
            if claim!=expected:raise ValueError('VM_new_episode_claim_changed')
        request_path=self.write('jobs/'+request['attempt_id']+'/request.json',request)
        script=request['runner_root']+'/tools/evident_eval/vm_agent.py'
        code='''import json,os,pathlib,subprocess,sys
job=pathlib.Path(sys.argv[1]);secret=sys.stdin.buffer.read();assert secret and len(secret)<4096
assert not (job/'launcher.json').exists()
with (job/'transport.log').open('xb') as log:
 p=subprocess.Popen(['/usr/bin/python3','-I','-B','-u',sys.argv[2],sys.argv[3],str(job)],stdin=subprocess.PIPE,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 p.stdin.write(secret);p.stdin.close()
 data={'pid':p.pid,'request_path':sys.argv[3]}
 with (job/'launcher.json').open('x') as f:json.dump(data,f);f.flush();os.fsync(f.fileno())
print(json.dumps(data))'''
        value=json.loads(self.python(code,job,script,request_path,stdin=token,timeout=30))
        if claim is not None:
            claims=getattr(self,'_new_episode_claims',{})
            if job in claims:raise ValueError('VM_new_episode_export_already_authorized')
            claims[job]=(digest(request),dict(claim));self._new_episode_claims=claims
        return job,value

    def receipt(self,job):
        if not job.startswith(self.root+'/jobs/') or '..' in pathlib.PurePosixPath(job).parts:
            raise ValueError('VM_Agent_job_scope_changed')
        data=self.python("import pathlib,sys;p=pathlib.Path(sys.argv[1])/'receipt.json';sys.stdout.buffer.write(p.read_bytes() if p.is_file() else b'null')",job,timeout=30)
        try:return json.loads(data)
        except json.JSONDecodeError:return None

    def _export_job_archive(self,job,raw,*,read_only=False):
        # The supervisor's mkstemp receipts are root-owned0600. A constrained
        # privileged archive reader avoids changing immutable POSIX modes/ACLs.
        from .vm_bridge import safe_relative
        code='''import hashlib,json,os,pathlib,stat,sys,tarfile,time,uuid
job=pathlib.Path(sys.argv[1]);root=pathlib.Path(sys.argv[2]);read_only=sys.argv[3]=='1';assert job.is_relative_to(root/'jobs')
receipt=job/'receipt.json';raw=json.loads(receipt.read_bytes());paths=['receipt.json']
for row in raw['files']:
 name=row['path'];rel=pathlib.PurePosixPath(name);assert not rel.is_absolute() and '..' not in rel.parts
 p=job/name
 for parent in p.parents:
  if parent==job:break
  assert not parent.is_symlink()
 if 'link' in row:
  if not p.is_symlink():raise ValueError('VM_export_link_type_changed:'+name)
  if os.readlink(p)!=row['link']:raise ValueError('VM_export_link_target_changed:'+name)
 else:
  assert p.is_file() and not p.is_symlink() and p.stat().st_size==row['bytes']
  with p.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==row['sha256']
 paths.append(name)
archive=job/'host-evidence-export.tar'
if read_only:assert archive.is_file() and not archive.is_symlink()
if archive.exists():
 try:
  with tarfile.open(archive,'r') as cached:
   members=cached.getmembers();assert {m.name for m in members}==set(paths)
   table={r['path']:r for r in raw['files']}
   for m in members:
    if m.name=='receipt.json':assert cached.extractfile(m).read()==receipt.read_bytes()
    elif 'link' in table[m.name]:assert m.issym() and m.linkname==table[m.name]['link']
    else:
     assert m.isfile() and m.size==table[m.name]['bytes']
     with cached.extractfile(m) as f:assert hashlib.file_digest(f,'sha256').hexdigest()==table[m.name]['sha256']
 except Exception:
  if read_only:raise
  preserved=job/('host-evidence-export.incomplete-'+str(time.time_ns())+'.tar')
  assert archive.parent==job and preserved.parent==job
  archive.rename(preserved)
if not archive.exists():
 assert not read_only
 temporary=job/('host-evidence-export-'+uuid.uuid4().hex+'.partial.tar')
 with tarfile.open(temporary,'x') as target:
  for name in paths:target.add(job/name,arcname=name,recursive=False)
 temporary.chmod(0o644)
 with temporary.open('rb') as f:os.fsync(f.fileno())
 os.replace(temporary,archive)
with archive.open('rb') as f:h=hashlib.file_digest(f,'sha256').hexdigest()
print(json.dumps({'path':str(archive),'bytes':archive.stat().st_size,'sha256':h,'receipt_sha256':hashlib.sha256(receipt.read_bytes()).hexdigest(),'receipt_mode':stat.S_IMODE(receipt.stat().st_mode)}))'''
        return json.loads(self.python(code,job,self.root,'1' if read_only else '0',timeout=180))

    def fetch_archive(self,job,destination,request):
        """Return evidence only; this is never a Windows source-tree mirror."""
        from . import vm_posix_archive as archive_tools
        raw=self.receipt(job)
        if raw is None:raise ValueError('VM_Agent_no_terminal_preserve_no_replay')
        verify_agent_receipt(request,raw)
        dest=archive_tools._safe_new_destination(destination);dest.mkdir(parents=True,exist_ok=False)
        save(dest/'transfer-intent.json',dict(schema='evident-VM-archive-return-intent-v1',
            request_sha256=digest(request),guest_job=job,source_tree_materialized=False))
        exported=self._export_job_archive(job,raw,read_only=True)
        archive=dest/'raw-guest-evidence.tar'
        with self.client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            with sftp.open(exported['path'],'rb') as source,archive.open('xb') as output:
                shutil.copyfileobj(source,output,length=1048576)
        if sha(archive)!=exported['sha256'] or archive.stat().st_size!=exported['bytes']:
            raise ValueError('VM_Agent_export_archive_changed')
        index=archive_tools.validate_receipt_archive(archive,raw,
            receipt_sha256=exported['receipt_sha256'],receipt_mode=exported['receipt_mode'])
        if self.receipt(job)!=raw:raise ValueError('VM_Agent_terminal_changed_during_return')
        view=archive_tools.store_archive_view(archive,dest/'archive-view',expected=index['entries'])
        with tarfile.open(archive,'r:') as source:
            receipt_bytes=source.extractfile('receipt.json').read()
        receipt=dest/'raw-receipt.json';receipt.write_bytes(receipt_bytes)
        result=dict(schema='evident-VM-archive-import-v1',guest_job=job,
            request_sha256=digest(request),source_tree_materialized=False,view=view,
            archive=dict(path=str(archive.resolve()),sha256=sha(archive),bytes=archive.stat().st_size),
            receipt=dict(path=str(receipt.resolve()),sha256=sha(receipt)))
        save(dest/'archive-import.json',result)
        return result

    def fetch_new_archive(self,job,destination,request,*,claim):
        """Only this link's successfully launched, claimed episode may create a snapshot."""
        authorization=getattr(self,'_new_episode_claims',{}).pop(job,None)
        if authorization!=(digest(request),claim):raise ValueError('VM_new_episode_started_claim_required')
        raw=self.receipt(job)
        if raw is None:raise ValueError('VM_Agent_no_terminal_preserve_no_replay')
        verify_agent_receipt(request,raw)
        self._export_job_archive(job,raw,read_only=False)
        returned=self.fetch_archive(job,destination,request)
        runner=request['runner_root'];audit=remote_child(self.root,'audits/new-'+request['attempt_id'])
        code="import json,sys;sys.path.insert(0,sys.argv[1]);from tools.evident_eval.vm_posix_rounds import snapshot_round;print(json.dumps(snapshot_round(sys.argv[2],sys.argv[3],sys.argv[4],sys.argv[5],json.loads(sys.stdin.buffer.read()))))"
        exported=json.loads(self.python(code,runner,job+'/request.json',job,audit,self.root,stdin=request_bytes(claim),timeout=300))
        folder=pathlib.Path(destination)/'native-audit';folder.mkdir()
        names=set()
        with self.client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            for item in exported['files']:
                name=item['relative']
                if name not in ('source-trees.tar','source-tree-index.json','audit-proof.json') or name in names or item['path']!=audit+'/'+name:
                    raise ValueError('VM_native_audit_export_scope_changed')
                names.add(name);path=folder/name
                with sftp.open(item['path'],'rb') as source,path.open('xb') as output:shutil.copyfileobj(source,output)
                if path.stat().st_size!=item['bytes'] or sha(path)!=item['sha256']:raise ValueError('VM_native_audit_export_changed')
        if names!={'source-trees.tar','source-tree-index.json','audit-proof.json'}:raise ValueError('VM_native_audit_export_incomplete')
        returned['native_audit']=dict(directory=str(folder),files=[{k:v for k,v in x.items() if k!='path'} for x in exported['files']])
        save(pathlib.Path(destination)/'archive-import.json',returned)
        return returned

    def fetch_recovered_archive(self,job,destination,request,*,intent):
        """Reconcile a durable old launch; this path has no Agent/model launcher.

        The Linux supervisor first audits the old PID/start token and exact
        persistent claim under both existing locks. Only its verified terminal
        evidence may be snapshotted again. Partial archives/audits are retained.
        """
        expected=dict(attempt_id=request['attempt_id'],case_id=request['case_id'],
                      round=request['round'],candidate_hash=digest(request))
        if (intent.get('schema')!='evident-vm-agent-intent-v1' or intent.get('identity')!=expected
                or intent.get('job')!=job or job!=remote_child(self.root,'jobs/'+request['attempt_id'])):
            raise ValueError('VM_recovery_archive_intent_changed')
        path=pathlib.Path(intent['request']['path'])
        if path.is_symlink() or not path.is_file() or sha(path)!=intent['request']['sha256'] or json.loads(path.read_bytes())!=request:
            raise ValueError('VM_recovery_archive_request_changed')
        preflight='''import json,sys
sys.path.insert(0,sys.argv[1])
from tools.evident_eval.vm_agent import recover
from tools.evident_eval.vm_link import digest
request=json.load(open(sys.argv[2],encoding='utf-8'));raw=recover(request,sys.argv[3])
print(json.dumps(dict(request_sha256=digest(request),attempt_id=raw['attempt_id'])))'''
        recovered=json.loads(self.python(preflight,request['runner_root'],job+'/request.json',job,timeout=60))
        if recovered!=dict(request_sha256=digest(request),attempt_id=request['attempt_id']):
            raise ValueError('VM_recovery_archive_terminal_changed')
        raw=self.receipt(job);verify_agent_receipt(request,raw)
        self._export_job_archive(job,raw,read_only=False)
        returned=self.fetch_archive(job,destination,request)
        audit=remote_child(self.root,'audits/new-'+request['attempt_id'])
        code='''import json,pathlib,sys,uuid
sys.path.insert(0,sys.argv[1])
from tools.evident_eval.vm_posix_rounds import snapshot_round
from tools.evident_eval.vm_posix_recovery import _plain
from tools.evident_eval.source import sha
request=pathlib.Path(sys.argv[2]);job=_plain(sys.argv[3]);output=_plain(sys.argv[4]);session=_plain(sys.argv[5])
claim=json.loads(sys.stdin.buffer.read());data=json.load(open(request,encoding='utf-8'))
assert output==session/'audits'/('new-'+data['attempt_id'])
names=('source-trees.tar','source-tree-index.json','audit-proof.json')
complete=output.is_dir() and all((output/name).is_file() and not (output/name).is_symlink() for name in names)
if complete:
 proof=json.load(open(output/'audit-proof.json',encoding='utf-8'))
 assert proof['receipt_sha256']==sha(job/'receipt.json') and proof['origin_archive_sha256']==sha(job/'host-evidence-export.tar')
 result=dict(files=[dict(path=str(output/name),relative=name,bytes=(output/name).stat().st_size,sha256=sha(output/name)) for name in names])
else:
 if output.exists():
  preserved=output.with_name(output.name+'.partial-'+uuid.uuid4().hex)
  assert output.resolve().is_relative_to((session/'audits').resolve()) and preserved.parent==output.parent and not preserved.exists()
  output.rename(preserved)
 result=snapshot_round(request,job,output,session,claim)
print(json.dumps(result))'''
        exported=json.loads(self.python(code,request['runner_root'],job+'/request.json',job,audit,self.root,
            stdin=request_bytes(expected),timeout=300))
        folder=pathlib.Path(destination)/'native-audit';folder.mkdir();names=set()
        with self.client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            for item in exported['files']:
                name=item['relative']
                if name not in ('source-trees.tar','source-tree-index.json','audit-proof.json') or name in names or item['path']!=audit+'/'+name:
                    raise ValueError('VM_recovery_native_audit_scope_changed')
                names.add(name);target=folder/name
                with sftp.open(item['path'],'rb') as src,target.open('xb') as out:shutil.copyfileobj(src,out)
                if target.stat().st_size!=item['bytes'] or sha(target)!=item['sha256']:
                    raise ValueError('VM_recovery_native_audit_changed')
        if names!={'source-trees.tar','source-tree-index.json','audit-proof.json'}:
            raise ValueError('VM_recovery_native_audit_incomplete')
        returned['native_audit']=dict(directory=str(folder),files=[{k:v for k,v in item.items() if k!='path'} for item in exported['files']])
        save(pathlib.Path(destination)/'archive-import.json',returned)
        return returned

    def fetch_job(self,job,destination,request,*,archive_only=False):
        if archive_only:return self.fetch_archive(job,destination,request)
        raw=self.receipt(job)
        if raw is None:raise ValueError('VM_Agent_no_terminal_preserve_no_replay')
        verify_agent_receipt(request,raw)
        dest=pathlib.Path(destination);dest.mkdir(parents=True,exist_ok=False)
        save(dest/'transfer-intent.json',{'schema':'evident-VM-transfer-intent-v1',
             'request_sha256':digest(request),'guest_job':job,'attempt_id':request['attempt_id']})
        exported=self._export_job_archive(job,raw)
        archive=dest/'raw-guest-evidence.tar'
        with self.client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            with sftp.open(exported['path'],'rb') as source,archive.open('xb') as output:
                shutil.copyfileobj(source,output,length=1048576)
        if sha(archive)!=exported['sha256'] or archive.stat().st_size!=exported['bytes']:
            raise ValueError('VM_Agent_export_archive_changed')
        expected={item['path']:item for item in raw['files']}
        with tarfile.open(archive,'r') as source:
            members=source.getmembers()
            if {m.name for m in members}!=set(expected)|{'receipt.json'}:
                raise ValueError('VM_Agent_export_inventory_changed')
            for member in members:
                safe_relative(member.name);path=dest/member.name;path.parent.mkdir(parents=True,exist_ok=True)
                if any(p.is_symlink() for p in path.parents if p.is_relative_to(dest)):
                    raise ValueError('VM_Agent_mirror_symlink_parent')
                item=expected.get(member.name,{})
                if member.issym() and 'link' in item:
                    target=item['link'];rel=pathlib.PurePosixPath(target)
                    if member.linkname!=target or rel.is_absolute() or not (path.parent/target).resolve().is_relative_to(dest.resolve()):
                        raise ValueError('VM_Agent_mirror_escaping_link')
                    path.symlink_to(target)
                elif member.isfile():
                    with source.extractfile(member) as stream,path.open('xb') as output:
                        shutil.copyfileobj(stream,output,length=1048576)
                    if member.name=='receipt.json':continue
                    if path.stat().st_size!=item['bytes'] or sha(path)!=item['sha256']:
                        raise ValueError('VM_Agent_mirror_file_changed')
                else:raise ValueError('VM_Agent_export_special_file')
        from .vm_mirror import import_workspace
        ref={'path':str(dest/'receipt.json'),'sha256':sha(dest/'receipt.json')}
        imported=import_workspace(ref,dest,expected_request_sha256=digest(request))
        ws=pathlib.Path(imported['workspace']); result=ws/'output/case-result.json'
        shutil.copyfile(result,ws/'output/guest-original-case-result.json')
        derived=rebase(json.loads(result.read_text(encoding='utf-8')),raw['workspace'],str(ws).replace('\\','/'))
        save(result,derived)
        save(dest/'host-import.json',{'schema':'evident-VM-host-import-v1','raw_receipt':ref,
            'guest_workspace':raw['workspace'],'host_workspace':str(ws),
            'derived_case_result_sha256':sha(result),'source_files_modified':False})
        return raw,ws,imported
