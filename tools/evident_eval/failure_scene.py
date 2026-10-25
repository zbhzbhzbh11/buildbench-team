"""Capture retained official failure roots before cleanup; never infer shell commands."""
import ast
import copy
import json
import os
import posixpath
from pathlib import Path
import re
import shutil
import stat
import shlex
import time
from .source import sha, save

ENVIRONMENT = {'PATH','LANG','LC_ALL','LC_CTYPE','LD_LIBRARY_PATH','LIBRARY_PATH',
               'HOME','TMPDIR','TZ','SOURCE_DATE_EPOCH','HOSTNAME','PYTHONDONTWRITEBYTECODE',
               'SHELL','USER','LOGNAME','TERM','DEB_BUILD_OPTIONS','DEB_BUILD_MAINT_OPTIONS',
               'DEB_HOST_ARCH','DEB_TARGET_ARCH','CC','CXX','CFLAGS','CXXFLAGS','CPPFLAGS',
               'LDFLAGS','MAKEFLAGS','MFLAGS','MAKELEVEL','CONFIG_SITE'}


def sanitize_trace_line(line):
    match=re.search(r'execve\(("(?:[^"\\]|\\.)*"), (\[.*?\]), (\[.*\])(\)|(?= <unfinished))',line)
    if not match:return 'trace_record_unparseable\n' if 'execve(' in line else line
    try:
        program,argv,environment=(ast.literal_eval(s) for s in match.groups()[:3])
    except (ValueError,SyntaxError):return 'trace_record_unparseable\n'
    clean=[];secrets=[]
    for item in environment:
        key,_,value=item.partition('=')
        if key in ENVIRONMENT:clean.append(item)
        else:
            if value:secrets.append(value)
            clean.append(key+'=[not-retained]')
    redact_next=False;changed=False;args=[]
    for value in argv:
        hidden=redact_next or any(len(s)>8 and s in value for s in secrets)
        redact_next=bool(re.fullmatch(r'--?(?:password|token|api[-_]?key|authorization)',value,re.I))
        if hidden or re.search(r'(?:api[-_]?key|token|password)=',value,re.I):
            value='[not-retained]';changed=True
        args.append(value)
    if changed:clean.append('EVIDENT_ARGV_REDACTED=1')
    replacement='execve('+json.dumps(program)+', '+json.dumps(args)+', '+json.dumps(clean)+match[4]
    return line[:match.start()]+replacement+line[match.end():]


