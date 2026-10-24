"""Explicit free test suite with fail-closed process and network boundaries.

Run with python -X utf8 -B -m tools.evident_eval.vm_offline_verify.
Never discover the legacy directory: some old tests invoke real Docker tools.
"""
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

MODULES = (
    'test_vm_bridge','test_vm_worker','test_vm_authority','test_vm_host',
    'test_vm_local_rounds','test_local_rounds','test_practical_bridge','test_platform_rounds')


def guarded_process(original):
    def start(args,*positional,**kwargs):
        if not isinstance(args,(list,tuple)) or kwargs.get('shell'):
            raise AssertionError('offline_suite_shell_forbidden')
        executable=pathlib.Path(str(args[0])).name.lower()
        cwd=pathlib.Path(kwargs.get('cwd',pathlib.Path.cwd())).resolve()
        fixture_cwd=cwd.is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve())
        git_read = executable in ('git','git.exe') and ('rev-parse' in args or (
            fixture_cwd and 'diff' in args and '--no-index' in args and '--no-ext-diff' in args)
            or (fixture_cwd and 'apply' in args and '--binary' in args))
        script=args[args.index('-c')+1] if '-c' in args else ''
        synthetic_child = (pathlib.Path(str(args[0])).resolve()==pathlib.Path(sys.executable).resolve()
            and '-c' in args and ('tools.evident_eval.vm_authority' in script or (
                'f=open(sys.argv[1],"a+b")' in script and 'msvcrt.locking' in script
                and pathlib.Path(str(args[-1])).resolve().is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve()))))
        if not git_read and not synthetic_child:
            raise AssertionError('offline_suite_external_process_forbidden:'+executable)
        return original(args,*positional,**kwargs)
    return start


def main():
    scratch=pathlib.Path('D:/竞赛/build-bench/tmp/vm-offline-fixtures')
    scratch.mkdir(parents=True,exist_ok=True)
    os.environ.update(TEMP=str(scratch),TMP=str(scratch),PYTHONUTF8='1')
    tempfile.tempdir=str(scratch)
    suite=unittest.defaultTestLoader.loadTestsFromNames(
        ['tools.evident_eval.tests.'+name for name in MODULES])
    def no_network(*args,**kwargs): raise AssertionError('offline_suite_network_forbidden')
    with patch.object(subprocess,'Popen',guarded_process(subprocess.Popen)), \
         patch.object(socket,'create_connection',no_network),patch.object(socket.socket,'connect',no_network):
        result=unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__=='__main__': raise SystemExit(main())
