"""Apply the frozen 0.6.1 profile before starting the shared entrypoint."""

import json
import os
from pathlib import Path
import time

from . import __version__

ENTRY_STARTED = time.monotonic()
SOURCE = Path(__file__).parent
SAFE_CODES = {
    'hosted_configuration_incomplete', 'hosted_credential_unavailable', 'invalid_hosted_limits',
    'wall_clock_cancellation_unavailable', 'agent_deadline_exceeded', 'agent_or_model_deadline_exceeded',
    'model_network_not_explicitly_enabled', 'budget_state_link_rejected', 'budget_ledger_locked',
}


class ReleaseTrace:
    def __init__(self):
        self.phase = 'entrypoint'

    def __call__(self, phase, **details):
        self.phase = phase
        self._emit(details)

    def _emit(self, details):
        print(json.dumps({'event':'release_diagnostic','phase':self.phase,**details},separators=(',',':')),flush=True)

    def failure(self, error):
        frames = []
        cursor = error.__traceback__
        while cursor is not None:
            code = cursor.tb_frame.f_code
            source = Path(code.co_filename)
            if source.parent == SOURCE and source.suffix == '.py':
                frames.append({'module':source.stem,'function':code.co_name,'line':cursor.tb_lineno})
            cursor = cursor.tb_next
        details = {'error_type':type(error).__name__,'frames':frames[-6:]}
        if len(error.args)==1 and isinstance(error.args[0],str) and error.args[0] in SAFE_CODES:
            details['code']=error.args[0]
        if isinstance(error,OSError) and type(error.errno) is int:
            details['errno']=error.errno
        self._emit(details)


def main() -> int:
    trace = ReleaseTrace()
    os.environ['BB_AGENT_JOINT_DELIVERY_PROJECTION'] = '1'
    os.environ['BB_AGENT_DECISION_EVIDENCE_SELECTION'] = '0'
    print(f'my-agent {__version__} joint_delivery_projection=1 decision_evidence_selection=0', flush=True)
    trace('entrypoint')
    try:
        from . import main as runtime

        runtime.ENTRY_STARTED = min(runtime.ENTRY_STARTED, ENTRY_STARTED)
        status = runtime.main(trace=trace)
    except Exception as exc:
        trace.failure(exc)
        status = 1
    trace('exit',exit_code=status)
    return status


if __name__ == '__main__':
    raise SystemExit(main())