def parse_trace(text, initial_cwd, initial_fd_context=None, initial_namespace=None):
    processes={};failures=[];pending={}
    for line in text.splitlines():
        match=re.match(r'(?:\[pid\s+)?(\d+)\]?\s+(.*)',line)
        if not match:continue
        pid,body=match.groups()
        if '<unfinished ...>' in body:
            pending[pid]=body.split('<unfinished ...>',1)[0].rstrip();continue
        resumed=re.match(r'<\.\.\. \w+ resumed>(.*)',body)
        if resumed:
            if pid not in pending:continue
            body=pending.pop(pid)+resumed[1]
        state=processes.setdefault(pid,dict(root='/',cwd=initial_cwd,uid=0,gid=0,known=len(processes)==0,
            fds={0:(initial_fd_context,False),1:('output',False),2:('output',False)},fd_unknown=False))
        child=re.search(r'(?:clone|fork|vfork).*\)\s+=\s+(\d+)$',body)
        if child:
            processes[child[1]]=copy.deepcopy(state)
            if 'CLONE_NEW' in body:processes[child[1]]['known']=False
        opened=re.match(r'(open|openat)\((.*)\)\s+=\s+(\d+)$',body)
        if opened:
            state['fds'][int(opened[3])]=('null' if '"/dev/null"' in opened[2] else 'other','O_CLOEXEC' in opened[2])
        closed=re.match(r'close\((\d+)\)\s+=\s+0',body)
        if closed:state['fds'].pop(int(closed[1]),None)
        dup=re.match(r'(dup|dup2|dup3)\((\d+)(?:,\s*(\d+))?.*\)\s+=\s+(\d+)$',body)
        if dup:state['fds'][int(dup[4])]=(state['fds'].get(int(dup[2]),('other',False))[0],'O_CLOEXEC' in body)
        flag=re.match(r'fcntl\((\d+), F_SETFD, (.*?)\)\s+=\s+0',body)
        if flag:
            fd=int(flag[1]);state['fds'][fd]=(state['fds'].get(fd,('other',False))[0],'FD_CLOEXEC' in flag[2])
        duplicated=re.match(r'fcntl\((\d+), F_DUPFD(_CLOEXEC)?, \d+\)\s+=\s+(\d+)$',body)
        if duplicated:
            state['fds'][int(duplicated[3])]=(state['fds'].get(int(duplicated[1]),('other',False))[0],bool(duplicated[2]))
        if re.match(r'(?:pipe2?|socket(?:pair)?|close_range)\(',body) and not re.search(r'= -1\b',body):
            state['fd_unknown']=True
        if re.match(r'(?:setns|unshare|pivot_root)\(',body) or 'CLONE_NEW' in body:state['known']=False
        changed=re.match(r'(chdir|chroot)\(("(?:[^"\\]|\\.)*")\)\s+=\s+0',body)
        if changed:
            path=ast.literal_eval(changed[2]);key='cwd' if changed[1]=='chdir' else 'root'
            logical=posixpath.normpath(path if path.startswith('/') else state['cwd']+'/'+path)
            if key=='root':
                old_root=state['root'];new_root=posixpath.normpath(posixpath.join(old_root,logical.lstrip('/')))
                old_cwd=posixpath.normpath(posixpath.join(old_root,state['cwd'].lstrip('/')))
                state['root']=new_root
                if old_cwd==new_root or old_cwd.startswith(new_root+'/'):
                    relative=posixpath.relpath(old_cwd,new_root)
                    state['cwd']='/' if relative=='.' else '/'+relative
                else:
                    state['cwd_outside_root']=True
            else:
                state['cwd']=logical;state['cwd_outside_root']=False
        changed_id=re.match(r'set(?:res|re)?(uid|gid)\(([^)]+)\)\s+=\s+0',body)
        if changed_id:
            values=[int(x.strip()) for x in changed_id[2].split(',') if re.fullmatch(r'-?\d+',x.strip())]
            if values:state[changed_id[1]]=values[1] if len(values)>1 and values[1]>=0 else values[0]
        executed=re.match(r'execve\(("(?:[^"\\]|\\.)*"), (\[.*?\]), (\[.*\])\)\s+=\s+0',body)
        if executed:
            try:
                program,argv,env=(ast.literal_eval(v) for v in executed.groups())
                state['fds']={k:v for k,v in state['fds'].items() if not v[1]}
                fd_context='null' if (not state['fd_unknown'] and state['fds'].get(0,(None,False))[0]=='null' and
                    not any(fd>2 for fd in state['fds'])) else None
                environment={};unsupported=[]
                for entry in env:
                    key,_,value=entry.partition('=')
                    if key in ENVIRONMENT:environment[key]=value
                    elif key not in {'PWD','OLDPWD','SHLVL','_','TERM','DEBIAN_FRONTEND','DEB_BUILD_OPTIONS','MAKEFLAGS','MFLAGS','MAKELEVEL'}:
                        unsupported.append(key)
                state['exec']=dict(root_observed=state['known'],namespace_unknown=not state['known'],namespace_id=initial_namespace if state['known'] else None,cwd_outside_root=state.get('cwd_outside_root',False),observation_source='exec-trace',observed_pid=pid,program=program,argv=argv,cwd=state['cwd'],root=state['root'],
                    uid=state['uid'],gid=state['gid'],
                    environment_values=environment,unknown_environment_keys=unsupported,
                    fd_context=fd_context,
                    missing_context=[] if fd_context else ['standard_input_and_inherited_descriptors'],
                    context_complete=state['known'] and not unsupported and bool(fd_context))
            except (ValueError,SyntaxError,TypeError):state.pop('exec',None)
        crashed='--- SIGSEGV' in body or '--- SIGABRT' in body
        nonzero=re.match(r'exit_group\(([1-9]\d*)\)',body)
        if (crashed or nonzero) and 'exec' in state:
            value=copy.deepcopy(state['exec']);base=Path(value['program']).name
            kind='link_failure' if re.search(r'(^|-)ld(?:\.|$)|collect2',base) else ('test_crash' if crashed else None)
            if kind:
                value.update(kind=kind,exit_code=int(nonzero[1]) if nonzero else None,signal='SIGSEGV' if 'SIGSEGV' in body else ('SIGABRT' if crashed else None))
                if value not in failures:failures.append(value)
    return failures


