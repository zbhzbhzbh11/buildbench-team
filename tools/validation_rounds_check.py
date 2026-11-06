"""Strict free regression: only isolated fixtures; no network or external process."""
from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

MODULES=('test_validation_rounds','test_validation_feedback','test_official_validation',
    'test_validation_rounds_service','test_validation_rounds_vm','test_validation_rounds_guest',
    'test_validation_operator_batches','test_hosted_budget_period','test_hosted_tariff_renewal')

def main():
    root=Path('D:/竞赛/build-bench/tmp/runner35-free-fixtures');root.mkdir(parents=True,exist_ok=True)
    os.environ.update(TEMP=str(root),TMP=str(root));tempfile.tempdir=str(root)
    def forbidden(*args,**kwargs):raise AssertionError('free_validation_suite_external_IO_forbidden')
    original=Path.open
    def isolated_open(path,*args,**kwargs):
        text=str(path.absolute()).replace('\\','/').lower()
        if ('/keys/bbvalidator' in text or '/model-ledger.json' in text or text.endswith(('.vhdx','.pem'))):
            raise AssertionError('free_validation_suite_sensitive_material_forbidden')
        return original(path,*args,**kwargs)
    suite=unittest.defaultTestLoader.loadTestsFromNames(['tools.evident_eval.tests.'+name for name in MODULES])
    with patch.object(socket,'create_connection',forbidden),patch.object(socket.socket,'connect',forbidden), \
         patch.object(subprocess,'Popen',forbidden),patch.object(Path,'open',isolated_open):
        result=unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1

if __name__=='__main__':raise SystemExit(main())
