"""Diagnostics against the exact retained chroot, in a private namespace."""
import copy
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import tempfile
import threading
import time
import uuid
import signal
from .diagnostic_runner import digest, run_bounded, physical_bytes
from .source import sha, save


class DiagnosticDeadline(BaseException):pass
class DiagnosticCancelled(BaseException):pass


class RetainedDiagnostics:
    def __init__(self,output,tools_root,environment,quota=2*1024**3,max_seconds=120):
        self.output=Path(output);self.output.mkdir(parents=True,exist_ok=True)
        self.tools=Path(tools_root);self.environment=environment;self.quota=quota
        self.max_seconds=min(120,max_seconds)
        self.state_path=self.output/'state.json';self.scenes={};self.gaps={};self.lock=threading.RLock()
        self.state=json.loads(self.state_path.read_text()) if self.state_path.exists() else dict(runs=0,cache={})

    def register(self,receipt):
        receipt=Path(receipt);meta=json.loads(receipt.read_text())
        if meta.get('environment')!=self.environment or not meta.get('complete') or meta.get('status')!='retained':return
        for step in meta['steps']:
            step_id=meta['build_id']+':'+step['step_id']
            if not step.get('context_complete') or step.get('fd_context')!='null':
                self.gaps[step_id]=dict(origin=meta['origin'],missing=step.get('missing_context') or ['descriptor_context_not_supported'])
                continue
            root=receipt.parent/'rootfs'
            from .failure_scene import scene_link_target
            try:program=scene_link_target(root,root/step['program'].lstrip('/'))
            except ValueError:
                self.gaps[step_id]=dict(origin=meta['origin'],missing=['program_material_unavailable']);continue
            expected={'amd64':62,'x86_64':62,'arm64':183,'aarch64':183}.get(meta.get('target'))
            reason=None
            if not program.is_relative_to(root.resolve()) or not program.is_file():reason='program_material_unavailable'
            else:
                with program.open('rb') as stream:header=stream.read(20)
                machine=int.from_bytes(header[18:20],'little' if len(header)>5 and header[5]==1 else 'big')
                if not header.startswith(b'\x7fELF') or expected is None or machine!=expected:reason='program_architecture_mismatch'
            if reason:
                self.gaps[step_id]=dict(origin=meta['origin'],missing=[reason]);continue
            self.scenes[step_id]=(receipt,meta,step)

    def capabilities(self):
        gap=self.tool_gap()
        return dict(protocol='investigation-v1',status='available' if self.scenes and not gap else 'unavailable',
            reason=gap or (None if self.scenes else 'matching_failure_scene_unavailable'),
            kinds=sorted({s[2]['kind'] for s in self.scenes.values()}),
            steps=[dict(step_id=k,kind=v[2]['kind'],candidate_hash=v[1].get('candidate_hash'),origin=v[1]['origin']) for k,v in self.scenes.items()],
            real_diagnostic_runs=self.state['runs'],unavailable_steps=self.gaps)

    def tool_gap(self):
        if not shutil.which('bwrap'):return 'isolation_unavailable'
        if not re.fullmatch(r'sha256:[0-9a-f]{64}',os.environ.get('EVIDENT_DIAGNOSTIC_IMAGE','')):return 'isolation_image_unavailable'
        try:
            pins=json.loads((self.tools/'pins.json').read_text())
            if not isinstance(pins,dict) or not pins:return 'tool_manifest_unavailable'
            if any(not isinstance(p,str) or not isinstance(h,str) or not Path(p).is_file() for p,h in pins.items()):return 'tool_unavailable'
            required={'loader'}
            for _,meta,step in self.scenes.values():
                required.add('bin/strace' if step['kind']=='link_failure' else 'bin/gdb-multiarch')
                if step['kind']=='test_crash' and meta['target'] in ('arm64','aarch64'):required.add('bin/qemu-aarch64-static')
            if any(str(self.tools/name) not in pins for name in required):return 'tool_manifest_incomplete'
            if any(sha(Path(p))!=h for p,h in pins.items()):return 'tool_identity_mismatch'
        except (OSError,ValueError,TypeError):return 'tool_manifest_unavailable'
        return None

    def request(self,request,remaining_seconds,cancel=lambda:False):
        started=time.monotonic();before=self.state['runs']
        budget=min(self.max_seconds,remaining_seconds-180) if remaining_seconds>180 else min(10,remaining_seconds-2)
        if budget<=0:return dict(status='unavailable',reason='budget_insufficient',reproduction_status='unknown',real_diagnostic_runs=0)
        if threading.current_thread() is not threading.main_thread():
            return dict(status='unavailable',reason='diagnostic_deadline_unavailable',reproduction_status='unknown',real_diagnostic_runs=0)
        prior_handler=signal.getsignal(signal.SIGALRM);prior=signal.getitimer(signal.ITIMER_REAL)
        reserve=min(10,budget/4)
        def expire(*_):raise DiagnosticDeadline()
        signal.signal(signal.SIGALRM,expire)
        limit=min(budget-reserve,prior[0]) if prior[0] else budget-reserve
        signal.setitimer(signal.ITIMER_REAL,limit)
        try:
            with self.lock:result=self._request(request,remaining_seconds,cancel)
        except DiagnosticCancelled:
            result=dict(status='cancelled',reason='request_cancelled',reproduction_status='unknown',real_diagnostic_runs=self.state['runs']-before,cumulative_runs=self.state['runs'])
        except DiagnosticDeadline:
            runs=self.state['runs']-before
            result=dict(status='timed_out' if runs else 'unavailable',reason='diagnostic_total_deadline',reproduction_status='unknown',real_diagnostic_runs=runs,cumulative_runs=self.state['runs'])
        finally:
            signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,prior_handler)
            if prior[0]:signal.setitimer(signal.ITIMER_REAL,max(.001,prior[0]-(time.monotonic()-started)),prior[1])
        result['request_elapsed_seconds']=time.monotonic()-started
        save(self.output/'last-request.json',result)
        return result

    def _request(self,request,remaining,cancel=lambda:False):
        start=time.monotonic()
        base=dict(status='unavailable',reproduction_status='unknown',real_diagnostic_runs=0,cache_hit=False)
        def reject(reason):return dict(base,reason=reason)
        def check_cancel():
            if cancel():raise DiagnosticCancelled()
        check_cancel()
        item=self.scenes.get(request.get('step_id'))
        if not item:return reject('step_unavailable')
        receipt,meta,step=item
        if request.get('kind')!=step['kind'] or request.get('purpose','diagnostic')!='diagnostic':return reject('purpose_or_kind_mismatch')
        gap=self.tool_gap()
        if gap:return reject(gap)
        root=receipt.parent/'rootfs'
        # Validate every retained physical file/link before considering cache reuse.
        for entry in meta['files']:
            check_cancel()
            path=root/entry['path']
            if 'link' in entry:
                if not path.is_symlink() or os.readlink(path)!=entry['link']:return reject('context_mismatch')
            elif not path.is_file() or path.is_symlink() or sha(path)!=entry['sha256'] or stat.S_IMODE(path.stat().st_mode)!=entry['mode']:return reject('context_mismatch')
        actual={p.relative_to(root).as_posix() for p in root.rglob('*') if not p.is_dir() or p.is_symlink()}
        if actual!={e['path'] for e in meta['files']}:return reject('undeclared_input')
        dirs={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_dir() and not p.is_symlink()}|{'.'}
        if dirs!={e['path'] for e in meta.get('directories',[])}:return reject('undeclared_input_directory')
        pins=json.loads((self.tools/'pins.json').read_text())
        if any(not Path(p).is_file() or sha(Path(p))!=h for p,h in pins.items()):return reject('tool_identity_mismatch')
        from .failure_scene import stable_scene_identity
        try:stable=stable_scene_identity(meta,step)
        except ValueError:return reject('scene_identity_unavailable')
        key=digest(dict(version=3,scene=stable,tools=pins,image=os.environ['EVIDENT_DIAGNOSTIC_IMAGE'],quota=self.quota,text_limit=16*1024**2,seconds=120))
        cached=self.state['cache'].get(key)
        if cached and Path(cached['log_path']).is_file() and sha(Path(cached['log_path']))==cached['log_sha256']:
            return dict(cached,cache_hit=True,real_diagnostic_runs=0,cumulative_runs=self.state['runs'],observation_receipt=str(receipt),observation_sha256=sha(receipt))
        if self.state['runs']>=2:return reject('diagnostic_limit_reached')
        if remaining<=180:return reject('budget_insufficient')
        used=sum(p.lstat().st_size for p in self.output.rglob('*') if p.is_file() and not p.is_symlink())
        snapshots={v[0].parent/'rootfs' for v in self.scenes.values()}
        snapshots.update(self.output.parent.glob('build-*/official-output/failure-scene/rootfs'))
        snapshot_bytes=sum(physical_bytes(p) for p in snapshots)
        if used+snapshot_bytes+meta['bytes']>self.quota:return reject('scene_quota_exceeded')
        out=self.output/uuid.uuid4().hex;out.mkdir()
        with tempfile.TemporaryDirectory(dir=out) as temp:
            def copy_checked(src,dst):
                check_cancel();value=shutil.copy2(src,dst);check_cancel();return value
            active=Path(temp)/'rootfs';shutil.copytree(root,active,symlinks=True,copy_function=copy_checked)
            try:
                for entry in meta.get('directories',[])+meta['files']:
                    check_cancel()
                    path=active/entry['path']
                    os.chown(path,entry['uid'],entry['gid'],follow_symlinks=False)
                    if not path.is_symlink() and 'mode' in entry:path.chmod(entry['mode'])
            except OSError:return reject('ownership_context_unavailable')
            scratch=active/'tmp'
            if scratch.is_symlink() or (scratch.exists() and not scratch.is_dir()):return reject('diagnostic_scratch_unavailable')
            if not scratch.exists():scratch.mkdir(mode=0o1777);scratch.chmod(0o1777)
            seconds=min(self.max_seconds,remaining-180)-min(15,self.max_seconds/4)-(time.monotonic()-start)
            if seconds<=0:return reject('budget_insufficient')
            command=self.command(active,meta,step)
            check_cancel()
            self.state['runs']+=1;save(self.state_path,self.state)
            from .isolated_templates import run_isolated_tree
            result=run_isolated_tree(command,active,dict(output=out,quota_root=self.output,scene_limit=self.quota-snapshot_bytes,
                text_limit=16*1024**2,seconds=seconds),[active,self.tools],cancel)
            text=Path(out/'process.log').read_text(errors='replace')
            reproduced=bool(re.search(r'(?:Program received signal|Program stopped).*SIG(?:SEGV|ABRT)',text))
            if step['kind']=='link_failure':
                trace=active/'tmp/evident-execution.log'
                executed=trace.is_file() and bool(re.search(r'execve\(.*\)\s+=\s+0',trace.read_text(errors='replace')))
                if executed and result['reason']=='process_exit_nonzero':result.update(status='observed',reason=None)
                reproduced=any(s in text for s in step.get('expected_signatures',[])) and executed
            if re.search(r'Connection refused|cannot resolve name|The program is not being run|Connection timed out|ptrace: Operation not permitted',text):
                result.update(status='execution_failed',reason='debugger_context_unavailable')
            result['reproduction_status']=('reproduced' if reproduced else 'not_reproduced') if result['status']=='observed' else 'unknown'
            if step['kind']=='link_failure' and result['status']=='observed' and not reproduced:
                result.update(reproduction_status='unknown',reason='original_signature_not_matched')
            allowed=set(step.get('mutable_paths',[]))
            argv=step['argv']
            if '-o' in argv and argv.index('-o')+1<len(argv):
                output=argv[argv.index('-o')+1];allowed.add(os.path.normpath(step['cwd'].lstrip('/')+'/'+output) if not output.startswith('/') else output.lstrip('/'))
            changes=[]
            for entry in meta['files']:
                p=active/entry['path']
                if entry['path'] in allowed:
                    if p.is_file() and not p.is_symlink() and sha(p)!=entry.get('sha256'):
                        changes.append(dict(path=entry['path'],sha256=sha(p),bytes=p.stat().st_size))
                    continue
                valid=(p.is_symlink() and os.readlink(p)==entry['link']) if 'link' in entry else (p.is_file() and not p.is_symlink() and sha(p)==entry['sha256'] and stat.S_IMODE(p.stat().st_mode)==entry['mode'])
                if not valid:
                    result.update(status='execution_failed',reason='context_mismatch',reproduction_status='unknown');break
            declared={entry['path'] for entry in meta['files']}
            for path in active.rglob('*'):
                relative=path.relative_to(active).as_posix()
                if path.is_dir() and not path.is_symlink():continue
                if relative not in declared and relative not in allowed and not relative.startswith(('tmp/','var/tmp/')):
                    result.update(status='execution_failed',reason='undeclared_output',reproduction_status='unknown');break
        result.update(request_id=out.name,log_path=str(out/'process.log'),log_sha256=sha(out/'process.log'),
            identity=sha(receipt),candidate_hash=meta['candidate_hash'],origin=meta['origin'],
            actual_argv=step['argv'],cwd=step['cwd'],purpose='diagnostic',template_version='1',
            changes=changes,real_diagnostic_runs=1,cumulative_runs=self.state['runs'],cache_hit=False)
        save(out/'result.json',result)
        if result['status']=='observed':self.state['cache'][key]=result
        save(self.state_path,self.state)
        return result

    def command(self,active,meta,step):
        command=['bwrap','--unshare-all','--die-with-parent','--new-session','--cap-drop','ALL',
            '--uid',str(step.get('uid',0)),'--gid',str(step.get('gid',0)),
            '--bind',str(active),'/','--ro-bind',str(self.tools),'/.evident-tools',
            '--proc','/proc','--dev','/dev','--chdir',step['cwd'],'--clearenv']
        for key,value in step['environment_values'].items():command+=['--setenv',key,value]
        if step['kind']=='link_failure':return [*command,'--','/.evident-tools/loader','--library-path','/.evident-tools/lib',
            '/.evident-tools/bin/strace','-f','-s','65536','-e','trace=execve','-o','/tmp/evident-execution.log',step['program'],*step['argv'][1:]]
        debugger=['/.evident-tools/loader','--library-path','/.evident-tools/lib',
            '/.evident-tools/bin/gdb-multiarch','--nh','--nx','--batch','--se='+step['program'],
            '--data-directory=/.evident-tools/share/gdb',
            '-ex','set auto-load off','-ex','set debuginfod enabled off','-ex','set startup-with-shell off',
            '-ex','set print elements 64','-ex','set max-value-size 4096']
        if meta['target'] in ('arm64','aarch64'):
            qemu=['/.evident-tools/bin/qemu-aarch64-static','-g','12345',step['program'],*step['argv'][1:]]
            debug=[*debugger,'-ex','set sysroot /','-ex','target remote 127.0.0.1:12345','-ex','continue',
                   '-ex','thread apply all bt full','-ex','info sharedlibrary']
            script=shlex.join(qemu)+' & child=$!; trap \'kill "$child" 2>/dev/null || :\' EXIT; sleep 0.1; PYTHONHOME=/.evident-tools/python '+shlex.join(debug)
            return [*command,'--','/bin/sh','-c',script]
        return [*command,'--setenv','PYTHONHOME','/.evident-tools/python','--',*debugger,
                '-ex','unset environment PYTHONHOME','-ex','set args '+shlex.join(step['argv'][1:]),'-ex','run',
                '-ex','thread apply all bt full','-ex','info sharedlibrary']
