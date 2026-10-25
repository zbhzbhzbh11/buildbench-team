"""Version proofs for explicit, already-readonly inputs in the current namespace.

One guard owns one SIGIO handler/lease registry. Nested and threaded guards are
refused. Privileged host/kernel changes remain outside the trust boundary.

This deliberately reuses EntryGuard's complete symlink-hop resolver, snapshots,
inotify registration, notification parser and pinned-inode checks. Its private
state contract is fds/notify/watches/paths/resolution_traces/snapshots/invalid,
mount_paths/mount_identity/proof. Generic acquisition is stronger and bounded:
watches precede initial FD observation, mountinfo and hashing have byte limits.
No argv or executable role is invented for objects, response files or data.
"""
import ctypes
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import signal
import stat
import threading
import time
import uuid
import struct
import subprocess
import copy

from .build_evidence import EntryGuard
from .scene_freeze import CHUNK, MAX_INPUTS, MAX_SCENE, _roots, checkpoint, open_material


def mount_records():
    with open('/proc/self/mountinfo','rb') as stream:
        raw=stream.read(1024*1024+1)
    if len(raw)>1024*1024:
        raise ValueError('mount_metadata_budget')
    records=[]
    def decode(text):
        for encoded,value in (('\\040',' '),('\\011','\t'),('\\012','\n'),('\\134','\\')):
            text=text.replace(encoded,value)
        return text
    for line in raw.decode('utf8','strict').splitlines():
        before,after=line.split(' - ',1)
        fields,tail=before.split(),after.split()
        records.append(dict(point=decode(fields[4]),root=decode(fields[3]),options=fields[5].split(','),
                            kind=tail[0],device=fields[2],raw=line))
        if len(records)>4096: raise ValueError('mount_count_budget')
    return records


def _cover(path, records):
    matched=[x for x in records if str(path)==x['point'] or str(path).startswith(x['point'].rstrip('/')+'/')]
    if not matched: raise ValueError('mount_mapping_unknown')
    length=max(len(x['point']) for x in matched)
    longest=[x for x in matched if len(x['point'])==length]
    if len(longest)!=1: raise ValueError('mount_mapping_ambiguous')
    return longest[0]


