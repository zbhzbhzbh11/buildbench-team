import json,os,pathlib,sys,tempfile,time,unittest
from unittest.mock import patch
from tools.evident_eval import runner
from tools.evident_eval.source import save
from tools.evident_eval.timed import supervise

REPO=pathlib.Path(__file__).resolve().parents[3]

class RealEntry(unittest.TestCase):
    def fixture(self,directory,mode,total=1.5,reserve=.5):
        root=pathlib.Path(directory)
        for p in ['input','work/repo','original-source','output']:(root/p).mkdir(parents=True)
        (root/'input/case.json').write_text(json.dumps({'case_id':'synthetic','platform':{'source_arch':'amd64','target_arch':'arm64'}}))
        (root/'input/initial-build.log').write_text('error: synthetic\n')
        for p in ['work/repo','original-source']:(root/p/'probe').write_text('before\n')
        cfg={'ledger_path':str(root/'ledger.json')}
        job={'workspace':str(root),'agent_root':str(REPO/'agents/evident-buildbench'),'config':cfg,'fixture_mode':mode,'case':{'case_id':'synthetic'},'run':str(root),'total':total,'reserve':reserve}
        save(root/'job.json',job)
        env={**os.environ,'PYTHONPATH':str(REPO)}
        process=supervise([sys.executable,'-m','tools.evident_eval.tests.timed_fixture',str(root/'job.json'),'{started}'],root,total=total,reserve=reserve,cleanup=lambda:[],env=env)
        result=json.loads((root/'output/case-result.json').read_text()) if (root/'output/case-result.json').exists() else {'error':(root/'agent-process.log').read_text()}
        return root,result,process

    def test_actual_runner_routes_timed_config_to_supervised_entry(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d);save(root/'run-config.json',{'agent_timing':{'total_seconds':1200}})
            with patch('tools.evident_eval.timed.run_cases',return_value=['supervised']) as timed:
                self.assertEqual(runner.run_cases(root,root,['synthetic']),['supervised'])
                timed.assert_called_once()

    def test_sufficient_time_keeps_original_edit_build_flow(self):
        with tempfile.TemporaryDirectory() as d:
            root,r,p=self.fixture(d,'normal')
            self.assertEqual(r.get('model_status'),'build_verified',r)
            self.assertEqual((root/'work/repo/probe').read_text(),'fixed\n')
            self.assertEqual(r['build_attempts'],1)
            self.assertGreaterEqual(r['first_edit_seconds'],0)
            self.assertEqual(r['agent_delivery']['status'],'verified')
            self.assertFalse(p['watchdog_timeout'])

    def test_slow_response_and_retry_stop_at_work_deadline(self):
        for mode in ['slow-response','retry','slow-tool']:
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as d:
                root,r,p=self.fixture(d,mode,.8,.3)
                self.assertEqual(r.get('model_status'),'timed_out',r)
                self.assertEqual(r['stop_reason'],'work_deadline')
                self.assertEqual((root/'requests').read_text(),'1')
                self.assertEqual((root/'work/repo/probe').read_text(),'before\n')
                self.assertLess(p['agent_wall_seconds'],1.1)

    def test_slow_synchronous_build_is_cancelled_and_candidate_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root,r,p=self.fixture(d,'slow-build',.9,.3)
            self.assertEqual(r.get('model_status'),'timed_out',r)
            self.assertEqual((root/'work/repo/probe').read_text(),'fixed\n')
            self.assertEqual(r['build_attempts'],1)
            self.assertGreater(r['synchronous_build_feedback_seconds'],.05)
            self.assertEqual(r['agent_delivery']['status'],'verified')
            pid=int((root/'build-pid').read_text());self.assertFalse(pathlib.Path('/proc/'+str(pid)).exists())
        # Next independent process starts with a fresh budget and no orphan work.
        with tempfile.TemporaryDirectory() as d:
            _,r,_=self.fixture(d,'normal');self.assertEqual(r['model_status'],'build_verified')

    def test_cancelled_atomic_edit_preserves_whole_original_file(self):
        with tempfile.TemporaryDirectory() as d:
            root,r,p=self.fixture(d,'slow-write',.8,.3)
            self.assertEqual(r['model_status'],'timed_out')
            self.assertEqual((root/'work/repo/probe').read_text(),'before\n')
            self.assertEqual(list((root/'work/repo').glob('.evident-*')),[])

    def test_http_error_is_not_relabelled_agent_timeout_and_reservations_survive(self):
        with tempfile.TemporaryDirectory() as d:
            root,r,p=self.fixture(d,'http429',6,1)
            self.assertEqual(r['model_status'],'model_error')
            self.assertEqual(r['stop_reason'],'HTTPError')
            ledger=json.loads((root/'ledger.json').read_text())
            self.assertEqual(len(ledger['records']),3)
            self.assertTrue(all(row['status']!='settled' for row in ledger['records']))
            statuses=[json.loads(row)['http_status'] for row in (root/'output/transport-observations.jsonl').read_text().splitlines()]
            self.assertEqual(statuses,[429,429,429])
