"""Simple fixed-roster queue, independent workspaces and collect-before-refill.

No Agent, provider, credential or accounting module is imported by this queue.
Production binds its worker command and original authority explicitly.
"""
from datetime import datetime,timezone
import hashlib,json,os,re,subprocess,time
from pathlib import Path


def read(path):return json.loads(Path(path).read_bytes())
def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def digest(value):return hashlib.sha256(canonical(value)).hexdigest()
def ref(path):
    path=Path(path);raw=path.read_bytes()
    return dict(path=str(path),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())
def checked(reference):
    path=Path(reference['path'])
    if not path.is_absolute() or path.is_symlink():raise ValueError('plain absolute reference required')
    raw=path.read_bytes()
    if len(raw)!=reference['bytes'] or hashlib.sha256(raw).hexdigest()!=reference['sha256']:raise ValueError('reference changed')
    return raw
def once(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    raw=canonical(value)+b'\n'
    if path.exists():
        if path.read_bytes()!=raw:raise ValueError('immutable record changed')
    else:
        with path.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
    return ref(path)
def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name('.'+path.name+'.'+str(os.getpid())+'.tmp')
    with temp.open('xb') as stream:stream.write(canonical(value)+b'\n');stream.flush();os.fsync(stream.fileno())
    os.replace(temp,path)
def process_identity(pid=None):
    pid=os.getpid() if pid is None else pid
    if os.name!='posix':return dict(pid=pid)
    fields=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()
    if fields[0] in ('Z','X'):raise ProcessLookupError(pid)
    return dict(pid=pid,proc_start_ticks=int(fields[19]),boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())


def dispatch(case_ids,root,command_for,*,max_workers=4,poll_seconds=.5,stop_requested=lambda:False,on_exit=None,on_update=None,worker_env=None,case_directories=None):
    """Skip every claimed attempt, collect exits, then refill up to four workers.

    The caller owns the sole global dispatcher lock. No timed-out parent or
    disappearing PID authorizes replay. A stop drains existing children.
    """
    if (not case_ids or len(case_ids)!=len(set(case_ids)) or
        any(not isinstance(x,str) or not re.fullmatch('[a-z0-9][a-z0-9-]*',x) for x in case_ids)):
        raise ValueError('unique safe Case IDs required')
    if type(max_workers) is not int or not 1<=max_workers<=4:raise ValueError('worker limit invalid')
    root=Path(root)
    if root.is_symlink() or any(p.is_symlink() for p in root.parents):raise ValueError('plain output directory required')
    root.mkdir(parents=True,exist_ok=True)
    mapping=dict(case_directories or {})
    if not set(mapping)<=set(case_ids):raise ValueError('Case directory mapping outside roster')
    def case_directory(cid):
        base=root/'cases'/cid;folder=Path(mapping.get(cid,base))
        if folder!=base and (not folder.is_relative_to(base) or folder==base):raise ValueError('recovery directory outside original Case')
        if folder.is_symlink() or any(p.is_symlink() for p in folder.parents):raise ValueError('plain Case directory required')
        return folder
    queue=[];preserved=[];active={};started=[];ended=[];maximum=0
    for cid in case_ids:
        folder=case_directory(cid)
        if folder.is_symlink() or folder.parent.is_symlink():raise ValueError('plain Case directory required')
        if (folder/'worker-process-intent.json').exists():
            if not (folder/'worker-exit.json').exists():preserved.append(cid)
            continue
        if (folder/'result.json').exists():continue
        queue.append(cid)
    stopping=False;first=True;pause=None
    while queue or active or first:
        first=False
        stopping=stopping or bool(stop_requested())
        # Collection precedes refill. An exited worker alone is not proof that
        # its Agent or financial stage completed; the callback reconciles that.
        for cid,(process,stream) in list(active.items()):
            if process.poll() is None:continue
            stream.close()
            record=dict(schema='buildbench-old-route-worker-exit-v1',case_id=cid,
                exit_code=process.returncode,observed_at=datetime.now(timezone.utc).isoformat())
            once(case_directory(cid)/'worker-exit.json',record)
            if on_exit is not None:on_exit(cid,record)
            ended.append(cid);del active[cid]
        stopping=stopping or bool(stop_requested())
        while queue and not stopping and len(active)<max_workers:
            # A sibling may have published a shared stop during collection or
            # the previous spawn. Observe it before writing another intent.
            stopping=stopping or bool(stop_requested())
            if stopping:break
            cid=queue.pop(0);folder=case_directory(cid);folder.mkdir(parents=True,exist_ok=True)
            try:command=command_for(cid,folder)
            except (ValueError,OSError,RuntimeError) as error:
                queue.insert(0,cid);stopping=True
                pause=dict(reason='new_case_admission_refused',error_type=type(error).__name__)
                break
            if not isinstance(command,list) or not command or not all(isinstance(x,str) for x in command):raise ValueError('explicit worker argv required')
            once(folder/'worker-process-intent.json',dict(schema='buildbench-old-route-worker-process-intent-v1',
                case_id=cid,argv=command,issued_at=datetime.now(timezone.utc).isoformat(),automatic_replay=False))
            stream=(folder/'worker-console.log').open('xb')
            try:process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,
                start_new_session=os.name=='posix',env=worker_env)
            except BaseException:stream.close();raise
            active[cid]=(process,stream);started.append(cid);maximum=max(maximum,len(active))
            try:identity=process_identity(process.pid)
            except (OSError,ProcessLookupError):identity=dict(pid=process.pid,process_fingerprint_unavailable=True)
            once(folder/'worker-process.json',dict(schema='buildbench-old-route-worker-process-v1',case_id=cid,
                **identity,observed_at=datetime.now(timezone.utc).isoformat()))
        value=dict(schema='buildbench-old-route-dispatch-progress-v1',observed_at=datetime.now(timezone.utc).isoformat(),
            fixed_denominator=len(case_ids),max_workers=max_workers,max_observed_workers=maximum,
            worker_starts=len(started),worker_exits=len(ended),active_worker_cases=list(active),
            unclaimed=list(queue),preserved_unknown=preserved,stop_new_claims=stopping,pause=pause,
            actual_Agent_counts='read_bound_Agent_process_receipts',website_tasks=0)
        save(root/'progress.json',value)
        if on_update is not None:on_update(value)
        if stopping and not active:break
        if active:time.sleep(poll_seconds)
    return value