class VersionGuard(EntryGuard):
    _owner=None

    def __init__(self, materials, roots, *, command_ref, deadline, quota, cancel, response_relations=None):
        if threading.current_thread() is not threading.main_thread():
            raise ValueError('version_guard_main_thread_required')
        if VersionGuard._owner is not None:
            raise ValueError('version_guard_nested_unsupported')
        previous=signal.getsignal(signal.SIGIO)
        if previous not in (signal.SIG_DFL,signal.SIG_IGN):
            raise ValueError('version_guard_signal_owned')
        if not isinstance(command_ref,str) or not 0<len(command_ref)<=512:
            raise ValueError('command_ref_invalid')
        if type(deadline) not in (int,float) or not math.isfinite(deadline):
            raise ValueError('invalid_deadline')
        if type(quota) is not int or not 0<=quota<=MAX_SCENE:
            raise ValueError('proof_quota')
        if not 0<len(materials)<=MAX_INPUTS or len({m.path for m in materials})!=len(materials):
            raise ValueError('proof_input_count')
        if any(type(m.required) is not bool for m in materials):
            raise ValueError('material_required_boolean')
        self.deadline,self.cancel,self.quota=deadline,cancel,quota
        self.roots=_roots(roots)
        self.materials=tuple(materials)
        self.command_ref=command_ref
        self.proof_id='version-'+uuid.uuid4().hex
        self.began=time.monotonic()
        self.ready=None
        self.started=None
        self.failure=None
        self.invalidated_at=None
        self.closed=False
        self.entries={}
        self.responses={}
        self.absences={}
        self.fds=[]
        self.notify=None
        self.watches={}
        self.watch_requests=set()
        self.paths={}
        self.resolution_traces={}
        self.snapshots=[]
        self.invalid=None
        self.previous_sigio=previous
        self.mount_paths=tuple(Path(root.source) for root in roots)
        self.mount_identity=None
        self.proof={'method':'readonly-multi-input-lease-inotify-v1','status':'valid'}
        self.handler=self._lease_broken
        VersionGuard._owner=self
        try:
            checkpoint(deadline,cancel)
            signal.signal(signal.SIGIO,self.handler)
            self.libc=ctypes.CDLL(None,use_errno=True)
            self.libc.inotify_init1.argtypes=[ctypes.c_int]
            self.libc.inotify_init1.restype=ctypes.c_int
            self.libc.inotify_add_watch.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_uint32]
            self.libc.inotify_add_watch.restype=ctypes.c_int
            self.notify=self.libc.inotify_init1(os.O_NONBLOCK|os.O_CLOEXEC)
            if self.notify<0: raise OSError(ctypes.get_errno(),'inotify_init1')
            records=mount_records()
            self.root_records=[]
            for logical,source in self.roots:
                mount=_cover(source,records)
                if 'ro' not in mount['options']:
                    raise ValueError('runtime_mapping_not_readonly')
                # Guard resolves actual process paths, not hypothetical chroot translations.
                if str(logical)!=str(source):
                    raise ValueError('guard_requires_actual_namespace_mapping')
                rootstat=source.stat()
                self.root_records.append(dict(logical=str(logical),source=str(source),
                    dev=rootstat.st_dev,ino=rootstat.st_ino,mount=mount['raw']))
            used=0
            for material in materials:
                checkpoint(deadline,cancel)
                path=Path(material.path)
                # Verify root containment including all links before acquiring a lease.
                checkfd,source,links=open_material(material.path,self.roots)
                os.close(checkfd)
                if source!=str(path.resolve()):
                    raise ValueError('guard_process_resolution_differs')
                mount=_cover(path.resolve(),records)
                if 'ro' not in mount['options']:
                    raise ValueError('input_mount_not_readonly')
                fd=self._observe(path)
                item=os.fstat(fd)
                digest=hashlib.sha256()
                while True:
                    checkpoint(deadline,cancel)
                    chunk=os.read(fd,CHUNK)
                    if not chunk: break
                    used+=len(chunk)
                    if used>quota: raise ValueError('proof_hash_budget')
                    digest.update(chunk)
                os.lseek(fd,0,os.SEEK_SET)
                self.entries[material.path]=dict(fd=fd,source=source,dev=item.st_dev,ino=item.st_ino,
                    bytes=item.st_size,sha256=digest.hexdigest(),role=material.role,required=material.required,
                    links=links,mount=mount['raw'])
            self.mount_paths=tuple(Path(m.path) for m in materials)+self.mount_paths
            self.mount_identity=self._mount_observation()
            relations=response_relations or {}
            if len(relations)>MAX_INPUTS: raise ValueError('response_count_budget')
            for response,inputs in relations.items():
                if response not in self.entries or self.entries[response]['role']!='response':
                    raise ValueError('response_not_guarded')
                if len(inputs)>MAX_INPUTS or any(p not in self.entries for p in inputs):
                    raise ValueError('response_input_not_guarded')
                fd=self.entries[response]['fd']
                raw=os.pread(fd,65537,0)
                if len(raw)>65536: raise ValueError('response_byte_budget')
                tokens=shlex.split(raw.decode('utf8','strict'),posix=True)
                if any(p not in tokens and '@'+p not in tokens for p in inputs):
                    raise ValueError('response_relation_unmapped')
                self.responses[response]=dict(tokens=tokens,inputs=list(inputs),
                    sha256=self.entries[response]['sha256'])
            if any(m.role=='response' and m.path not in relations for m in materials):
                raise ValueError('response_relation_missing')
            self.ready=time.monotonic()
            self.check()
            if self.invalid: raise ValueError(self.invalid)
        except BaseException:
            self.close()
            raise

    def _watch(self,path,mask,child=None):
        key=(str(path),child)
        if key not in self.watch_requests and len(self.watch_requests)>=4096:
            raise ValueError('watch_count_budget')
        self.watch_requests.add(key)
        return super()._watch(path,mask,child)

    def _observe(self,path):
        """Generic acquisition with the same full-hop/pinned-FD invariants as T1."""
        checkpoint(self.deadline,self.cancel)
        mount=_cover(path.resolve(),mount_records())
        if mount['kind'] not in ('ext4','tmpfs','overlay','xfs','btrfs'):
            raise ValueError('input_observation_filesystem_unsupported')
        trace=self._resolution_trace(path)
        for name,_ in trace:
            component=Path(name)
            self._watch(component.parent,self.DIRECTORY_MASK,component.name)
        # No initial content/identity proof is taken before the full parent watches.
        if trace!=self._resolution_trace(path):
            raise ValueError('input_resolution_changed_during_watch_setup')
        fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_CLOEXEC)
        self.fds.append(fd)
        item=os.fstat(fd)
        if not stat.S_ISREG(item.st_mode): raise ValueError('input_not_regular')
        fcntl.fcntl(fd,fcntl.F_SETOWN,os.getpid())
        fcntl.fcntl(fd,fcntl.F_SETLEASE,fcntl.F_RDLCK)
        self.snapshots.append((fd,(item.st_dev,item.st_ino,item.st_size,item.st_mtime_ns,item.st_ctime_ns)))
        self._watch('/proc/self/fd/'+str(fd),self.FILE_MASK)
        for name,_ in trace:
            self.paths[name]=self._snapshot(name)
        mapped=os.stat(path)
        if (mapped.st_dev,mapped.st_ino)!=(item.st_dev,item.st_ino):
            raise ValueError('input_path_does_not_match_pinned_inode')
        if trace!=self._resolution_trace(path):
            raise ValueError('input_resolution_changed_during_watch_setup')
        self.resolution_traces[str(path)]=trace
        return fd

    def _mount_observation(self):
        paths={Path('/')}
        for path in self.mount_paths:
            paths.update((path,path.resolve(),*path.parents,*path.resolve().parents))
        for trace in self.resolution_traces.values():
            paths.update(Path(name) for name,_ in trace)
        records=mount_records()
        root=os.stat('/')
        return (os.stat('/proc/self/ns/mnt').st_ino,root.st_dev,root.st_ino,
                tuple(sorted({_cover(path,records)['raw'] for path in paths})))

    def _lease_broken(self,signum,frame):
        self.invalidated_at=time.monotonic()
        super()._lease_broken(signum,frame)

    def _release(self):
        for fd in self.fds:
            try: fcntl.fcntl(fd,fcntl.F_SETLEASE,fcntl.F_UNLCK)
            except OSError: pass

    def check(self):
        if self.closed:
            self.invalid=self.invalid or 'proof_guard_closed'
        if signal.getsignal(signal.SIGIO)!=self.handler:
            self.invalid=self.invalid or 'proof_signal_handler_replaced'
        try: checkpoint(self.deadline,self.cancel)
        except Exception as error: self.invalid=self.invalid or str(error)
        for path,observation in self.absences.items():
            try: os.lstat(path)
            except FileNotFoundError: pass
            except OSError: self.invalid=self.invalid or 'required_absence_unknown'
            else: self.invalid=self.invalid or 'required_absence_changed'
            try:
                if self._resolution_trace(Path(path).parent)!=observation['parent_trace']:
                    raise ValueError('required_absence_resolution_changed')
                records=mount_records()
                mounts=tuple(_cover(Path(name),records)['raw'] for name,_ in observation['parent_trace'])
                if mounts!=observation['parent_mounts']:
                    raise ValueError('required_absence_mount_changed')
            except Exception as error: self.invalid=self.invalid or str(error)
        result=super().check()
        if self.invalid:
            self.invalidated_at=self.invalidated_at or time.monotonic()
            self._release()
        return result

    def require_absent(self,path):
        """Watch an existing ancestor chain plus a required missing leaf before use."""
        if self.started is not None or len(self.absences)>=16 or self.check()['status']!='valid':
            raise ValueError('required_absence_guard_unavailable')
        path=Path(path)
        if not path.is_absolute() or '..' in path.parts or len(str(path))>4096:
            raise ValueError('required_absence_path_invalid')
        trace=self._resolution_trace(path.parent)
        for name,_ in trace:
            component=Path(name)
            self._watch(component.parent,self.DIRECTORY_MASK,component.name)
            self.paths[name]=self._snapshot(name)
        self._watch(path.parent,self.DIRECTORY_MASK,path.name)
        if trace!=self._resolution_trace(path.parent):
            raise ValueError('required_absence_ancestor_changed')
        try: os.lstat(path)
        except FileNotFoundError: pass
        else: raise ValueError('required_absence_not_satisfied:'+str(path))
        # Never rebase the existing inputs' mount identity while adding a scope.
        records=mount_records()
        self.absences[str(path)]=dict(observed=time.monotonic(),parent_trace=trace,
            parent_mounts=tuple(_cover(Path(name),records)['raw'] for name,_ in trace))
        if self.check()['status']!='valid': raise ValueError('required_absence_invalidated')

    def mark_started(self,command_ref):
        if self.started is not None or command_ref!=self.command_ref or self.check()['status']!='valid':
            raise ValueError('launch_not_covered_by_guard')
        self.started=time.monotonic()
        return {'event_ref':self.proof_id+':started','time':self.started,'command_ref':self.command_ref}

    def mark_failure(self,failure_ref):
        if self.started is None or self.failure is not None or not isinstance(failure_ref,str) or not failure_ref:
            raise ValueError('failure_without_guarded_start')
        self.failure={'event_ref':failure_ref,'time':time.monotonic()}
        self.check()

    def fixed_copy_proof(self,path,source,observed,digest,fixed_copy,receipt,deadline,cancel):
        checkpoint(deadline,cancel)
        state=self.check()
        entry=self.entries.get(path)
        valid=(entry is not None and self.started is not None and self.failure is not None
               and receipt['command_ref']==self.command_ref and receipt['failure_id']==self.failure['event_ref'])
        reason='input_version_unconfirmed'
        status='unconfirmed'
        if valid:
            if source!=entry['source'] or (observed.st_dev,observed.st_ino)!=(entry['dev'],entry['ino']) or digest!=entry['sha256']:
                status='changed'
                reason='input_changed_before_freeze'
            elif state['status']!='valid':
                status='unconfirmed'
                reason=self.invalid or 'input_version_unconfirmed'
            else:
                status='confirmed'
                reason=None
        return dict(input_version_status=status,reason=reason,proof_method=self.proof['method'],
            proof_scope=[path],command_ref=self.command_ref,failure_event_ref=self.failure['event_ref'] if self.failure else None,
            initial_sha256=entry['sha256'] if entry else None,root_mapping=self.root_records,
            protection_start=self.ready,observation_setup_start=self.began,guard_ready=self.ready,command_started=self.started,
            failure_observed=self.failure['time'] if self.failure else None,invalidated_at=self.invalidated_at,
            fixed_copy_ref=fixed_copy,response_relation=self.responses.get(path),
            proof_refs=[self.proof_id,self.proof_id+':started',self.failure['event_ref']] if valid else [])

    def finish_receipt(self,receipt,deadline,cancel):
        checkpoint(deadline,cancel)
        valid=self.check()['status']=='valid'
        ended=time.monotonic()
        for material in receipt['materials']:
            material['protection_end']=ended
            material['freeze_event_ref']=self.proof_id+':frozen:'+receipt['scene_id']
            if not valid and material['input_version_status']=='confirmed':
                material['input_version_status']='unconfirmed'
                material['reason']=self.invalid
                material['invalidated_at']=self.invalidated_at
        receipt['version_proof_ref']=self.proof_id

    def missing_material_proof(self,path,receipt):
        """Keep acquired provenance even when no current copy can be opened."""
        entry=self.entries.get(path)
        self.check()
        bound=(self.started is not None and self.failure is not None
               and receipt['command_ref']==self.command_ref and receipt['failure_id']==self.failure['event_ref'])
        return dict(input_version_status='unconfirmed',initial_sha256=entry['sha256'] if entry else None,
            initial_inode=[entry['dev'],entry['ino']] if entry else None,command_ref=self.command_ref,
            failure_event_ref=self.failure['event_ref'] if self.failure else None,
            protection_start=self.ready,command_started=self.started,
            failure_observed=self.failure['time'] if self.failure else None,root_mapping=self.root_records,
            invalidation_reason=self.invalid,response_relation=self.responses.get(path),
            proof_refs=[self.proof_id,self.proof_id+':started',self.failure['event_ref']] if bound else [])

    def close(self):
        if self.closed: return
        self.closed=True
        self._release()
        if self.notify is not None and self.notify>=0:
            try: os.close(self.notify)
            except OSError: pass
        self.notify=None
        for fd in self.fds:
            try: os.close(fd)
            except OSError: pass
        self.fds.clear()
        if signal.getsignal(signal.SIGIO)==self.handler:
            signal.signal(signal.SIGIO,self.previous_sigio)
        if VersionGuard._owner is self: VersionGuard._owner=None

    def __enter__(self): return self

    def __exit__(self,*args): self.close()


