"""Use installed Debian tools, or a pinned local tools image on Windows."""
import os
import re
import shutil
import subprocess
from pathlib import Path

# Build/export on Linux storage: dpkg-source's chmod-on-open compressed stream
# is not supported by Docker Desktop's Windows shared filesystem. Copy back
# only changed/new outputs; input files remain untouched.
SOURCE_BRIDGE = '''import filecmp, json, os, pathlib, shutil, stat, subprocess, sys, tempfile
host=pathlib.Path('/host')
with tempfile.TemporaryDirectory() as directory:
    work=pathlib.Path(directory)/'work'
    shutil.copytree(host,work,symlinks=True)
    args=[str(work)+a[5:] if a.startswith('/host/') else a for a in sys.argv[1:]]
    modes=work/'.evident-source-modes.json'
    if '-b' in args and modes.is_file() and os.environ.get('EVIDENT_SHARED_FILESYSTEM_MODES')=='1':
        tree=work/'repo'
        for relative,mode in json.loads(modes.read_text()).items():
            path=pathlib.PurePosixPath(relative)
            if path.is_absolute() or '..' in path.parts or type(mode)!=int or not 0<=mode<=0o7777:
                raise ValueError('invalid_source_mode_record')
            target=tree/path
            if target.is_file() and not target.is_symlink():
                if not target.resolve().is_relative_to(tree.resolve()):raise ValueError('source_mode_path_escape')
                target.chmod(mode)
    proc=subprocess.run(args,cwd=work)
    if proc.returncode==0 and '-x' in args:
        tree=pathlib.Path(args[-1])
        if not tree.is_absolute():tree=work/tree
        modes.write_text(json.dumps({p.relative_to(tree).as_posix():stat.S_IMODE(p.stat().st_mode) for p in tree.rglob('*') if p.is_file() and not p.is_symlink()}))
    shared_modes=os.environ.get('EVIDENT_SHARED_FILESYSTEM_MODES')=='1'
    directories=[]
    for source in work.rglob('*'):
        relative=source.relative_to(work); target=host/relative
        if any(p.is_symlink() for p in target.parents if p!=host):
            raise ValueError('host_tool_output_symlink')
        if source.is_symlink():
            if not target.exists() and not target.is_symlink():
                target.parent.mkdir(parents=True,exist_ok=True); target.symlink_to(os.readlink(source))
        elif source.is_dir():
            if target.is_symlink():raise ValueError('host_tool_output_symlink')
            target.mkdir(parents=True,exist_ok=True)
            directories.append((source,target))
        elif source.is_file():
            if target.is_symlink():raise ValueError('host_tool_output_symlink')
            changed=not target.is_file() or not filecmp.cmp(source,target,shallow=False)
            mode_changed=not shared_modes and target.is_file() and stat.S_IMODE(source.stat().st_mode)!=stat.S_IMODE(target.stat().st_mode)
            if changed:
                target.parent.mkdir(parents=True,exist_ok=True)
                if shared_modes:shutil.copyfile(source,target)
                else:shutil.copy2(source,target)
            elif mode_changed:shutil.copystat(source,target)
    if not shared_modes:
        for source,target in sorted(directories,key=lambda pair:len(pair[0].parts),reverse=True):
            if target.is_symlink() or any(p.is_symlink() for p in target.parents if p!=host):raise ValueError('host_tool_output_symlink')
            shutil.copystat(source,target)
    sys.exit(proc.returncode)
'''


def tool_command(argv, cwd):
    if shutil.which(argv[0]):
        return argv
    image = os.environ.get('EVIDENT_HOST_TOOLS_IMAGE', '')
    if not re.fullmatch(r'sha256:[a-fA-F0-9]{64}', image):
        raise ValueError('debian_host_tools_unavailable_set_pinned_EVIDENT_HOST_TOOLS_IMAGE')
    if argv[0] not in ('dpkg-source', 'dpkg-deb'):
        raise ValueError('unsupported_host_tool')
    root = Path(cwd).resolve()
    converted = []
    for value in argv:
        path = Path(value)
        if path.is_absolute():
            try:
                value = '/host/' + path.resolve().relative_to(root).as_posix()
            except ValueError:
                raise ValueError('host_tool_path_outside_workspace')
        converted.append(value)
    mode = 'ro' if argv[0] == 'dpkg-deb' else 'rw'
    command = ['docker', 'run', '--rm', '--pull', 'never', '--network', 'none',
            '--platform', 'linux/amd64', '--cpus', '1', '--memory', '1g',
            '--pids-limit', '256', '-v', str(root) + ':/host:' + mode,
            '-w', '/host']
    if os.name=='nt':
        command[2:2]=['-e','EVIDENT_SHARED_FILESYSTEM_MODES=1']
    if os.name!='nt' and hasattr(os,'getuid'):
        command[2:2]=['--user',str(os.getuid())+':'+str(os.getgid())]
    if argv[0] == 'dpkg-source':
        return command + ['--entrypoint', 'python3', image, '-c', SOURCE_BRIDGE, *converted]
    return command + ['--entrypoint', argv[0], image, *converted[1:]]


def run_tool(argv, cwd=None, **kwargs):
    if cwd is None:
        paths = [Path(arg) for arg in argv[1:] if Path(arg).is_absolute()]
        if not paths:
            raise ValueError('host_tool_requires_workspace')
        cwd = paths[0].parent
    return subprocess.run(tool_command(argv, cwd), cwd=cwd, **kwargs)

