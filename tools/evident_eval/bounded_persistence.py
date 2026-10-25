"""Isolate small durable publications from the direct target wait owner.

Only trusted in-process filesystem functions run here. The child never executes
target code. A timed-out publication is unconfirmed even if a rename occurred.
"""
import json
import os
import select
import signal
import time
import stat


def read_json(path,timeout=1.,limit=4*1024**2):
    """Bound optional receipt reads, including regular-file I/O stalls."""
    read,write=os.pipe2(os.O_CLOEXEC);pid=os.fork()
    if pid==0:
        try:
            os.close(read)
            for name in os.listdir('/proc/self/fd'):
                fd=int(name)
                if fd>2 and fd!=write:
                    try:os.close(fd)
                    except OSError:pass
            fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW)
            with os.fdopen(fd,'rb') as stream:
                s=os.fstat(fd)
                if not stat.S_ISREG(s.st_mode) or s.st_size>limit:raise ValueError('receipt_type_or_limit')
                raw=stream.read(limit+1)
                if len(raw)>limit:raise ValueError('receipt_limit')
            json.loads(raw)
            while raw:
                count=os.write(write,raw);raw=raw[count:]
        except BaseException:pass
        finally:os._exit(0)
    os.close(write);end=time.monotonic()+max(0,min(timeout,5.));data=bytearray()
    try:
        while time.monotonic()<end:
            if not select.select([read],[],[],min(.025,max(0,end-time.monotonic())))[0]:continue
            chunk=os.read(read,min(65536,limit+1-len(data)))
            if not chunk:return json.loads(data)
            data.extend(chunk)
            if len(data)>limit:raise ValueError('receipt_limit')
        raise TimeoutError('receipt_read_deadline')
    finally:
        os.close(read)
        try:os.kill(pid,signal.SIGKILL)
        except ProcessLookupError:pass
        end=time.monotonic()+.05
        while time.monotonic()<end:
            try:
                if os.waitpid(pid,os.WNOHANG)[0]:break
            except ChildProcessError:break
            time.sleep(.001)


def publish(function, args, timeout):
    read, write = os.pipe2(os.O_CLOEXEC)
    pid = os.fork()
    if pid == 0:
        try:
            os.close(read)
            # A persistence child must not keep the result channel or log pipe
            # alive after its owner exits. Functions open their own file handles.
            for name in os.listdir('/proc/self/fd'):
                fd = int(name)
                if fd > 2 and fd != write:
                    try: os.close(fd)
                    except OSError: pass
            try:
                function(*args)
                result = {'ok': True}
            except BaseException as error:
                result = {'ok': False, 'type': type(error).__name__,
                          'errno': getattr(error, 'errno', None)}
            os.write(write, json.dumps(result).encode())
        finally:
            os._exit(0)
    os.close(write)
    try:
        if not select.select([read], [], [], timeout)[0]:
            raise TimeoutError('persistence_deadline')
        data = os.read(read, 1024)
        result = json.loads(data)
        if not result.get('ok'):
            if result.get('type') == 'ValueError': raise ValueError('persistence_rejected')
            raise OSError(result.get('errno') or 5, 'persistence_failed')
    finally:
        os.close(read)
        try: os.kill(pid, signal.SIGKILL)
        except ProcessLookupError: pass
        # No blocking wait on an uninterruptible filesystem operation.
        end = time.monotonic() + .05
        while time.monotonic() < end:
            try:
                if os.waitpid(pid, os.WNOHANG)[0]: break
            except ChildProcessError: break
            time.sleep(.001)