_CONTRACT_TOKEN=object()


class _RegisteredContract:
    def __init__(self,policy,registry_hash,name,token):
        if token is not _CONTRACT_TOKEN: raise ValueError('unregistered_runtime_contract')
        self._policy=copy.deepcopy(policy)
        self.registry_hash,self.name=registry_hash,name
        self._token=token
        self._encoded=json.dumps(self._policy,sort_keys=True,separators=(',',':'))

    @property
    def required(self): return copy.deepcopy(self._policy['required'])

    @property
    def response_relations(self): return copy.deepcopy(self._policy['response_relations'])


class _ContractRegistry:
    def __init__(self,policies,digest):
        self._policies,self.digest=policies,digest

    def select(self,name):
        return _RegisteredContract(self._policies[name],self.digest,name,_CONTRACT_TOKEN)


def load_trusted_contracts(path,expected_sha256):
    """Trusted adapter registration, NEVER a command/user supplied allowlist.

    The adapter must pin this digest from an independently reviewed runtime
    policy. A DT_NEEDED list alone is NOT an input-closure policy. Currently only
    the reviewed static/no-input and ld/object/rsp templates are supported; each
    policy pins exact executable/input bytes, argv, environment, cwd and source
    provenance. Unknown applications, plugins and hidden inputs remain gaps.
    T4 ships a synthetic policy in test fixtures, not a production allowlist.
    """
    with Path(path).open('rb') as stream: raw=stream.read(256*1024+1)
    digest=hashlib.sha256(raw).hexdigest()
    if len(raw)>256*1024 or digest!=expected_sha256:
        raise ValueError('runtime_contract_pin_mismatch')
    document=json.loads(raw)
    policies=document.get('policies',{})
    if not isinstance(policies,dict) or not 0<len(policies)<=32:
        raise ValueError('runtime_contract_count')
    for name,policy in policies.items():
        if (policy.get('template') not in ('reviewed-static-no-input-v1','reviewed-ld-object-rsp-v1')
            or not policy.get('authority_ref') or not 0<len(policy.get('required',{}))<=MAX_INPUTS
            or not isinstance(policy.get('env'),dict) or not isinstance(policy.get('argv'),list)
            or not isinstance(policy.get('cwd'),str) or policy.get('program') not in policy['required']):
            raise ValueError('runtime_contract_unsupported')
    return _ContractRegistry(copy.deepcopy(policies),digest)