def resolve_build_identity(argv0, trusted_identity, observed_image=None):
    if 'image' in trusted_identity and (trusted_identity['image']!='sha256:593013328b8b8bfb1a399da4b1b0b68ad979fd289fe3373575cc578e06c9b641' or observed_image!=trusted_identity['image']):
        raise ValueError('build_image_identity_mismatch')
    path=Path(argv0).resolve(strict=True)
    expected=Path(trusted_identity['path']).resolve(strict=True)
    if path!=expected or sha(path)!=trusted_identity['sha256']:
        raise ValueError('build_entry_identity_mismatch')
    return dict(original_argv0=str(argv0),canonical_argv0=str(path),sha256=trusted_identity['sha256'],image=observed_image)


def map_failed_step(step, outer):
    outer=Path(outer).resolve(strict=True)
    root=Path(step['root']).resolve(strict=True)
    if not root.is_relative_to(outer) or step.get('namespace_unknown') or step.get('root_observed') is not True or step.get('cwd_outside_root'):
        raise ValueError('unverified_root_mapping')
    cwd=step.get('cwd','')
    if not cwd.startswith('/') or '..' in Path(cwd).parts:
        raise ValueError('unverified_cwd_mapping')
    if not (root/cwd.lstrip('/')).resolve().is_relative_to(root):
        raise ValueError('escaping_cwd')
    value=copy.deepcopy(step)
    value['root_binding']=dict(root_id='process-root',outer_relative=root.relative_to(outer).as_posix(),relative_cwd=cwd.lstrip('/'),observation_root=str(root),namespace_id=step.get('namespace_id'),observed_pid=step.get('observed_pid'),observation_source=step.get('observation_source'))
    return value


