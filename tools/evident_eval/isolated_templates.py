"""Fixed host templates with namespaces; no package configure/make execution."""
import os
from pathlib import Path
import re
import shlex
import shutil
import tempfile
import time
import uuid
import subprocess
from .diagnostic_runner import run_bounded
from .child_environment import child_environment


def run_isolated_tree(command,workspace,limits,mounts=(),cancel=lambda:False,container_limits=None,*,image=None,docker_host=None):
    """Outer cgroup bounds the whole tree; inner bwrap removes host capabilities."""
    image=image or os.environ.get('EVIDENT_DIAGNOSTIC_IMAGE','')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}',image):raise ValueError('pinned_diagnostic_image_required')
    docker=['docker','--host',docker_host or os.environ.get('DOCKER_HOST','unix:///run/buildbench-official10/docker.sock')]
    name='evident-offline-diag-'+uuid.uuid4().hex
    config=container_limits or dict(memory='8g',pids=512)
    args=[*docker,'run','--rm','--pull=never','--network=none','--privileged',
        '--name',name,'--cpus=2','--cpuset-cpus=0,2','--memory='+config['memory'],
        '--pids-limit='+str(config['pids'])]
    for path in dict.fromkeys(str(Path(p).resolve()) for p in mounts):
        args+=['--mount','type=bind,src='+path+',dst='+path]
    args+=['--entrypoint',command[0],image,*command[1:]]
    try:
        result=run_bounded(args,workspace,limits,cancel)
    finally:
        removed=subprocess.run([*docker,'rm','-f',name],capture_output=True,timeout=8,env=child_environment())
        if removed.returncode and b'No such container' not in removed.stderr:
            raise RuntimeError('diagnostic_container_cleanup_unconfirmed')
    result.update(container_image=image,tree_limits=dict(cpu='2',affinity='0,2',**config),container_name=name)
    return result


def isolated_run(workspace, argv, output, seconds, cancel=lambda:False):
    if not shutil.which('bwrap'):raise ValueError('bubblewrap_unavailable')
    workspace,output=Path(workspace).resolve(),Path(output).resolve()
    output.mkdir(parents=True,exist_ok=True)
    command=['bwrap','--unshare-all','--die-with-parent','--new-session','--cap-drop','ALL']
    for path in ('/usr','/bin','/lib','/lib64'):
        if Path(path).exists():command+=['--ro-bind',path,path]
    if Path('/etc/alternatives').exists():command+=['--ro-bind','/etc/alternatives','/etc/alternatives']
    command+=['--proc','/proc','--dev','/dev','--tmpfs','/tmp',
              '--bind',str(workspace),'/work','--chdir','/work','--clearenv',
              '--setenv','PATH','/usr/bin:/bin','--setenv','HOME','/tmp',
              '--setenv','LC_ALL','C','--',*argv]
    result=run_isolated_tree(command,workspace,dict(output=output,quota_root=output,
        text_limit=16*1024**2,scene_limit=2*1024**3,seconds=seconds),[workspace],cancel)
    result.update(log_path=str(output/'process.log'),isolation='bubblewrap-unshare-all',
                  template_version='1',requested_argv=argv)
    return result