def _elf_dependencies(fd):
    """Bounded ELF64 little-endian metadata only; no external tools or execution."""
    header=os.pread(fd,64,0)
    if len(header)!=64 or header[:6]!=b'\x7fELF\x02\x01':
        raise ValueError('contract_elf64_required')
    machine=struct.unpack_from('<H',header,18)[0]
    offset=struct.unpack_from('<Q',header,32)[0]
    entsize,count=struct.unpack_from('<HH',header,54)
    if entsize!=56 or not 0<count<=128: raise ValueError('elf_header_budget')
    table=os.pread(fd,56*count,offset)
    if len(table)!=56*count: raise ValueError('elf_header_truncated')
    loads=[]
    dynamic=None
    interpreter=False
    for i in range(count):
        kind,flags,start,address,physical,size,memory,align=struct.unpack_from('<IIQQQQQQ',table,56*i)
        if kind==1: loads.append((address,start,size))
        elif kind==2: dynamic=(start,size)
        elif kind==3: interpreter=True
    if dynamic is None: return dict(machine=machine,interpreter=interpreter,needed=[])
    start,size=dynamic
    if size>65536 or size%16: raise ValueError('elf_dynamic_budget')
    raw=os.pread(fd,size,start)
    if len(raw)!=size: raise ValueError('elf_dynamic_truncated')
    needed=[]
    strings=strsize=None
    for offset in range(0,size,16):
        tag,value=struct.unpack_from('<qQ',raw,offset)
        if tag==0: break
        if tag==1: needed.append(value)
        elif tag==5: strings=value
        elif tag==10: strsize=value
        elif tag in (15,29): raise ValueError('elf_search_override_unsupported')
    if not needed: return dict(machine=machine,interpreter=interpreter,needed=[])
    if strings is None or strsize is None or strsize>1024*1024 or len(needed)>128:
        raise ValueError('elf_string_budget')
    maps=[(start+strings-address) for address,start,size in loads if address<=strings and strings+strsize<=address+size]
    if len(maps)!=1: raise ValueError('elf_string_mapping')
    raw=os.pread(fd,strsize,maps[0])
    if len(raw)!=strsize: raise ValueError('elf_string_truncated')
    names=[]
    for value in needed:
        end=raw.find(b'\0',value)
        if not 0<=value<end or end-value>255: raise ValueError('elf_needed_invalid')
        name=raw[value:end].decode('ascii')
        if '/' in name: raise ValueError('elf_needed_path_unsupported')
        names.append(name)
    return dict(machine=machine,interpreter=interpreter,needed=names)


