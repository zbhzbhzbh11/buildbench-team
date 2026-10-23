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


def parse_trace(text, initial_cwd, initial_fd_context=None):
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
        if child:processes[child[1]]=copy.deepcopy(state)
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
        changed=re.match(r'(chdir|chroot)\(("(?:[^"\\]|\\.)*")\)\s+=\s+0',body)
        if changed:
            path=ast.literal_eval(changed[2]);key='cwd' if changed[1]=='chdir' else 'root'
            state[key]=posixpath.normpath(path if path.startswith('/') else state['cwd']+'/'+path)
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
                state['exec']=dict(program=program,argv=argv,cwd=state['cwd'],root=state['root'],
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


def export_scene(root, output, steps, identity, quota=2*1024**3):
    started=time.monotonic()
    root,output=Path(root).resolve(),Path(output).resolve()
    if output.is_relative_to(root):raise ValueError('scene_output_inside_input')
    output.mkdir(parents=True,exist_ok=False)
    snapshot=output/'rootfs';snapshot.mkdir()
    receipt=dict(identity,status='unavailable',reason='missing_actual_failed_step',files=[],directories=[],steps=[],bytes=0)
    try:
        for directory,dirs,files in os.walk(root,followlinks=False):
            parent=Path(directory);relative=parent.relative_to(root)
            if str(relative) in ('proc','sys','dev'):dirs[:]=[];continue
            target=snapshot/relative;target.mkdir(exist_ok=True)
            info=parent.stat()
            receipt['directories'].append(dict(path=relative.as_posix(),mode=stat.S_IMODE(info.st_mode),uid=info.st_uid,gid=info.st_gid))
            for name in list(dirs)+files:
                source=parent/name;dest=target/name;rel=source.relative_to(root).as_posix()
                info=source.lstat()
                if stat.S_ISLNK(info.st_mode):
                    link=os.readlink(source)
                    resolved=Path(os.path.normpath(str(root/link.lstrip('/')) if link.startswith('/') else str(source.parent/link)))
                    if not resolved.is_relative_to(root):raise ValueError('escaping_scene_link')
                    dest.symlink_to(link,target_is_directory=name in dirs)
                    if name in dirs:dirs.remove(name)
                    receipt['files'].append(dict(path=rel,link=link,uid=info.st_uid,gid=info.st_gid))
                elif stat.S_ISREG(info.st_mode):
                    if receipt['bytes']+info.st_size>quota:raise OverflowError('scene_quota_exceeded')
                    shutil.copy2(source,dest);receipt['bytes']+=info.st_size
                    receipt['files'].append(dict(path=rel,bytes=info.st_size,sha256=sha(dest),mode=stat.S_IMODE(info.st_mode),uid=info.st_uid,gid=info.st_gid))
                elif not stat.S_ISDIR(info.st_mode):
                    raise ValueError('unsupported_scene_file_type')
        for n,step in enumerate(steps):
            if Path(step['root']).resolve()!=root:continue
            value=copy.deepcopy(step);value['step_id']='failure-'+str(n+1)
            if any(a.startswith('@') for a in value['argv']):
                value['context_complete']=False
                value.setdefault('missing_context',[]).append('response_file_expansion_not_attested')
            receipt['steps'].append(value)
        if receipt['steps']:receipt.update(status='retained',reason=None)
    except (OSError,ValueError,OverflowError) as error:
        receipt.update(status='unavailable',reason=str(error),complete=False)
    else:receipt['complete']=True
    receipt['rootfs_inventory_sha256']=__import__('hashlib').sha256(json.dumps(receipt['files'],sort_keys=True).encode()).hexdigest()
    receipt['capture_elapsed_seconds']=time.monotonic()-started
    save(output/'diagnostic-scene.json',receipt)
    return receipt


def install_official_hooks(cli, identity, native_tools):
    """Runtime overlay in a NEW frozen launcher, leaving upstream files unchanged."""
    original_eval=cli._evaluate_workspace
    original_popen=cli.subprocess.Popen if hasattr(cli,'subprocess') else None
    import subprocess
    popen=subprocess.Popen
    context={}
    def traced_popen(argv,*args,**kwargs):
        if context and isinstance(argv,(list,tuple)) and argv and argv[0]=='/usr/bin/build':
            stdin=kwargs.get('stdin')
            inherited_null=stdin is None and Path('/proc/self/fd/0').resolve()==Path('/dev/null')
            context['fd_context']='null' if (stdin==subprocess.DEVNULL or inherited_null) and kwargs.get('close_fds',True) and not kwargs.get('pass_fds') else None
            sink=Path(__file__).with_name('trace_sink.py')
            destination='|'+shlex.join(['/usr/bin/python3','-B',str(sink),str(context['trace'])])
            argv=[*native_tools,'-f','-v','-s','65536','-e','trace=execve,chdir,chroot,clone,fork,vfork,exit_group,setuid,setgid,setresuid,setresgid,setreuid,setregid,open,openat,close,dup,dup2,dup3,fcntl,pipe,pipe2,socket,socketpair,close_range',
                  '-o',destination,*argv]
        return popen(argv,*args,**kwargs)
    def evaluate(invocation,manifest,workspace,*args,**kwargs):
        trace=invocation.output_dir/'exec-trace.log';context['trace']=trace
        subprocess.Popen=traced_popen
        try:result=original_eval(invocation,manifest,workspace,*args,**kwargs)
        finally:
            subprocess.Popen=popen;fd_context=context.get('fd_context');context.clear()
        if getattr(result,'build_exit_code',None) not in (None,0):
            try:
                trace_text=trace.read_text(errors='replace') if trace.exists() else ''
                steps=parse_trace(trace_text,str(workspace.root),fd_context)
                if 'trace_truncated_text_limit' in trace_text:
                    for step in steps:
                        step['context_complete']=False;step.setdefault('missing_context',[]).append('trace_truncated')
                log=invocation.output_dir/'build.log'
                text=log.read_text(errors='replace') if log.is_file() else ''
                signatures=[line.strip() for line in text.splitlines() if re.search(r'assertion.*failed|Assertion.*failed|undefined reference|internal error',line)]
                for step in steps:
                    if step['kind']=='link_failure':step['expected_signatures']=signatures[-20:]
                meta=dict(identity,case_id=manifest.case_id,target=manifest.build.architecture)
                export_scene(workspace.build_root,invocation.output_dir/'failure-scene',steps,meta,identity.get('scene_quota',2*1024**3))
            except Exception as exc:
                save(invocation.output_dir/'failure-scene-error.json',dict(status='unavailable',reason=type(exc).__name__))
        return result
    cli._evaluate_workspace=evaluate