def automake_check(repo, seconds):
    repo=Path(repo)
    unknown=dict(result='unknown',disposition='advise',check_scope='Automake variable assignment and literal includes')
    if not (repo/'configure.ac').is_file() or not (repo/'Makefile.am').is_file():
        return dict(unknown,reason='missing_precondition')
    if not all(shutil.which(t) for t in ('automake','aclocal','bwrap')):
        return dict(unknown,reason='tool_unavailable')
    # Parse assignments with Automake itself, under a fixed generated scaffold.
    # Do not expand or execute the package's autoconf macros/project hooks.
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp);work=root/'work';work.mkdir();pending=['Makefile.am'];seen=set()
        while pending:
            relative=pending.pop()
            if relative in seen:continue
            seen.add(relative);source=repo/relative
            if source.is_symlink() or not source.resolve().is_relative_to(repo.resolve()) or not source.is_file():
                return dict(unknown,reason='include_precondition_unavailable')
            text=source.read_text()
            for value in re.findall(r'^\s*(?:-?include)\s+(.+)$',text,re.M):
                if not re.fullmatch(r'[A-Za-z0-9_./-]+',value.strip()):return dict(unknown,reason='dynamic_include_unsupported')
                pending.append(value.strip())
            dest=work/relative;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_text(text)
        (work/'configure.ac').write_text('AC_INIT([evident-check],[1])\nAM_INIT_AUTOMAKE([foreign])\nAC_CONFIG_FILES([Makefile])\nAC_OUTPUT\n')
        start=time.monotonic()
        first=isolated_run(work,['aclocal'],root/'aclocal',max(.01,seconds-2))
        if first['exit_code']!=0:return dict(unknown,reason='scaffold_precondition_unavailable',output=Path(first['log_path']).read_text())
        left=seconds-(time.monotonic()-start)-1
        if left<=0:return dict(unknown,reason='budget_insufficient')
        second=isolated_run(work,['automake','--foreign','--add-missing','--copy'],root/'automake',left)
        text=Path(second['log_path']).read_text(errors='replace')
        definitive=bool(re.search(r"must be set with ['\"=]|before using ['\"]?\+=|(?:\+=).*before",text))
        # A generated scaffold cannot disprove definitions supplied by project macros.
        original=(repo/'configure.ac').read_text(errors='replace')
        macros=set(re.findall(r'\b([A-Z][A-Z0-9_]+)\s*\(',original))
        supported={'AC_INIT','AM_INIT_AUTOMAKE','AC_CONFIG_FILES','AC_OUTPUT'}
        if definitive and (macros-supported or re.search(r'\b(?:m4_include|m4_sinclude)\s*\(',original)):
            return dict(unknown,reason='project_definitions_not_in_scaffold',output=text,
                        not_checked=sorted(macros-supported))
        return dict(unknown,result='fail' if definitive else ('pass' if second['exit_code']==0 else 'unknown'),
                    disposition='block' if definitive else ('proceed' if second['exit_code']==0 else 'advise'),
                    reason='confirmed_assignment_error' if definitive else (None if second['exit_code']==0 else 'unverified_project_conditions'),
                    output=text,actual_argv=second['requested_argv'],elapsed_seconds=time.monotonic()-start,
                    not_checked=['project hooks','configure execution','conditional definitions','full build'])


def native_diagnostic(scene, step, output, seconds):
    scene=Path(scene).resolve();program=Path(step['program'])
    if program.is_absolute() or '..' in program.parts:raise ValueError('program_must_be_scene_relative')
    target=scene/program
    if target.is_symlink() or not target.is_file():raise ValueError('program_unavailable')
    argv=step['argv']
    if step['kind']=='test_crash':
        if not shutil.which('gdb'):
            return dict(status='unavailable',reason='gdb_unavailable',reproduction_status='unknown',exit_code=None)
        command=['gdb','--nh','--nx','--batch','-ex','set auto-load off',
            '-ex','set debuginfod enabled off','-ex','set startup-with-shell off',
            '-ex','set print elements 64','-ex','set max-value-size 4096',
            '-ex','file /work/'+program.as_posix(),'-ex','set args '+shlex.join(argv[1:]),
            '-ex','run','-ex','thread apply all bt full','-ex','info sharedlibrary']
    elif step['kind']=='link_failure':command=['/work/'+program.as_posix(),*argv[1:]]
    else:raise ValueError('unsupported_kind')
    result=isolated_run(scene,command,output,seconds)
    text=Path(result['log_path']).read_text(errors='replace')
    if step['kind']=='test_crash':
        crashed=bool(re.search(r'Program received signal SIG(?:SEGV|ABRT)',text))
        if 'ptrace: Operation not permitted' in text or 'ptrace: Function not implemented' in text:
            result.update(status='execution_failed',reason='ptrace_unavailable',reproduction_status='unknown')
        elif result['status']=='observed':result['reproduction_status']='reproduced' if crashed else 'not_reproduced'
    elif result['status']=='execution_failed' and result['reason']=='process_exit_nonzero':
        result.update(status='observed',reproduction_status='reproduced')
    return result
