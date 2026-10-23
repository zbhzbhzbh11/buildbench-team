"""Opt-in frozen runtime overlay; upstream Validator sources remain unchanged."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
sys.path.insert(0,'/opt/docker-validator/src')


def main():
    from build_case import cli
    from tools.evident_eval.failure_scene import install_official_hooks
    identity=json.loads(os.environ['EVIDENT_CAPTURE_IDENTITY'])
    tools=['/evident-native/loader','--library-path','/evident-native/lib','/evident-native/bin/strace']
    install_official_hooks(cli,identity,tools)
    return cli.main()


if __name__=='__main__':raise SystemExit(main())