def export_scene(root, output, steps, identity, quota=2*1024**3, *, seconds=120, cancel=lambda:False):
    started=time.monotonic();deadline=started+seconds
    outer,output=Path(root).resolve(),Path(output).resolve()
    if output.is_relative_to(outer):raise ValueError('scene_output_inside_input')
    output.mkdir(parents=True,exist_ok=False)
    receipt=dict(identity,schema_version=3,status='unavailable',reason='missing_actual_failed_step',complete=False,files=[],directories=[],steps=[],bytes=0,excluded=[])
    def check():
        if cancel():raise ValueError('scene_cancelled')
        if time.monotonic()>=deadline:raise TimeoutError('scene_deadline_exhausted')
    try:
        check()
        if not steps:raise ValueError('missing_actual_failed_step')
        mapped=[map_failed_step(s,outer) for s in steps]
        if any('trace_truncated' in s.get('missing_context',[]) for s in mapped):raise ValueError('trace_truncated')
        roots={s['root'] for s in mapped}
        if len(roots)!=1:raise ValueError('ambiguous_process_roots')
        root=Path(mapped[0]['root']).resolve()
        receipt['root_binding']=mapped[0]['root_binding']
        for n,s in enumerate(mapped):
            s['step_id']='failure-'+str(n+1)
            if any(a.startswith('@') for a in s['argv']):
                s['context_complete']=False;s.setdefault('missing_context',[]).append('response_file_expansion_not_attested')
        receipt['steps']=mapped
        if any(not s.get('context_complete') for s in mapped):raise ValueError('incomplete_step_context')
        # Only mount-attested virtual trees or explicitly frozen runtime policy.
        virtual=set()
        mountinfo=Path('/proc/self/mountinfo')
        if mountinfo.exists():
            for line in mountinfo.read_text().splitlines():
                parts=line.split()
                if len(parts)>5:
                    for name in ('dev','proc','sys'):
                        if parts[4]==str(root/name):virtual.add(name)
        for name in identity.get('virtual_roots',[]):
            if identity.get('virtual_policy')!='obs-debootstrap-v1':raise ValueError('unverified_virtual_root_policy')
            if name not in ('dev','proc','sys'):raise ValueError('invalid_virtual_root_policy')
            virtual.add(name)
        snapshot=output/'rootfs';snapshot.mkdir()
        def walk_error(error):raise error
        for directory,dirs,files in os.walk(root,followlinks=False,onerror=walk_error):
            dirs.sort();files.sort()
            check();parent=Path(directory);relative=parent.relative_to(root)
            target=snapshot/relative;target.mkdir(exist_ok=True)
            info=parent.stat()
            receipt['directories'].append(dict(path=relative.as_posix(),mode=stat.S_IMODE(info.st_mode),uid=info.st_uid,gid=info.st_gid))
            for name in list(dirs)+files:
                check();source=parent/name;dest=target/name;rel=source.relative_to(root).as_posix()
                if rel in virtual:
                    receipt['excluded'].append(dict(path=rel,reason='confirmed_virtual_root'))
                    if name in dirs:dirs.remove(name)
                    continue
                info=source.lstat()
                receipt['failure']=dict(root_id='process-root',path=rel,mode=info.st_mode,rdev=info.st_rdev,type='fifo' if stat.S_ISFIFO(info.st_mode) else 'socket' if stat.S_ISSOCK(info.st_mode) else 'device' if stat.S_ISCHR(info.st_mode) or stat.S_ISBLK(info.st_mode) else 'file')
                if stat.S_ISLNK(info.st_mode):
                    scene_link_target(root,source)
                    link=os.readlink(source)
                    resolved=Path(os.path.normpath(str(root/link.lstrip('/')) if link.startswith('/') else str(source.parent/link)))
                    if not resolved.is_relative_to(root):raise ValueError('escaping_scene_link')
                    # Preserve link text for chroot; never follow while copying.
                    dest.symlink_to(link,target_is_directory=name in dirs)
                    if name in dirs:dirs.remove(name)
                    receipt['files'].append(dict(path=rel,link=link,uid=info.st_uid,gid=info.st_gid))
                elif stat.S_ISREG(info.st_mode):
                    if receipt['bytes']+info.st_size>quota:raise OverflowError('scene_quota_exceeded')
                    import hashlib
                    def bounded_hash(path):
                        digest=hashlib.sha256()
                        with path.open('rb') as stream:
                            while True:
                                check();chunk=stream.read(1024*1024)
                                if not chunk:break
                                digest.update(chunk)
                        return digest.hexdigest()
                    before_hash=bounded_hash(source);check()
                    with source.open('rb') as src,dest.open('wb') as dst:
                        while True:
                            check();data=src.read(1024*1024)
                            if not data:break
                            if receipt['bytes']+len(data)>quota:raise OverflowError('scene_quota_exceeded')
                            dst.write(data);receipt['bytes']+=len(data)
                    after=source.stat()
                    if (info.st_size,info.st_mtime_ns,info.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino):raise ValueError('scene_input_changed')
                    if before_hash!=bounded_hash(dest) or before_hash!=bounded_hash(source):raise ValueError('scene_input_changed')
                    check();shutil.copystat(source,dest)
                    receipt['files'].append(dict(path=rel,bytes=info.st_size,sha256=before_hash,mode=stat.S_IMODE(info.st_mode),uid=info.st_uid,gid=info.st_gid))
                elif not stat.S_ISDIR(info.st_mode):raise ValueError('unsupported_scene_file_type')
        check();receipt.pop('failure',None);receipt.update(status='retained',reason=None,complete=True)
    except (OSError,ValueError,OverflowError) as error:
        receipt.update(status='unavailable',reason=str(error),complete=False)
    receipt['rootfs_inventory_sha256']=__import__('hashlib').sha256(json.dumps(receipt['files'],sort_keys=True).encode()).hexdigest()
    receipt['capture_elapsed_seconds']=time.monotonic()-started
    save(output/'diagnostic-scene.json',receipt)
    return receipt


