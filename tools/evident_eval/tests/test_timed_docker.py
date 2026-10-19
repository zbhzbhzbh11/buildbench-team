import json,os,pathlib,shutil,subprocess,sys,tempfile,time,unittest,uuid
import zipfile
from unittest.mock import patch
from tools.evident_eval.timed import supervise
from tools.evident_eval.source import save
from tools.evident_eval.delivery import DeliveryBuilder
from tools.evident_eval.environment_contract import digest

REPO=pathlib.Path(__file__).resolve().parents[3]

@unittest.skipUnless(os.environ.get('EVIDENT_TEST_CACHE_IMAGE') and shutil.which('docker'),'actual network-none Docker fixtures')
class TimedDocker(unittest.TestCase):
    def test_complete_real_runner_with_fake_model_preserves_phase_boundary(self):
        previous={name:value for name,value in sys.modules.items() if name=='src' or name.startswith('src.')}
        previous_path=list(sys.path)
        def restore_imports():
            for name in list(sys.modules):
                if name=='src' or name.startswith('src.'):sys.modules.pop(name,None)
            sys.modules.update(previous);sys.path[:]=previous_path
        self.addCleanup(restore_imports)
        from tools.evident_eval import runner
        from tools.evident_eval.source import sha
        from test_validator import toy_source
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d);run=root/'run';native=root/'native';run.mkdir();native.mkdir()
            case={'case_id':'toy-delivery','package':{'name':'toy','version':'1.0'},'platform':{'source_arch':'arm64','target_arch':'amd64','direction':'arm64-to-amd64'}}
            image=json.loads(subprocess.check_output(['docker','image','inspect',os.environ['EVIDENT_TEST_CACHE_IMAGE']]))[0]['Id']
            text=subprocess.check_output(['docker','run','--rm','--network','none',image,'dpkg-query','-W','-f=${Package}\t${Version}\t${Architecture}\t${db:Status-Status}\n'],text=True)
            installed=[]
            for line in text.splitlines():
                name,version,arch,status=line.split('\t')
                if status=='installed':installed.append({'package':name,'version':version,'arch':arch})
            contract={'case_id':'toy-delivery','package':case['package'],'target_arch':'amd64','coverage':'local_smoke','dependencies':[],'build':{'effective_timeout_seconds':180}}
            contract['contract_sha256']=digest(contract);execution={'image_id':image,'installed_sha256':digest(installed)}
            package=run/'agent.zip'
            with zipfile.ZipFile(package,'w') as archive:
                base=REPO/'agents/evident-buildbench'
                for path in list((base/'src').glob('*.py'))+[base/'src/prompt.txt',base/'agent.yaml',base/'README.md',base/'requirements.lock']:
                    archive.write(path,path.relative_to(base))
            ledger=root/'ledger.json';save(ledger,{'limit_cny':100,'records':[]})
            config=dict(frozen=True,code_commit=runner.git('rev-parse','HEAD'),package_sha256=sha(package),agent_package=package.name,
                case_ids=['toy-delivery'],mode='development',validation_mode='practical-v29',ledger_path=str(ledger),
                max_tool_rounds_per_attempt=30,max_output_tokens=16000,timeout_seconds=180,transport_retries=2,stagnation_rounds=7,max_build_attempts=3,
                agent_timing={'total_seconds':1200,'reserve_seconds':120,'adapter':'historical013-timed-v1'})
            save(run/'run-config.json',config);save(run/'freeze.json',config);save(run/'pending.json',{'toy-delivery':{'status':'pending'}})
            def prepare(archive,case,ws):
                repo=ws/'work/repo';repo.mkdir(parents=True);toy_source(repo,'bad\n');shutil.copytree(repo,ws/'original-source')
                (ws/'input/source').mkdir(parents=True);(ws/'output').mkdir();save(ws/'input/case.json',case);(ws/'input/initial-build.log').write_text('error: synthetic\n')
            def builder(ws,case,run,config,mode):return DeliveryBuilder(ws,contract,run,execution_template=execution,allowed_case_ids=['toy-delivery'])
            original=supervise
            def fixture_entry(command,ws,**kwargs):
                job_path=pathlib.Path(command[-2]);job=json.loads(job_path.read_text());job.update(fixture_mode='real-delivery',fixture_contract=contract,fixture_execution=execution);save(job_path,job)
                command=list(command);command[2]='tools.evident_eval.tests.timed_fixture'
                return original(command,ws,**kwargs)
            with patch.object(runner,'run_inputs',return_value=[{'case':case,'archive':'synthetic-only'}]),patch.object(runner,'validation_builder',side_effect=builder),patch.object(runner,'credentials',return_value='offline-fixture'),patch('tools.evident_eval.source.prepare_case',side_effect=prepare),patch('tools.evident_eval.timed.supervise',side_effect=fixture_entry):
                rows=runner.run_cases(run,native,['toy-delivery'])
            self.assertEqual(len(rows),1);row=rows[0]
            self.assertTrue(row['timed_repair_success'],row)
            self.assertTrue(row['independent_acceptance_after_agent_exit'])
            self.assertEqual(row['source_export']['dsc_sha256'],row['agent_delivery']['dsc_sha256'])
            self.assertEqual(row['actual_transport_attempts'],3)
            self.assertEqual(row['agent_process']['total_seconds'],1200)
            self.assertEqual(row['agent_process']['reserve_seconds'],120)
    def test_only_owned_container_is_cancelled(self):
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d);name='bb-timed-fixture-'+uuid.uuid4().hex[:10]
            script=root/'run.py'
            script.write_text('import subprocess,sys,pathlib\npathlib.Path(sys.argv[1]+"/candidate").write_text("whole file\\n")\nsubprocess.run(["docker","run","--rm","--network","none","--name",sys.argv[2],"--mount","type=bind,src="+sys.argv[1]+",dst=/candidate,readonly","--entrypoint","sleep",sys.argv[3],"30"])\n')
            try:
                result=supervise([sys.executable,str(script),str(root),name,os.environ['EVIDENT_TEST_CACHE_IMAGE']],root,total=5,reserve=2)
                self.assertTrue(result['owned_container_cleanup'])
                self.assertEqual((root/'candidate').read_text(),'whole file\n')
                self.assertFalse(subprocess.check_output(['docker','ps','-aq','--filter','name=^/'+name+'$'],text=True).strip())
            finally:subprocess.run(['docker','rm','-f',name],capture_output=True)

    def test_delivered_package_independently_builds_after_agent_exit(self):
        from test_validator import toy_source
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d);repo=root/'work/repo';repo.mkdir(parents=True);toy_source(repo,'bad\n')
            shutil.copytree(repo,root/'original-source');(root/'input/source').mkdir(parents=True);(root/'output').mkdir()
            case={'case_id':'toy-delivery','package':{'name':'toy','version':'1.0'},'platform':{'source_arch':'arm64','target_arch':'amd64'}}
            save(root/'input/case.json',case);(root/'input/initial-build.log').write_text('error: synthetic bad payload\n')
            image=json.loads(subprocess.check_output(['docker','image','inspect',os.environ['EVIDENT_TEST_CACHE_IMAGE']]))[0]['Id']
            text=subprocess.check_output(['docker','run','--rm','--network','none',image,'dpkg-query','-W','-f=${Package}\t${Version}\t${Architecture}\t${db:Status-Status}\n'],text=True)
            installed=[]
            for line in text.splitlines():
                name,version,arch,status=line.split('\t')
                if status=='installed':installed.append({'package':name,'version':version,'arch':arch})
            contract={'case_id':'toy-delivery','package':case['package'],'target_arch':'amd64','coverage':'local_smoke','dependencies':[],'build':{'effective_timeout_seconds':180}}
            contract['contract_sha256']=digest(contract);execution={'image_id':image,'installed_sha256':digest(installed)}
            job={'workspace':str(root),'agent_root':str(REPO/'agents/evident-buildbench'),'config':{'ledger_path':str(root/'ledger.json')},'fixture_mode':'real-delivery','case':case,'run':str(root),'total':20,'reserve':5,'fixture_contract':contract,'fixture_execution':execution}
            save(root/'job.json',job)
            process=supervise([sys.executable,'-m','tools.evident_eval.tests.timed_fixture',str(root/'job.json'),'{started}'],root,total=20,reserve=5,env={**os.environ,'PYTHONPATH':str(REPO)})
            result=json.loads((root/'output/case-result.json').read_text());self.assertEqual(result['model_status'],'build_verified',result)
            self.assertFalse(process['watchdog_timeout']);before=(root/'requests').read_text()
            builder=DeliveryBuilder(root,contract,root/'run',execution_template=execution,allowed_case_ids=['toy-delivery']);builder.attempt=1
            self.assertGreaterEqual(time.monotonic(),process['exited_monotonic'])
            final=builder(result['candidate_hash'],exported_source=result['agent_delivery'])
            self.assertEqual(final['status'],'success',final)
            self.assertEqual(final['source_export']['dsc_sha256'],result['agent_delivery']['dsc_sha256'])
            self.assertEqual((root/'requests').read_text(),before)
            dsc=pathlib.Path(result['agent_delivery']['dsc']);dsc.write_bytes(dsc.read_bytes()+b'changed')
            with self.assertRaises((ValueError,KeyError)):
                builder(result['candidate_hash'],exported_source=result['agent_delivery'])
