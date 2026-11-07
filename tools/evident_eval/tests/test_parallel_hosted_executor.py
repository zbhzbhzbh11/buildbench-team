"""Real inert Linux processes; no credentials, model, build or production ledger."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

from tools.evident_eval import case_batch as b, case_catalog as c
from tools.evident_eval import parallel_hosted_executor as m


@unittest.skipUnless(os.name=='posix' and hasattr(os,'uname') and os.uname().sysname=='Linux','Linux process groups')
class ParallelExecutorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        guard=patch('socket.create_connection',side_effect=AssertionError('network forbidden'));guard.start();self.addCleanup(guard.stop)

    def executor(self,name,seconds):
        root=self.root/name;agent=root/'agent';(agent/'src').mkdir(parents=True)
        workspace=root/'workspace';(workspace/'output').mkdir(parents=True)
        files={'agent.yaml':'entrypoint:\n  - "python"\n  - "-m"\n  - "src.stub"\n', 'src/__init__.py':'',
            'src/stub.py':"import os,subprocess,sys,time\nfrom pathlib import Path\np=Path(os.environ['BB_WORKSPACE'])/'output'\n"
                "child=subprocess.Popen([sys.executable,'-c','import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(30)'])\n"
                "(p/'inert-child.pid').write_text(str(child.pid))\n"
                +f'time.sleep({seconds})\n'}
        for path,body in files.items():(agent/path).write_text(body)
        package=root/'agent.zip'
        with zipfile.ZipFile(package,'w') as archive:
            for path,body in files.items():archive.writestr(path,body)
        token=root/'token';token.write_text('isolated-inert-token');token.chmod(0o600)
        request=dict(task_id=name,case_id=name,stage='agent')
        @contextmanager
        def session(req):yield dict(task_id=name,request_sha256=c.digest(req),base_url='http://127.0.0.1:9',token_file=str(token))
        class Authority:
            simulation=True
            def request_states(self,req):return dict(request_sha256=c.digest(req),closed=True,requests=[])
        authority=Authority();authority.session=session
        cfg=dict(model={'model':'isolated-inert-no-network'},
            agent={'entrypoint':['python','-m','src.stub'],'zip':b.ref(package),'switches':{}},
            allowed_roots=[str(self.root),str(Path(sys.executable).resolve().parent)],
            hosted_rounds=dict(agent_root=str(agent),python=b.ref(Path(sys.executable).resolve()),
                agent_env={'BB_AGENT_MAX_SECONDS':'1200'}))
        return m.ParallelHostedExecutor(cfg,authority,simulation=True,test_timeout_seconds=.5),request,workspace

    def test_timeout_kills_only_its_process_group_and_other_case_completes(self):
        a,ra,wa=self.executor('one',30);other,rb,wb=self.executor('two',.15)
        results={}
        with patch('tools.evident_eval.hosted_round_native.verify_workspace',return_value=({},{})):
            threads=[threading.Thread(target=lambda:results.update(a=a.execute(ra,wa))),
                     threading.Thread(target=lambda:results.update(b=other.execute(rb,wb)))]
            for thread in threads:thread.start()
            for thread in threads:thread.join(8)
        self.assertTrue(results['a']['timed_out']);self.assertEqual(results['b']['exit_code'],0)
        self.assertNotEqual(c.read(wa/'output/process-start-v2.json')['pgid'],c.read(wb/'output/process-start-v2.json')['pgid'])
        for workspace in (wa,wb):
            pid=int((workspace/'output/inert-child.pid').read_text())
            status=m.process_identity(pid)
            self.assertTrue(status is None or status['state']=='Z',f'inert descendant still alive: {pid}')

    def test_repeat_observes_without_launching_or_truncating_output(self):
        executor,request,workspace=self.executor('repeat',.01)
        with patch('tools.evident_eval.hosted_round_native.verify_workspace',return_value=({},{})):
            first=executor.execute(request,workspace);raw=(workspace/'output/process-start-v2.json').read_bytes()
            with patch.object(m.subprocess,'Popen',side_effect=AssertionError('duplicate launch')):
                self.assertEqual(executor.execute(request,workspace),first)
        self.assertEqual((workspace/'output/process-start-v2.json').read_bytes(),raw)

    def test_cleanup_rejects_wrong_process_identity_without_signals(self):
        identity=m.process_identity(os.getpid())
        wrong=dict(identity,proc_start_ticks=identity['proc_start_ticks']+1,pgid=os.getpgrp())
        with patch.object(os,'killpg',side_effect=AssertionError('must not signal unrelated group')):
            self.assertEqual(m.cleanup_group(wrong)['state'],'identity_mismatch')

    def test_missing_leader_is_not_a_process_group_identity_anchor(self):
        record=dict(pid=999999,pgid=999999,sid=999999,proc_start_ticks=1,boot_id='same')
        with patch.object(m,'process_identity',return_value=None),patch.object(m,'group_members',return_value=[dict(
                pid=999998,pgid=999999,sid=999999,proc_start_ticks=2,boot_id='same',state='S')]),\
                patch.object(os,'killpg',side_effect=AssertionError('must not signal reused group')):
            self.assertEqual(m.cleanup_group(record)['state'],'identity_unverified')

    def test_unknown_cleanup_never_becomes_completed_or_relaunches(self):
        executor,request,workspace=self.executor('unknown-cleanup',.01)
        real=m.cleanup_group
        def unknown(record):real(record);return dict(state='unknown',signals=[])
        with patch('tools.evident_eval.hosted_round_native.verify_workspace',return_value=({},{})),\
                patch.object(m,'cleanup_group',side_effect=unknown):
            result=executor.execute(request,workspace)
        self.assertEqual(result['state'],'unknown');self.assertEqual(result['request_sha256'],c.digest(request))
        self.assertFalse((workspace/'output/process-exit.json').exists())
        with patch('tools.evident_eval.hosted_round_native.verify_workspace',return_value=({},{})),\
                patch.object(m.subprocess,'Popen',side_effect=AssertionError('unknown must not relaunch')):
            self.assertEqual(executor.execute(request,workspace)['state'],'unknown')


if __name__=='__main__':unittest.main()