def observe_build_launch(trace_text, entry):
    """The traced target's PID/exit, never the tracer's return code."""
    pids=set();exits={};entry_exec_count=0
    names={entry['original_argv0'],entry['canonical_argv0']}
    for line in trace_text.splitlines():
        match=re.match(r'(?:\[pid\s+)?(\d+)\]?\s+(.*)',line)
        if not match:continue
        pid,body=match.groups()
        execution=re.match(r'execve\(("(?:[^"\\]|\\.)*"),.*\)\s+=\s+0$',body)
        if execution and ast.literal_eval(execution[1]) in names:pids.add(pid);entry_exec_count+=1
        end=re.match(r'\+\+\+ exited with (\d+) \+\+\+',body)
        if end:exits[pid]=int(end[1])
    target_exit=exits.get(next(iter(pids))) if len(pids)==1 else None
    return dict(state='started' if pids else 'unknown',build_starts=len(pids) if pids else None,entry_exec_count=entry_exec_count if pids else None,start_count_semantics='distinct_target_processes; same-process reexec recorded separately',
                build_exit_code=target_exit,observation_basis='target_exec_and_exit' if target_exit is not None else 'target_exit_unobserved')


def install_official_hooks(cli, identity, native_tools):
    # Compatibility entry only; global subprocess replacement is retired.
    from .layered_official import install_official_hooks as install
    return install(cli, identity, native_tools)


def scene_link_target(root, source):
    """Resolve in the captured chroot, not the host namespace."""
    current=source;seen=set()
    for _ in range(40):
        if current in seen:raise ValueError('scene_link_cycle')
        seen.add(current)
        if not current.is_relative_to(root):raise ValueError('escaping_scene_link')
        # Resolve each prefix so directory symlinks cannot bypass the boundary.
        parts=current.relative_to(root).parts;prefix=root
        for index,part in enumerate(parts):
            prefix=prefix/part
            if prefix.is_symlink():
                link=os.readlink(prefix)
                base=root/link.lstrip('/') if link.startswith('/') else prefix.parent/link
                current=Path(os.path.normpath(str(base.joinpath(*parts[index+1:]))))
                break
        else:
            if not current.exists():raise ValueError('missing_scene_link_target')
            return current
    raise ValueError('scene_link_depth')


def stable_scene_identity(meta, step):
    if meta.get('schema_version')!=3 or not meta.get('complete') or meta.get('status')!='retained':
        raise ValueError('scene_identity_unavailable')
    binding=meta.get('root_binding')
    if not binding:raise ValueError('scene_binding_missing')
    step_binding=step.get('root_binding',{})
    if (not step.get('root_observed') or step.get('namespace_unknown') or not step.get('context_complete')
        or step.get('root')!=step_binding.get('observation_root')
        or step.get('cwd','').lstrip('/')!=step_binding.get('relative_cwd')
        or any(step_binding.get(k)!=binding.get(k) for k in ('root_id','outer_relative','observation_root'))
        or '..' in Path(step_binding.get('outer_relative','')).parts
        or '..' in Path(step_binding.get('relative_cwd','')).parts):
        raise ValueError('scene_binding_inconsistent')
    stable_binding={k:v for k,v in binding.items() if k not in ('observation_root','observed_pid','namespace_id')}
    stable_step={k:v for k,v in step.items() if k not in ('root','root_binding','observed_pid','namespace_id','step_id')}
    return dict(version=3,binding=stable_binding,step=stable_step,
                files=meta['files'],directories=meta['directories'],excluded=meta.get('excluded',[]),
                environment=meta.get('environment'),target=meta.get('target'),candidate_hash=meta.get('candidate_hash'),
                entry=meta.get('build_entry'),policy=meta.get('virtual_policy'))