def _registered_policy(contract):
    if type(contract) is not _RegisteredContract or contract._token is not _CONTRACT_TOKEN:
        raise ValueError('unregistered_runtime_contract')
    policy=contract._policy
    if json.dumps(policy,sort_keys=True,separators=(',',':'))!=contract._encoded:
        raise ValueError('runtime_contract_mutated')
    return policy


def _contract_material_gaps(contract,materials):
    """Requiredness comes from the pinned policy, never a WorkspaceView flag."""
    required=_registered_policy(contract)['required']
    if not isinstance(materials,(tuple,list)) or not 0<len(materials)<=MAX_INPUTS:
        return ['required_input_closure_incomplete']
    if any(not isinstance(x,dict) or type(x.get('required')) is not bool for x in materials):
        return ['material_required_boolean']
    actual={x.get('path'):x for x in materials}
    if len(actual)!=len(materials) or set(actual)!=set(required):
        return ['required_input_closure_incomplete']
    gaps=[]
    for path,item in required.items():
        observed=actual[path]
        if observed['required'] is not True:
            gaps.append('runtime_contract_required_mismatch:'+path)
        if observed.get('sha256')!=item['sha256'] or observed.get('role')!=item['role']:
            gaps.append('runtime_contract_input_mismatch:'+path)
        if observed.get('input_version_status')!='confirmed':
            gaps.append('required_input_version_unconfirmed:'+path)
    return gaps


