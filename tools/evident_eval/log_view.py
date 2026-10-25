"""Read-only derived Agent view. Never supplies the official classifier input."""
import hashlib,json,os,select,signal,stat,time
from pathlib import Path

VIEW=64*1024

def _read(source,destination,deadline,final):
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK;fd=os.open(source,flags)
    try:
        before=os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):raise ValueError('source_not_regular')
        first=os.pread(fd,min(VIEW,before.st_size),0)
        tail_start=max(len(first),before.st_size-VIEW)
        tail=os.pread(fd,before.st_size-tail_start,tail_start)
        spans=[dict(start=0,end=len(first),sha256=hashlib.sha256(first).hexdigest())]
        if tail:spans.append(dict(start=tail_start,end=tail_start+len(tail),sha256=hashlib.sha256(tail).hexdigest()))
        digest=hashlib.sha256();total=0
        while True:
            if time.monotonic()>=deadline:raise TimeoutError('source_hash_deadline')
            raw=os.read(fd,1024*1024)
            if not raw:break
            digest.update(raw);total+=len(raw)
        after=os.fstat(fd);current=os.stat(source,follow_symlinks=False)
        sig=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        stable=sig(before)==sig(after)==sig(current) and total==before.st_size
        # Redaction is a derived view only; raw range hashes remain separate.
        from .trace_capture import redact_string
        chunks=[]
        for raw in (first,tail):
            chunks.append(''.join(redact_string(line) for line in raw.decode('utf-8','replace').splitlines(keepends=True)))
        gap=tail_start>len(first)
        text=chunks[0]+('\n[derived view: omitted source byte range %d:%d]\n'%(len(first),tail_start) if gap else '')+chunks[1]
        dest=Path(destination);dest.parent.mkdir(parents=True,exist_ok=True);data=text.encode()
        with dest.open('xb') as output:output.write(data)
        return dict(status='complete' if stable else 'source_changed',source_path=str(source),
            observed_monotonic=time.monotonic(),source_final=bool(final and stable),
            history_complete=False,continuity='unknown_between_observations',
            source_dev=before.st_dev,source_inode=before.st_ino,source_bytes=before.st_size,source_mtime_ns=before.st_mtime_ns,source_ctime_ns=before.st_ctime_ns,
            source_sha256=digest.hexdigest() if stable else None,source_complete=stable,
            view_path=str(dest),view_bytes=len(data),view_sha256=hashlib.sha256(data).hexdigest(),
            view_truncated=gap,source_ranges=spans,gaps=[[len(first),tail_start]] if gap else [],
            official_classifier_input=False)
    finally:os.close(fd)


def sample(source,destination,*,seconds=5.,cancel=lambda:False,final=True):
    """Isolated read/hash/write with no source mutation or result receiver dependency."""
    end=time.monotonic()+max(0,min(seconds,15.));r,w=os.pipe2(os.O_CLOEXEC);pid=os.fork()
    if pid==0:
        try:
            os.close(r)
            for name in os.listdir('/proc/self/fd'):
                fd=int(name)
                if fd>2 and fd!=w:
                    try:os.close(fd)
                    except OSError:pass
            try:value=_read(source,destination,end,final)
            except BaseException as e:value=dict(status='unknown',reason=type(e).__name__,source_final=False,source_sha256=None)
            raw=json.dumps(value).encode()
            if len(raw)>4096:raw=json.dumps(dict(status='unknown',reason='view_receipt_limit',source_final=False,source_sha256=None)).encode()
            os.write(w,raw)
        finally:os._exit(0)
    os.close(w);data=b''
    try:
        while time.monotonic()<end and not cancel():
            if select.select([r],[],[],min(.025,max(0,end-time.monotonic())))[0]:
                data=os.read(r,4096);break
        if data:
            try:return json.loads(data)
            except (ValueError,UnicodeError):return dict(status='unknown',reason='view_receipt_invalid',source_final=False,source_sha256=None)
        return dict(status='unknown',reason='cancelled' if cancel() else 'read_deadline',source_final=False,source_sha256=None)
    finally:
        os.close(r)
        try:os.kill(pid,signal.SIGKILL)
        except ProcessLookupError:pass
        for _ in range(25):
            try:
                if os.waitpid(pid,os.WNOHANG)[0]:break
            except ChildProcessError:break
            time.sleep(.002)
