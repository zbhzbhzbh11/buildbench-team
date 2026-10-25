"""Opt-in frozen runtime overlay; upstream Validator sources remain unchanged."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
sys.path.insert(0,'/opt/docker-validator/src')


def main():
    from build_case import cli
    from tools.evident_eval.layered_official import install_official_hooks
    identity=json.loads(os.environ['EVIDENT_CAPTURE_IDENTITY'])
    tools=['/evident-native/loader','--library-path','/evident-native/lib','/evident-native/bin/strace']
    capture=install_official_hooks(cli,identity,tools)
    import signal
    def cancel(*_):capture.cancelled=True
    signal.signal(signal.SIGTERM,cancel);signal.signal(signal.SIGINT,cancel)
    try:
        result=cli.main()
        capture.sender.send('cli_finished')
        return result
    finally:capture.sender.close()


if __name__=='__main__':raise SystemExit(main())