def _validate_contract(contract,guard):
    policy=_registered_policy(contract)
    if type(guard) is not VersionGuard or guard.check()['status']!='valid':
        raise ValueError('guard_required_for_launch')
    required=policy['required']
    if set(required)!=set(guard.entries): raise ValueError('required_closure_not_guarded')
    for path,item in required.items():
        observed=guard.entries[path]
        if observed['required'] is not True:
            raise ValueError('runtime_contract_required_mismatch')
        if item['sha256']!=observed['sha256'] or item['role']!=observed['role']:
            raise ValueError('runtime_contract_input_mismatch')
    if policy['response_relations']!={p:r['inputs'] for p,r in guard.responses.items()}:
        raise ValueError('runtime_contract_response_relation')
    for response,relation in guard.responses.items():
        if policy.get('response_tokens',{}).get(response)!=relation['tokens']:
            raise ValueError('runtime_contract_response_tokens')
    program=policy['program']
    executable=policy['argv'][0]
    if executable not in required: raise ValueError('runtime_contract_executable_missing')
    if policy['env']!={'LC_ALL':'C','PATH':'/nonexistent'}:
        raise ValueError('runtime_contract_environment_unsupported')
    metadata={}
    for path,item in required.items():
        if item['role'] in ('program','loader','library'):
            checkpoint(guard.deadline,guard.cancel)
            info=_elf_dependencies(guard.entries[path]['fd'])
            # These templates currently authorize native AMD64; ARM/binfmt needs
            # an independently pinned emulator/runtime policy, not this shortcut.
            if info['machine']!=62: raise ValueError('runtime_contract_native_amd64_only')
            metadata[path]=info
    if policy['template']=='reviewed-static-no-input-v1':
        if policy['argv']!=[program] or metadata[program]['interpreter'] or metadata[program]['needed']:
            raise ValueError('static_no_input_template_mismatch')
        if any(x['role'] not in ('program','source') for x in required.values()):
            raise ValueError('static_template_inputs_unsupported')
    else:
        loader=policy['loader']
        expected=[loader,'--inhibit-cache','--glibc-hwcaps-mask','','--library-path',':'.join(policy['library_dirs']),program,'@/input/link.rsp']
        if policy['argv']!=expected or policy.get('response_tokens')!={'/input/link.rsp':['/input/link-undefined.o','-o','/output/link-result']}:
            raise ValueError('link_template_arguments_unsupported')
        for path,info in metadata.items():
            for name in info['needed']:
                candidates=[str(Path(directory)/name) for directory in policy['library_dirs']]
                resolved=None
                for candidate in candidates:
                    checkpoint(guard.deadline,guard.cancel)
                    # lstat refuses dangling links as an absence. A missing leaf
                    # is watched before trusting its absence, through final copy.
                    try: os.lstat(candidate)
                    except FileNotFoundError:
                        if candidate not in guard.absences:
                            guard.require_absent(candidate)
                    else:
                        resolved=candidate
                        break
                if resolved not in metadata:
                    raise ValueError('elf_dependency_outside_guarded_closure')
        guard.require_absent('/etc/ld.so.preload')
        if guard.check()['status']!='valid': raise ValueError('required_absence_invalidated')
    return copy.deepcopy(policy),metadata


