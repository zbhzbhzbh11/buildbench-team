"""Consumer of independently authorized v4 scenes; never registers contracts."""
import hashlib,json,os,re,signal,stat,tempfile,threading,time,uuid
from pathlib import Path
from .source import sha
from .diagnostic_runner import digest,physical_bytes,local
from .retained_diagnostics import RetainedDiagnostics,DiagnosticDeadline
from .scene_freeze import replay_permitted
from .version_proof import _registered_policy

QUOTA=2*1024**3

def template(service,meta,verify_tools=True):
    contract=service.contracts.get(meta.get('command_ref'))
    if not replay_permitted(meta,contract=contract):raise ValueError('trusted_replay_contract_or_failure_version_unavailable')
    policy=_registered_policy(contract)
    if not isinstance(service.diagnostic_image,str) or not re.fullmatch(r'sha256:[0-9a-f]{64}',service.diagnostic_image):
        raise ValueError('named_diagnostic_image_required')
    if not service.docker_host.startswith('unix:///'):raise ValueError('local_diagnostic_socket_required')
    kind={'reviewed-static-no-input-v1':'process_crash','reviewed-ld-object-rsp-v1':'link_failure'}.get(policy['template'])
    if kind is None:raise ValueError('unsupported_registered_template')
    step=dict(kind='test_crash' if kind=='process_crash' else kind,program=policy['argv'][0],
        argv=policy['argv'],cwd=policy['cwd'],environment_values=policy['env'])
    helper=object.__new__(RetainedDiagnostics);helper.tools=service.tools
    helper.scenes={'selected':(None,{'target':'amd64'},step)}
    if verify_tools:
        pins=json.loads((service.tools/'pins.json').read_text())
        required={str(service.tools/name) for name in ('loader','bin/strace' if kind=='link_failure' else 'bin/gdb-multiarch')}
        if not isinstance(pins,dict) or not required.issubset(pins):raise ValueError('tool_manifest_incomplete')
        if any(not Path(p).is_file() or sha(Path(p))!=h for p,h in pins.items()):raise ValueError('tool_identity_mismatch')
    return kind,policy,step,helper

