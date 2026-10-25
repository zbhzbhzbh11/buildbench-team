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
    'test_vm_local_rounds','test_local_rounds','test_practical_bridge','test_platform_rounds',
    'test_vm_freeze','test_vm_experiment','test_vm_pilot','test_vm_pilot_worker',
    'test_vm_pilot_freeze','test_vm_pilot_resources',
    'test_vm_link','test_vm_mirror','test_vm_agent.GuestSupervisorTests','test_vm_archive',
    'test_vm_posix_archive','test_vm_posix_archive_edges','test_vm_archive_return','test_vm_posix_recovery','test_vm_recovery_operator','test_vm_riscv_uhub','test_vm_posix_rounds','test_host_lock_initialization')


def guarded_process(original):
    def start(args,*positional,**kwargs):
        if not isinstance(args,(list,tuple)) or kwargs.get('shell'):
            raise AssertionError('offline_suite_shell_forbidden')
        executable=pathlib.Path(str(args[0])).name.lower()
        cwd=pathlib.Path(kwargs.get('cwd',pathlib.Path.cwd())).resolve()
        fixture_cwd=cwd.is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve())
        fixture_parent=pathlib.Path('D:/竞赛/build-bench/tmp').resolve()
        if cwd.is_relative_to(fixture_parent):
            relative=cwd.relative_to(fixture_parent)
            fixture_cwd=fixture_cwd or (bool(relative.parts) and relative.parts[0].startswith('tmp'))
        git_read = executable in ('git','git.exe') and ('rev-parse' in args or (
            fixture_cwd and 'diff' in args and '--no-index' in args and '--no-ext-diff' in args)
            or (fixture_cwd and 'apply' in args and '--binary' in args))
        fixture_git = False
        if executable in ('git','git.exe') and len(args)>3 and args[1]=='-C':
            target=pathlib.Path(args[2]).resolve()
            fixture_git=(target.name=='fixture-repo' and target.is_relative_to(
                pathlib.Path('D:/竞赛/build-bench/tmp').resolve()) and (
                list(args[3:]) in (['init','--quiet'],['config','core.autocrlf','false'],['add','--all'])
                or args[3] in ('rev-parse','status','show','ls-files')
                or list(args[3:5])==['cat-file','blob']
                or (list(args[3:10])==['-c','user.name=Offline Fixture','-c',
                    'user.email=fixture@example.invalid','commit','--quiet','-m']
                    and len(args)==11)))
        script=args[args.index('-c')+1] if '-c' in args else ''
        synthetic_child = (pathlib.Path(str(args[0])).resolve()==pathlib.Path(sys.executable).resolve()
            and '-c' in args and ('tools.evident_eval.vm_authority' in script or (
                'f=open(sys.argv[1],"a+b")' in script and 'msvcrt.locking' in script
                and pathlib.Path(str(args[-1])).resolve().is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve()))))
        synthetic_child=synthetic_child or (fixture_cwd and pathlib.Path(str(args[0])).resolve()==pathlib.Path(sys.executable).resolve()
            and list(args[1:])==['-X','utf8','-B','-c','print("synthetic child")'])
        if not git_read and not fixture_git and not synthetic_child:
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
