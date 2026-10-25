"""I04 actual failure/proof/freeze/cleanup/isolated diagnosis/Agent citation."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch
from tools.evident_eval import official
from tools.evident_eval.child_environment import child_environment
from tools.evident_eval.tests.test_scene_freeze_lifecycle import prepare_runtime_clones


class FreezeIntegration(unittest.TestCase):
    def test_I04_fresh_link_and_crash_survive_cleanup_and_agent_cites_actual_diagnosis(self):
        from tools.evident_eval.layered_diagnostics import LayeredDiagnostics
        from tools.evident_eval.version_proof import load_trusted_contracts
        from tools.evident_eval.trace_strategy import capture_policy
        source=Path(__file__).resolve().parents[3]
        pinpath=source/'tools/evident_eval/tests/fixtures/scene_version_pins.json'
        digest=hashlib.sha256(pinpath.read_bytes()).hexdigest();pins=json.loads(pinpath.read_text())
        registry=load_trusted_contracts(pinpath,digest)
        tools=Path('/opt/buildbench-official10/offline-checks/investigation2-20261023/native-tools-v2')
        evidence=Path(os.environ['EVIDENT_ACCEPTANCE_DIR'])/'I04' if os.environ.get('EVIDENT_ACCEPTANCE_DIR') else None
        if evidence:evidence.mkdir(parents=True,exist_ok=False)
        with tempfile.TemporaryDirectory(prefix='evident-i04-') as tmp:
            root=Path(tmp);service=LayeredDiagnostics(root/'diagnostics',tools,'I04-finite-native',capture_policy=capture_policy(),
                contracts={'command-'+mode:registry.select(mode) for mode in ('static-crash','link-rsp')},
                diagnostic_image='sha256:184acd8f5618cef4f6ea0c50a2de3e26c07c4a22ebb031a2b8cc6abeb7a2cde4')
            for mode in ('static-crash','link-rsp'):
                out=root/mode;retained=out/'retained';retained.mkdir(parents=True)
                with tempfile.TemporaryDirectory(prefix='evident-i04-original-') as original:
                    original=Path(original);inp,compiler=prepare_runtime_clones(original,pins)
                    output=original/'output';output.mkdir()
                    name='evident-i04-'+uuid.uuid4().hex;docker=['docker','--host',official.SOCKET]
                    command=[*docker,'run','--rm','--name',name,'--pull=never','--network=none','--platform=linux/arm64',
                        '--privileged','--cpus=2','--cpuset-cpus=0,2','--memory=8g','--workdir','/code',
                        '-v',str(source)+':/code:ro','-v',str(inp)+':/input:ro','-v',str(compiler)+':/compiler:ro',
                        '-v',str(output)+':/output','-v',str(retained)+':/retained','--entrypoint','/usr/bin/python3',
                        official.IMAGE,'-B','-m','tools.evident_eval.tests.layered_freeze_fixture',mode]
                    try:process=subprocess.run(command,env=child_environment(),capture_output=True,text=True,timeout=110)
                    finally:cleanup=subprocess.run([*docker,'rm','-f',name],env=child_environment(),capture_output=True,text=True,timeout=15)
                    if evidence:
                        (evidence/(mode+'-freeze.json')).write_text(json.dumps(dict(command=command,returncode=process.returncode,stdout=process.stdout,stderr=process.stderr,cleanup_returncode=cleanup.returncode),indent=2))
                        shutil.copytree(retained,evidence/(mode+'-raw-retained'))
                    self.assertEqual(process.returncode,0,process.stdout+process.stderr)
                    self.assertTrue(cleanup.returncode==0 or 'No such container' in cleanup.stderr)
                cleaned_at=time.monotonic();self.assertFalse(original.exists())
                receipt=retained/'receipt.json';meta=json.loads(receipt.read_text())
                for item in meta['materials']:item['fixed_copy']=str(retained/Path(item['fixed_copy']).relative_to('/retained'))
                meta['scene_root']=str(retained/meta['scene_id']);receipt.write_text(json.dumps(meta,indent=2))
                before={str(p.relative_to(retained)):hashlib.sha256(p.read_bytes()).hexdigest() for p in retained.rglob('*') if p.is_file()}
                service.register(receipt)
                for disabled in ('off','basic'):
                    readonly=LayeredDiagnostics(root/('readonly-'+disabled),tools,'I04-finite-native',
                        contracts=service.contracts,capture_policy=capture_policy(disabled),diagnostic_image=service.diagnostic_image)
                    readonly.register(receipt)
                    refused=readonly.request(dict(step_id=meta['scene_id']+':'+meta['failure_id'],kind='test_crash'),900)
                    self.assertEqual(refused['real_diagnostic_runs'],0)
                    self.assertIn('post_failure_detail_disabled',refused['missing'])
                # Actual Agent controller invokes the diagnostic API and indexes its real log.
                for path in (source/'agents/evident-buildbench',source/'agents/evident-buildbench/tests'):
                    if str(path) not in sys.path:sys.path.insert(0,str(path));self.addCleanup(sys.path.remove,str(path))
                from test_managed_v2 import ManagedV2
                from src.controller import AutoRepairClient
                from src.runtime import RoundTimeBudget
                fixture=ManagedV2(methodName='runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
                backend=fixture.backend([])
                backend.get_diagnostic_capabilities=service.capabilities
                backend.request_diagnostic=lambda args,seconds:service.request(args,seconds)
                client=AutoRepairClient(fixture.ctx,fixture.model({}),feedback_backend=backend,time_budget=RoundTimeBudget(1200))
                key=meta['scene_id']+':'+meta['failure_id']
                valid_request=dict(step_id=key,kind='test_crash' if mode=='static-crash' else 'link_inputs')
                for seconds,cancel,reason in ((180,lambda:False,'budget_insufficient'),(900,lambda:True,'request_cancelled')):
                    runs=service.state['runs'];refused=service.request(valid_request,seconds,cancel)
                    self.assertEqual(refused['reason'],reason);self.assertEqual(refused['real_diagnostic_runs'],0)
                    self.assertEqual(service.state['runs'],runs)
                started=time.monotonic()
                active_before=client.time_budget.active_elapsed();paused_before=client.time_budget.paused
                result=client.dispatch('request_diagnostic',json.dumps(dict(kind='test_crash' if mode=='static-crash' else 'link_inputs',step_id=key,question='synthetic frozen evidence')))
                elapsed=time.monotonic()-started;active_delta=client.time_budget.active_elapsed()-active_before
                self.assertEqual(client.time_budget.paused,paused_before)
                self.assertGreaterEqual(active_delta,elapsed*.95)
                self.assertEqual(client.time_budget.total,1200)
                self.assertGreaterEqual(started,cleaned_at)
                self.assertEqual(result['status'],'observed',result)
                self.assertEqual(result['reproduction_status'],'reproduced',result)
                self.assertEqual(result['real_diagnostic_runs'],1,result)
                self.assertEqual(result['capture_policy'],capture_policy())
                cached_request={**valid_request,'diagnostic_request_id':'cached-'+mode}
                cached=service.request(cached_request,900)
                self.assertTrue(cached['cache_hit']);self.assertEqual(cached['real_diagnostic_runs'],0)
                self.assertEqual(service.request(cached_request,900),cached)
                with self.assertRaisesRegex(ValueError,'reused_diagnostic_request_identity'):
                    service.request({**cached_request,'question':'changed parameters'},900)
                another=service.request({**cached_request,'diagnostic_request_id':'another-'+mode},900)
                self.assertTrue(another['cache_hit']);self.assertEqual(another['real_diagnostic_runs'],0)
                self.assertEqual(another['observation_sha256'],hashlib.sha256(receipt.read_bytes()).hexdigest())
                ref=client.state.investigation.reference(result['evidence_id'])
                self.assertEqual(ref['sha256'],result['log_sha256'])
                self.assertEqual(ref['role'],'diagnostic_log')
                text=Path(result['log_path']).read_text()
                for token in (('SIGSEGV','fault','main','crash.c') if mode=='static-crash' else ('undefined reference',)):
                    self.assertIn(token,text)
                self.assertEqual({str(p.relative_to(retained)):hashlib.sha256(p.read_bytes()).hexdigest() for p in retained.rglob('*') if p.is_file()},before)
                self.assertEqual(fixture.calls,[])
                if evidence:
                    shutil.copy2(result['log_path'],evidence/(mode+'-diagnostic.log'))
                    (evidence/(mode+'-chain.json')).write_text(json.dumps(dict(result=result,agent_reference=ref,original_absent=not original.exists(),
                        cleanup_at=cleaned_at,diagnostic_started_at=started,diagnostic_wall_seconds=elapsed,
                        activity_seconds=active_delta,paused_before=paused_before,paused_after=client.time_budget.paused,
                        materials_sha256=before,models=0,official_cases=0),indent=2))
                if mode=='static-crash':
                    from tools.evident_eval import isolated_templates
                    isolated=isolated_templates.run_isolated_tree
                    for code in (7,0):
                        negative=LayeredDiagnostics(root/('negative-'+str(code)),tools,'I04-finite-native',
                            contracts=service.contracts,capture_policy=capture_policy(),diagnostic_image=service.diagnostic_image)
                        negative.register(receipt);actual_commands=[]
                        def fixed_executor(command,*args,**kwargs):
                            # Test-only executor fault after all v4 identity/material/template checks.
                            # Keep the real bwrap namespaces/private root and pinned gdb loader.
                            actual=[*command[:command.index('--')+1],'/.evident-tools/loader','--library-path','/.evident-tools/lib',
                                '/.evident-tools/bin/gdb-multiarch','--batch','--nh','--nx',
                                '--data-directory=/.evident-tools/share/gdb','-ex','set auto-load off',
                                '-ex','set debuginfod enabled off','-ex','echo synthetic executor log only\\n','-ex','quit '+str(code)]
                            actual_commands.append(actual)
                            return isolated(actual,*args,**kwargs)
                        with patch.object(isolated_templates,'run_isolated_tree',side_effect=fixed_executor):
                            observed=negative.request(valid_request,900)
                        self.assertEqual(len(actual_commands),1);self.assertEqual(observed['real_diagnostic_runs'],1)
                        self.assertEqual(observed['status'],'execution_failed' if code else 'observed',observed)
                        self.assertEqual(observed['reproduction_status'],'unknown' if code else 'not_reproduced')
                        self.assertFalse(observed['stack_obtained']);self.assertFalse(observed['source_location_available'])
                        self.assertIn('synthetic executor log only',Path(observed['log_path']).read_text())
                        if evidence:
                            shutil.copy2(observed['log_path'],evidence/('D07-executor-'+str(code)+'.log'))
                            (evidence/('D07-executor-'+str(code)+'.json')).write_text(json.dumps(dict(result=observed,
                                test_only_executor_override=True,actual_executor_argv=actual_commands[0],
                                original_contract_argv=observed['actual_argv']),indent=2))
                    self.assertEqual({str(p.relative_to(retained)):hashlib.sha256(p.read_bytes()).hexdigest() for p in retained.rglob('*') if p.is_file()},before)
            self.assertEqual(service.state['runs'],2)
            # Loss of a cached derived log requires a new execution, still subject to the two-run limit.
            cache_log=Path(result['log_path']);cache_log.rename(cache_log.with_suffix('.retained-before-cache-loss'))
            third=service.request({**valid_request,'diagnostic_request_id':'third-uncached'},900)
            self.assertEqual(third['reason'],'diagnostic_limit_reached',third)
            self.assertEqual(third['real_diagnostic_runs'],0);self.assertEqual(service.state['runs'],2)
            if evidence:(evidence/'policy-limits.json').write_text(json.dumps(dict(third=third,cumulative_runs=2,
                third_reason='owned cached derived log moved aside; original frozen inputs unchanged'),indent=2))


if __name__=='__main__':unittest.main()
