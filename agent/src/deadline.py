"""Absolute Linux cancellation, adapted from team EvidenT deadline.py (MIT)."""
import contextlib
import signal
import threading
import time


class DeadlineExpired(RuntimeError):pass


class Deadline:
    def __init__(self,seconds,*,started=None):
        self.end=(time.monotonic() if started is None else started)+seconds

    def remaining(self,cap=None):
        left=self.end-time.monotonic()
        if left<=0:raise DeadlineExpired('agent_deadline_exceeded')
        return left if cap is None else min(left,cap)

    @contextlib.contextmanager
    def guard(self,cap=None):
        left=self.remaining(cap)
        if not hasattr(signal,'setitimer') or threading.current_thread() is not threading.main_thread():
            raise RuntimeError('wall_clock_cancellation_unavailable')
        old_handler=signal.getsignal(signal.SIGALRM);old_timer=signal.getitimer(signal.ITIMER_REAL);start=time.monotonic()
        def expire(*_):raise DeadlineExpired('agent_or_model_deadline_exceeded')
        signal.signal(signal.SIGALRM,expire)
        signal.setitimer(signal.ITIMER_REAL,min(left,old_timer[0]) if old_timer[0]>0 else left)
        try:yield
        finally:
            signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,old_handler)
            if old_timer[0]>0:
                remaining=old_timer[0]-(time.monotonic()-start)
                if remaining>0:signal.setitimer(signal.ITIMER_REAL,remaining,old_timer[1])
