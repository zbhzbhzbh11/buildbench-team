"""Apply the frozen 0.6.1 profile before starting the shared entrypoint."""

import os
import time

from . import __version__

ENTRY_STARTED = time.monotonic()


def main() -> int:
    os.environ['BB_AGENT_JOINT_DELIVERY_PROJECTION'] = '1'
    os.environ['BB_AGENT_DECISION_EVIDENCE_SELECTION'] = '0'
    from . import main as runtime

    runtime.ENTRY_STARTED = min(runtime.ENTRY_STARTED, ENTRY_STARTED)
    print(f'my-agent {__version__} joint_delivery_projection=1 decision_evidence_selection=0', flush=True)
    return runtime.main()


if __name__ == '__main__':
    raise SystemExit(main())
