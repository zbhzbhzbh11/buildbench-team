"""Linux cancellation signals, independent of the unchanged repair strategy."""
import contextlib
import os
import pathlib
import signal
import threading
import time


class WorkExpired(BaseException): pass
class RequestExpired(TimeoutError): pass


def cancel_descendants(pid):
    processes={}
    for path in pathlib.Path('/proc').iterdir():
        if not path.name.isdigit():continue
        try:
            fields=(path/'stat').read_text().rsplit(')',1)[1].split()
            processes[int(path.name)]=(int(fields[1]),int(fields[2]))
        except (OSError,ValueError,IndexError):continue
    owned={p for p,(_,group) in processes.items() if group==pid and p!=pid}
    previous=-1
    while len(owned)!=previous:
        previous=len(owned)
        owned.update(p for p,(parent,_) in processes.items() if parent==pid or parent in owned)
    for p in sorted(owned,reverse=True):
        try:os.kill(p,signal.SIGKILL)
        except ProcessLookupError:pass
    return sorted(owned)


class Budget:
    def __init__(self,started,total=1200,reserve=120,*,clock=None,cancel=None):
        if not 0<reserve<total:raise ValueError('invalid_timed_budget')
        self.clock=clock or time.monotonic;self.started=started
        self.work_end=started+total-reserve;self.end=started+total;self.cancel=cancel

    def remaining(self,cap=None,*,closing=False):
        value=(self.end if closing else self.work_end)-self.clock()
        if value<=0:raise WorkExpired('total_deadline' if closing else 'work_deadline')
        return value if cap is None else min(value,cap)

    def sleep(self,seconds):
        self.remaining()
        with self.guard():time.sleep(seconds)
        self.remaining()

    def call(self,function,*args,**kwargs):
        self.remaining()
        with self.guard():result=function(*args,**kwargs)
        self.remaining();return result

    @contextlib.contextmanager
    def guard(self,cap=None,*,closing=False):
        if not hasattr(signal,'setitimer') or threading.current_thread() is not threading.main_thread():
            raise RuntimeError('linux_main_thread_required')
        seconds=self.remaining(cap,closing=closing);begin=time.monotonic()
        handler=signal.getsignal(signal.SIGALRM);timer=signal.getitimer(signal.ITIMER_REAL)
        def expire(signum,frame):
            if (self.end if closing else self.work_end)<=self.clock():
                if self.cancel:self.cancel()
                raise WorkExpired('total_deadline' if closing else 'work_deadline')
            raise RequestExpired('model_request_wall_timeout')
        signal.signal(signal.SIGALRM,expire)
        signal.setitimer(signal.ITIMER_REAL,min(seconds,timer[0]) if timer[0]>0 else seconds)
        try:yield
        finally:
            signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,handler)
            if timer[0]>0:
                left=timer[0]-(time.monotonic()-begin)
                if left>0:signal.setitimer(signal.ITIMER_REAL,left,timer[1])
