"""Owned synthetic bindings around the original official module CLI."""
import json,sys,os,time
from pathlib import Path
from unittest.mock import patch
from tools.evident_eval import official
from tools.evident_eval.source import sha


def main():
    root=Path(sys.argv.pop(1));environment=official.execution_environment;identity=official.capture_identity
    output=Path(sys.argv[sys.argv.index('--output')+1]);started=time.monotonic()
    def env(*args):
        value=environment(*args);value['EVIDENT_REAL_DOCKER']=str(root/'docker-synthetic-only');return value
    def binding(*args):
        return {**identity(*args),'build_entry':dict(path='/usr/lib/build/build',sha256=sha(root/'synthetic-build'))}
    with patch.object(official,'execution_environment',side_effect=env),patch.object(official,'capture_identity',side_effect=binding):
        try:return official.main()
        finally:
            if output.is_dir():output.joinpath('phase-process.json').write_text(json.dumps(dict(pid=os.getpid(),ppid=os.getppid(),
                argv=sys.argv,elapsed=time.monotonic()-started,official_module_sha256=sha(Path(official.__file__)),
                fixture_module_sha256=sha(Path(__file__))),indent=2))


if __name__=='__main__':raise SystemExit(main())
