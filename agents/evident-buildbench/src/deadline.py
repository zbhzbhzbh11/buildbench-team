"""Absolute, cancellable wall-clock budgets for the Linux managed entrypoint."""
import contextlib
import signal
import threading
import time


class DeadlineExpired(RuntimeError):
    pass


class Deadline:
    def __init__(self,seconds,clock=None,started=None):
        self.clock=clock or time.monotonic
        self.end=(self.clock() if started is None else started)+seconds

    def remaining(self,cap=None):
        value=self.end-self.clock()
        if value<=0:raise DeadlineExpired('agent_deadline_exceeded')
        return value if cap is None else min(value,cap)

    @contextlib.contextmanager
    def guard(self,cap=None):
        seconds=self.remaining(cap)
        if not hasattr(signal,'setitimer') or threading.current_thread() is not threading.main_thread():
            raise RuntimeError('wall_clock_cancellation_unavailable')
        started=time.monotonic();previous_handler=signal.getsignal(signal.SIGALRM)
        previous_timer=signal.getitimer(signal.ITIMER_REAL)
        def expire(signum,frame):
            raise DeadlineExpired('agent_deadline_exceeded' if self.end<=self.clock() else 'model_deadline_exceeded')
        signal.signal(signal.SIGALRM,expire)
        signal.setitimer(signal.ITIMER_REAL,min(seconds,previous_timer[0]) if previous_timer[0]>0 else seconds)
        try:yield
        finally:
            signal.setitimer(signal.ITIMER_REAL,0)
            signal.signal(signal.SIGALRM,previous_handler)
            if previous_timer[0]>0:
                remaining=previous_timer[0]-(time.monotonic()-started)
                if remaining>0:signal.setitimer(signal.ITIMER_REAL,remaining,previous_timer[1])
