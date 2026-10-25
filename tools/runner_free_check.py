"""Free, fail-closed Runner regression. No model, Agent, VM or website startup."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.evident_eval.vm_offline_verify import main

if __name__=='__main__':raise SystemExit(main())
