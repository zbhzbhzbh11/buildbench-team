"""Hosted Smoke wall-clock policy, shared by startup, model and tools."""
import contextlib
import contextvars
import json
import math
import os
import pathlib
import queue
import signal
import subprocess
import threading
import time


class TimeBudgetExceeded(TimeoutError):
    pass


class TimeBudget:
    def __init__(self, total=1200, started=None, clock=None):
        self.clock = clock or time.monotonic
        self.total = float(total)
        if not math.isfinite(self.total) or not 0 < self.total <= 1200:
            raise ValueError('runtime_limit_must_be_positive_and_at_most_1200')
        self.started = self.clock() if started is None else started
        self.work_deadline = self.started + self.total * .95
        self.hard_deadline = self.started + self.total * (1190 / 1200)

    @classmethod
    def from_environment(cls, environ=None, started=None):
        env = os.environ if environ is None else environ
        return cls(total=float(env.get('EVIDENT_RUN_SECONDS', '1200')), started=started)

    def remaining(self):
        return max(0.0, self.work_deadline - self.clock())

    def check(self):
        if self.remaining() <= 0:
            raise TimeBudgetExceeded('time_budget_exhausted')

    def request_timeout(self, configured=180):
        self.check()
        configured = float(configured)
        if not math.isfinite(configured) or configured <= 0:
            raise ValueError('invalid_request_timeout')
        return min(configured, 600.0, self.remaining())


class RoundTimeBudget(TimeBudget):
    """本地development循环逐轮计时；宿主构建不占Agent活动预算。"""
    def __init__(self,total=1200,started=None,clock=None,status_path=None):
        super().__init__(total,started,clock)
        self.episode_started=self.started;self.round=0;self.paused=0.;self.status_path=status_path

    def publish(self):
        if self.status_path:
            path=pathlib.Path(self.status_path);path.parent.mkdir(parents=True,exist_ok=True)
            if self.round:
                marker=path.parent/'runtime-rounds'/f'{self.round:03d}.json';marker.parent.mkdir(exist_ok=True)
                if not marker.exists():
                    temp=marker.with_suffix('.tmp');temp.write_text(json.dumps({'round':self.round,'started':self.started,'total':self.total}))
                    os.replace(temp,marker)
                elif json.loads(marker.read_text())['started']!=self.started:raise ValueError('round_budget_reset')
            temporary=path.with_suffix('.tmp')
            temporary.write_text(json.dumps({'round':self.round,'started':self.started,'paused':self.paused,'total':self.total}))
            os.replace(temporary,path)

    def start_round(self,number):
        if number!=self.round+1 or not 1<=number<=3:raise ValueError('invalid_repair_round_transition')
        started=self.started if number==1 else self.clock()
        super().__init__(self.total,started,self.clock)
        self.round=number;self.paused=0.;self.publish()

    @contextlib.contextmanager
    def exclude_build(self):
        self.check();started=self.clock()
        try:
            with activate(None):yield
        finally:
            elapsed=self.clock()-started
            self.paused+=elapsed;self.work_deadline+=elapsed;self.hard_deadline+=elapsed;self.publish()

    def active_elapsed(self):return max(0.,self.clock()-self.started-self.paused)

    def account_build_wait(self,elapsed):
        elapsed=float(elapsed)
        if not math.isfinite(elapsed) or elapsed<0:raise ValueError('invalid_build_wait')
        self.paused+=elapsed;self.work_deadline+=elapsed;self.hard_deadline+=elapsed;self.publish()

    def reconcile_build_wait(self,delta):
        delta=float(delta)
        if not math.isfinite(delta) or self.paused+delta < -0.000001:raise ValueError('invalid_build_wait_correction')
        self.paused=max(0.,self.paused+delta);self.work_deadline+=delta;self.hard_deadline+=delta;self.publish()


_active = contextvars.ContextVar('evident_time_budget', default=None)


@contextlib.contextmanager
def activate(budget):
    token = _active.set(budget)
    try:
        yield
    finally:
        _active.reset(token)


def checkpoint():
    budget = _active.get()
    if budget is not None:
        budget.check()


def bounded_call(function, timeout, *args):
    """Enforce complete-response time even when a socket keeps trickling data.

    Only transport runs in this daemon thread; it cannot write the worktree or
    ledger. A late response stays in this private queue and is never dispatched.
    Bounded provider retries may start another transport; process exit or the
    supervisor disposes of any still-blocked transport threads.
    """
    result = queue.Queue(maxsize=1)
    def invoke():
        try:
            result.put((True, function(*args)))
        except BaseException as exc:
            result.put((False, exc))
    threading.Thread(target=invoke, daemon=True).start()
    try:
        success, value = result.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError('model_request_wall_time_limit') from None
    if not success:
        raise value
    return value


def supervise(command, output, budget):
    """Hard stop the worker, including its process group on the Linux runtime."""
    process = subprocess.Popen(command, start_new_session=(os.name == 'posix'))
    try:
        return process.wait(timeout=max(0.0, budget.hard_deadline-budget.clock()))
    except subprocess.TimeoutExpired:
        if os.name == 'posix':
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            process.kill()
        process.wait(timeout=2)
        output = pathlib.Path(output)
        output.mkdir(parents=True, exist_ok=True)
        # Never leave a success record after a forced termination.
        (output/'agent-result.json').unlink(missing_ok=True)
        (output/'runtime-error.json').write_text(json.dumps({
            'reason': 'hard_time_limit', 'exit_code': 124,
            'elapsed_seconds': budget.clock()-budget.started,
            'total_limit_seconds': budget.total,
        }, indent=2)+'\n', encoding='utf-8')
        return 124