def verify(scene,check,destination=None):
    receipt,meta,recorded=scene
    check()
    if receipt.is_symlink() or sha(receipt)!=recorded:raise ValueError('scene_receipt_changed')
    parent=receipt.parent.resolve();paths=set()
    for item in meta['materials']:
        check();logical=Path(item['path'])
        if not logical.is_absolute() or '..' in logical.parts or str(logical) in paths:raise ValueError('material_path')
        paths.add(str(logical));source=Path(item['fixed_copy'])
        if not source.is_absolute() or not source.resolve().is_relative_to(parent):raise ValueError('fixed_copy_escape')
        if any(p.is_symlink() for p in (source,*source.parents) if p.is_relative_to(parent)):raise ValueError('fixed_copy_symlink')
        fd=os.open(source,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb',buffering=0) as stream:
            before=os.fstat(stream.fileno());expected=item['bytes']
            if type(expected) is not int or not 0<=expected<=QUOTA or not stat.S_ISREG(before.st_mode) or before.st_size!=expected:
                raise ValueError('fixed_copy_size_or_type')
            target=None;output=None
            try:
                if destination is not None:
                    target=local(destination,str(logical).lstrip('/'));target.parent.mkdir(parents=True,exist_ok=True)
                    output=target.open('xb')
                else:output=None
                h=hashlib.sha256();size=0
                while True:
                    check();data=stream.read(min(1024**2,expected-size+1))
                    if not data:break
                    h.update(data);size+=len(data)
                    if size>expected:raise ValueError('fixed_copy_grew')
                    if output:output.write(data)
                after=os.fstat(stream.fileno())
                if ((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=
                    (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns) or
                    size!=expected or h.hexdigest()!=item['sha256']):raise ValueError('fixed_copy_changed')
            finally:
                if output:output.close()
            if target is not None:target.chmod(item['mode'] & 0o777)
    check()

def execute(service,scene,request,remaining,cancel,base):
    started=time.monotonic();budget=min(120.,remaining-180.)
    if budget<=0:return dict(base,reason='budget_insufficient')
    if threading.current_thread() is not threading.main_thread():return dict(base,reason='diagnostic_deadline_unavailable')
    deadline=started+budget-10
    def check():
        if cancel():raise InterruptedError('request_cancelled')
        if time.monotonic()>=deadline:raise TimeoutError('diagnostic_total_deadline')
    prior=signal.getsignal(signal.SIGALRM);timer=signal.getitimer(signal.ITIMER_REAL)
    def expire(*args):raise DiagnosticDeadline()
    signal.signal(signal.SIGALRM,expire);signal.setitimer(signal.ITIMER_REAL,max(.001,min(budget-10,timer[0]) if timer[0] else budget-10))
    before_runs=service.state['runs']
    try:
        check();receipt,meta,recorded=scene
        if request.get('expected_identity')!=meta['identity']:raise ValueError('scene_identity_required_or_mismatch')
        kind,policy,step,helper=template(service,meta)
        if base['kind']!=kind or request.get('purpose','diagnostic')!='diagnostic':raise ValueError('purpose_or_kind_mismatch')
        verify(scene,check)
        pins=json.loads((service.tools/'pins.json').read_text())
        key=digest(dict(receipt=recorded,identity=meta['identity'],policy=policy,tools=pins,capture_policy=service.capture_policy,
            image=service.diagnostic_image,quota=QUOTA,text_limit=16*1024**2,seconds=120))
        cached=service.state['cache'].get(key)
        if cached and not Path(cached['log_path']).is_symlink() and Path(cached['log_path']).resolve().is_relative_to(service.output.resolve()) and Path(cached['log_path']).is_file() and sha(Path(cached['log_path']))==cached['log_sha256']:
            return dict(cached,cache_hit=True,real_diagnostic_runs=0,cumulative_runs=service.state['runs'],
                observation_receipt=str(receipt),observation_sha256=recorded)
        if service.state['runs']>=2:raise ValueError('diagnostic_limit_reached')
        retained=sum(v[1].get('copied_bytes',0)+v[1].get('metadata_reserved_bytes',0) for v in service.scenes.values())
        service.output.mkdir(parents=True,exist_ok=True)
        if retained+physical_bytes(service.output)+meta['copied_bytes']+16*1024**2+65536>QUOTA:raise ValueError('scene_quota_exceeded')
        out=service.output/uuid.uuid4().hex;out.mkdir()
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            active=Path(tmp)/'root';active.mkdir();verify(scene,check,active)
            for name in ('tmp','output'): (active/name).mkdir(exist_ok=True)
            (active/'tmp').chmod(0o1777)
            command=helper.command(active,{'target':'amd64'},step);check()
            service.state['runs']+=1
            from .isolated_templates import run_isolated_tree
            result=run_isolated_tree(command,active,dict(output=out,quota_root=service.output,
                scene_limit=QUOTA-retained-65536,text_limit=16*1024**2,seconds=max(.01,deadline-time.monotonic())),[active,service.tools],cancel,
                image=service.diagnostic_image,docker_host=service.docker_host)
            text=(out/'process.log').read_text(errors='replace')
            if kind=='process_crash':
                reproduced=bool(re.search(r'Program (?:received signal|stopped).*SIG(?:SEGV|ABRT)',text))
                obtained_stack=bool(re.search(r'^#\d+\s',text,re.M))
            else:
                trace=active/'tmp/evident-execution.log'
                executed=trace.is_file() and bool(re.search(r'execve\(.*\)\s+=\s+0',trace.read_text(errors='replace')))
                reproduced=executed and 'undefined reference' in text
                obtained_stack=False
                if executed and result.get('reason')=='process_exit_nonzero':result.update(status='observed',reason=None)
            if re.search(r'ptrace: (?:Operation not permitted|Function not implemented)|The program is not being run',text):
                result.update(status='execution_failed',reason='debugger_context_unavailable')
            # Saved originals and the private immutable inputs are independently checked.
            verify(scene,check)
            for material in meta['materials']:
                p=local(active,material['path'].lstrip('/'))
                if not p.is_file() or sha(p)!=material['sha256']:raise ValueError('diagnostic_input_changed')
            result.update(reproduction_status=('reproduced' if reproduced else 'not_reproduced') if result['status']=='observed' else 'unknown',
                stack_obtained=obtained_stack,source_location_available=bool(re.search(r' at \S+:\d+',text)),
                limitations=['exec_and_linker_output_only_no_object_or_section_attribution'] if kind=='link_failure' else [])
        result={**base,**result,'real_diagnostic_runs':1,'cumulative_runs':service.state['runs'],
            'cache_hit':False,'log_path':str(out/'process.log'),'log_sha256':sha(out/'process.log'),
            'evidence_refs':[*base['evidence_refs'],{'path':str(out/'process.log'),'sha256':sha(out/'process.log')}],
            'actual_argv':policy['argv'],'cwd':policy['cwd'],'scene_identity':meta['identity'],
            'template':policy['template'],'capture_policy':service.capture_policy,'request_elapsed_seconds':time.monotonic()-started}
        if result['status']=='observed':service.state['cache'][key]=result
        return result
    except (DiagnosticDeadline,TimeoutError,InterruptedError,OSError,ValueError,KeyError,TypeError) as error:
        return dict(base,status='cancelled' if isinstance(error,InterruptedError) else 'unavailable' if service.state['runs']==before_runs else 'execution_failed',
            reason='diagnostic_total_deadline' if isinstance(error,DiagnosticDeadline) else str(error)[:160] or type(error).__name__,
            real_diagnostic_runs=service.state['runs']-before_runs,cumulative_runs=service.state['runs'])
    finally:
        signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,prior)
        if timer[0]:signal.setitimer(signal.ITIMER_REAL,max(.001,timer[0]-(time.monotonic()-started)),timer[1])