class _DirectLaunch:
    def __init__(self,record,contract,token):
        if token is not _CONTRACT_TOKEN: raise ValueError('direct_launch_not_observed')
        self._record=copy.deepcopy(record)
        self._contract=contract
        self.returncode=record['returncode']
        self.context_id=record['context_id']

    def as_record(self): return copy.deepcopy(self._record)

    def validate_scene(self,receipt):
        record=self._record
        gaps=[]
        if receipt['context_id']!=self.context_id or receipt['command_ref']!=record['command_ref'] or receipt['failure_id']!=record['failure_ref']:
            gaps.append('direct_launch_event_binding_mismatch')
        if receipt.get('version_proof_ref')!=record['version_proof_ref']:
            gaps.append('direct_launch_proof_binding_mismatch')
        if record['context_gaps']: gaps.extend(record['context_gaps'])
        gaps.extend(_contract_material_gaps(self._contract,receipt['materials']))
        return gaps


def run_guarded_direct(contract,guard,*,failure_ref,deadline,cancel):
    """Existing-runtime direct launch primitive for registered finite templates.

    This is not an automatic diagnostic/retry hook. T5 must opt in only for a
    runtime that already uses a reviewed template. All three child stdio FDs
    are explicitly DEVNULL and every other FD is closed by Popen. There is no
    preexec pause, tracee handshake, shell or inherited descriptor guess.
    """
    policy,elf=_validate_contract(contract,guard)
    if type(deadline) not in (int,float) or not math.isfinite(deadline):
        raise ValueError('invalid_direct_deadline')
    deadline=min(deadline,guard.deadline)
    checkpoint(deadline,cancel)
    cwd=Path(policy['cwd'])
    if not cwd.is_absolute() or not cwd.is_dir(): raise ValueError('contract_cwd_unavailable')
    cwdstat=cwd.stat()
    namespace=guard._mount_observation()
    started=guard.mark_started(guard.command_ref)
    gaps=[]
    null=os.open('/dev/null',os.O_RDWR|os.O_CLOEXEC)
    nullstat=os.fstat(null)
    if not stat.S_ISCHR(nullstat.st_mode) or (os.major(nullstat.st_rdev),os.minor(nullstat.st_rdev))!=(1,3):
        os.close(null)
        raise ValueError('devnull_identity_unknown')
    try:
        proc=subprocess.Popen(policy['argv'],cwd=policy['cwd'],env=policy['env'],stdin=null,stdout=null,stderr=null,
                              close_fds=True,start_new_session=True)
    finally: os.close(null)
    from .build_evidence import process_identity
    try:
        try: process=process_identity(proc.pid)
        except (OSError,ValueError):
            process={'pid':proc.pid}
            gaps.append('pid_start_ticks_unknown')
        while proc.poll() is None:
            checkpoint(deadline,cancel)
            guard.check()
            time.sleep(min(.01,max(0,deadline-time.monotonic())))
    except BaseException:
        proc.terminate()
        try: proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill();proc.wait(timeout=1)
        raise
    if proc.returncode==0: raise ValueError('no_failure_scene_for_success')
    guard.mark_failure(failure_ref)
    if namespace!=guard._mount_observation() or (cwd.stat().st_dev,cwd.stat().st_ino)!=(cwdstat.st_dev,cwdstat.st_ino):
        gaps.append('direct_root_namespace_or_cwd_changed')
    record=dict(context_id='direct-'+uuid.uuid4().hex,command_ref=guard.command_ref,failure_ref=failure_ref,
        version_proof_ref=guard.proof_id,registry_sha256=contract.registry_hash,policy_id=contract.name,
        authority_ref=policy['authority_ref'],template=policy['template'],argv=policy['argv'],cwd=policy['cwd'],
        environment=policy['env'],cwd_identity=[cwdstat.st_dev,cwdstat.st_ino],root_namespace=namespace,
        stdio={str(n):{'kind':'devnull','device':[1,3]} for n in range(3)},
        other_fds='closed_by_direct_popen',process=process,started_event=started,
        required_absences=copy.deepcopy(guard.absences),
        returncode=proc.returncode,waited_monotonic=time.monotonic(),elf_closure=elf,context_gaps=gaps)
    return _DirectLaunch(record,contract,_CONTRACT_TOKEN)
