"""Real archive/round consumers with inert external transports; no Agent/model/build."""
import contextlib
import copy
import hashlib
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tools.evident_eval import vm_bridge as bridge, vm_link as link
from tools.evident_eval import vm_experiment as driver, platform_rounds as platform, local_rounds as local
from tools.evident_eval.source import save, sha, inventory
from tools.evident_eval.tests.test_vm_posix_archive import tar_fixture


def module(test):
    test.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_posix_rounds'),
                         'archive rounds need a real production admission and feedback adapter')
    return importlib.import_module('tools.evident_eval.vm_posix_rounds')


def frozen_config(website_r1=False):
    if website_r1:
        from tools.evident_eval.website_r1_vm import disabled_template
        config=disabled_template([bridge.ECTRANS]+['fixture-%03d'%i for i in range(199)])
        config['vm_runner']['execution_enabled']=True
        config['vm_runner_sha256']=bridge.request_digest(config['vm_runner'])
        config['website_r1_frozen_inputs']={case:dict(ready=False,blocking_reason='isolated fixture',
            source_archive_sha256='c'*64,initial_log_sha256='b'*64) for case in config['case_ids']}
        config['provider']=dict(name='deepseek',model='deepseek-flash',protocol='responses',endpoint='https://api.deepseek.com/responses')
        return config
    config=bridge.template_config_for(bridge.PILOT_CASES)
    for cid,route in config['vm_runner']['routes'].items():
        route['frozen_files']=[dict(path='run.sh',bytes=1,sha256='1'*64)]
        route['case_inventory']=[dict(path='manifest.json',bytes=1,sha256='2'*64)]
        if cid==bridge.PYBIGWIG:
            route['native_proof']=dict(status='local_native_x86_probe_qualification_accepted',vm_uuid=bridge.VM_UUID,
                engine_id=bridge.ENGINE,runtime_id=bridge.CORE_IMAGE,boot_id='fixture',sha256='3'*64,path=bridge.BASE+'/proof')
    config['vm_runner']['routes'][bridge.ECTRANS]['source_return_mode']='posix_archive_v1'
    config['vm_runner']['execution_enabled']=True
    config['vm_runner_sha256']=bridge.request_digest(config['vm_runner'])
    return config


class FlatSFTP:
    def __init__(self,files):self.files=files
    def get_channel(self):return self
    def settimeout(self,value):pass
    def open(self,name,mode):
        if mode!='rb':raise AssertionError('fixture transport is read-only')
        return self.files[name].open('rb')


class FlatClient:
    def __init__(self,files):self.files=files
    @contextlib.contextmanager
    def open_sftp(self):yield FlatSFTP(self.files)


def returned_round(root,number=1,start=None,request_override=None,log_override=None,history_mutator=None,external_mutator=None,website_r1=False):
    """Hand-built native outputs; expected file inventory does not call archive helpers."""
    root.mkdir(parents=True)
    config=frozen_config(website_r1);cid=bridge.ECTRANS
    config.update(agent_package='D:/fixture/agent.zip',source_archive='D:/fixture/source.zip',source_archive_sha256='c'*64,case_manifest='D:/fixture/cases.json',case_manifest_sha256='d'*64)
    guest=link.REMOTE+'/sessions/fixture/jobs/'+str(number)*32+'/workspace'
    process=dict(exit_code=0,watchdog_timeout=False,cleanup_error=None)
    source_files={'original':b'version zero\n','candidate':b'version one\n' if number==1 else b'version two\n'}
    source_files['roundtrip']=source_files['candidate']
    inv={label:{'code':dict(sha256=hashlib.sha256(data).hexdigest(),executable=True),
                'dangling':dict(link='generated/future')}
         for label,data in source_files.items()}
    original=platform.digest(inv['original']);canonical=platform.digest(inv['roundtrip'])
    if website_r1:
        from tools.evident_eval.case_catalog import digest
        original=digest(inv['original'])
    start=start or original
    config['vm_original_trees']={bridge.ECTRANS:original,bridge.PYBIGWIG:'9'*64}
    from tools.evident_eval.vm_authority import bound_config_sha256
    bound=bound_config_sha256(config)
    binding=dict(session_id='fixture'+str(number),config_sha256=bound,package_sha256=bridge.PACKAGE_SHA,case_id=cid,round=number)
    request=dict(schema='evident-vm-agent-request-v1',attempt_id=str(number)*32,case_id=cid,round=number,
        config_sha256='f'*64,config_binding_sha256=bound,broker=dict(binding=binding),
        case=dict(case_id=cid),agent_package=dict(sha256=bridge.PACKAGE_SHA),runner_root=link.REMOTE+'/sessions/fixture/staged/runner',previous=dict(rows=[]))
    if request_override is not None:request=copy.deepcopy(request_override)
    binding=request['broker']['binding']
    delivery=dict(status='verified',dsc=guest+'/output/agent-delivery/toy.dsc',dsc_sha256=hashlib.sha256(b'dsc\n').hexdigest(),
        candidate_hash=platform.digest(inv['candidate']),roundtrip_inventory_sha256=canonical,
        source_files=[dict(name='toy.tar',bytes=7,sha256=hashlib.sha256(b'source\n').hexdigest())],metadata_changes=[],identity=dict(Source='toy',Version='1'))
    result=dict(model_status='completed',stop_reason='model_finish',agent_delivery=copy.deepcopy(delivery),agent_process=process,
                agent_wall_seconds=1,cost_cny='0',reserved_cny='0')
    prior_rows=request.get('previous',{}).get('rows',[])
    histories=[]
    for previous in prior_rows:
        trajectory=[dict(observed='manual fixture round '+str(previous['round']))]
        histories.append(dict(case_id=cid,round=previous['round'],candidate_hash=previous['delivery']['roundtrip_inventory_sha256'],
            delivery=previous['delivery'],feedback=previous['validation'],quality=previous['quality'],trajectory=trajectory,
            trajectory_sha256=hashlib.sha256(json.dumps(trajectory).encode()).hexdigest()))
        if previous.get('quality_review') is not None:
            histories[-1]['quality_review']=previous['quality_review'];histories[-1]['quality_review_evidence']=previous['quality_review_evidence']
    if history_mutator:history_mutator(histories)
    input_log=log_override if log_override is not None else (b'complete synthetic build error for R1\n' if prior_rows else b'input log\n')
    external=dict(number=number,max_rounds=3,case_id=cid,original_hash=original,round_start_hash=start,
                  history=histories,log_sha256=hashlib.sha256(input_log).hexdigest(),feedback_source='local_development')
    if website_r1:external.update(max_rounds=1,original_hash=platform.digest(inv['original']),round_start_hash=platform.digest(inv['original']))
    if external_mutator:external_mutator(external)
    content={
        'workspace/input/case.json':json.dumps(dict(case_id=cid,external_round=external)).encode(),
        'workspace/input/initial-build.log':input_log,
        'workspace/input/external-history.json':json.dumps(external).encode(),
        'workspace/output/trajectory.json':json.dumps([dict(observed='manual fixture round '+str(number))]).encode(),
        'workspace/agent-process-receipt.json':json.dumps(process).encode(),
        'workspace/output/case-result.json':json.dumps(result).encode(),
        'workspace/output/agent-delivery/toy.dsc':b'dsc\n',
        'workspace/output/agent-delivery/toy.tar':b'source\n'}
    rows=[dict(path=name,kind='file',mode=0o644,data=data) for name,data in content.items()]
    for label,prefix in [('original','workspace/original-source'),('candidate','workspace/work/repo'),('roundtrip','workspace/output/agent-delivery/roundtrip')]:
        rows += [dict(path=prefix+'/code',kind='file',mode=0o755,data=source_files[label]),
                 dict(path=prefix+'/dangling',kind='symlink',mode=0o777,link='generated/future')]
    files=[{k:v for k,v in row.items() if k not in ('kind','data')} for row in rows]
    for item,row in zip(files,rows):
        if row['kind']=='file':item.update(bytes=len(row['data']),sha256=hashlib.sha256(row['data']).hexdigest())
    raw=dict(schema='evident-vm-agent-receipt-v1',workspace=guest,
        **{k:request[k] for k in ('attempt_id','case_id','round','config_sha256','config_binding_sha256')},
        binding=binding,request_sha256=link.digest(request),vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,
        final_probe=dict(complete=True,processes=[],containers=[]),agent_process=process,result=result,delivery=delivery,
        original_inventory=inv['original'],candidate_inventory=inv['candidate'],roundtrip_inventory=inv['roundtrip'],files=files)
    receipt=json.dumps(raw).encode();native=root/'native.tar'
    tar_fixture(native,[dict(path='receipt.json',kind='file',mode=0o600,data=receipt)]+rows)
    meta=dict(path='/fixture/raw.tar',bytes=native.stat().st_size,sha256=sha(native),receipt_sha256=hashlib.sha256(receipt).hexdigest(),receipt_mode=0o600)
    obj=link.VMLink({},link.REMOTE+'/sessions/fixture');obj.client=FlatClient({'/fixture/raw.tar':native})
    with patch.object(obj,'receipt',return_value=raw),patch.object(obj,'_export_job_archive',return_value=meta),\
         patch.object(Path,'symlink_to',side_effect=AssertionError('Windows source links forbidden')),\
         patch.object(os,'symlink',side_effect=AssertionError('Windows source links forbidden')):
        returned=obj.fetch_archive(guest.rsplit('/workspace',1)[0],root/'download',request)
    audit=root/'download/native-audit';audit.mkdir()
    tree=audit/'source-trees.tar';tree_rows=[]
    for label,data in source_files.items():
        tree_rows += [dict(path=label,kind='directory',mode=0o750),dict(path=label+'/empty',kind='directory',mode=0o700),
            dict(path=label+'/code',kind='file',mode=0o755,data=data),dict(path=label+'/dangling',kind='symlink',mode=0o777,link='generated/future')]
    tar_fixture(tree,tree_rows)
    from tools.evident_eval import vm_posix_archive as arc
    index=arc.validate_archive(tree,roots=['original','candidate','roundtrip']);save(audit/'source-tree-index.json',index)
    quality=dict(status='clean',findings=[],changed_paths=['code'],net_modified=True,valid_repair=True,algorithm='generic-candidate-review-v3')
    proof=dict(schema='evident-posix-round-audit-v1',case_id=cid,round=number,request_sha256=link.digest(request),
        receipt_sha256=hashlib.sha256(receipt).hexdigest(),origin_archive_sha256=sha(native),
        candidate_hash=canonical,original_hash=original,worktree_hash=delivery['candidate_hash'],dsc_sha256=delivery['dsc_sha256'],
        round_start_hash=start,source_tree_archive_sha256=sha(tree),source_tree_restore_verified=True,
        quality=quality,replay=dict(verified=True,net_modified=True),Agent_started=False,model_calls=0)
    save(audit/'audit-proof.json',proof)
    returned['native_audit']=dict(directory=str(audit),files=[dict(relative=p.name,bytes=p.stat().st_size,sha256=sha(p)) for p in audit.iterdir()])
    row=dict(case_id=cid,round=number,workspace=str(root/'download/workspace'),vm_guest_workspace=guest,
        original_hash=original,round_start_hash=start,status='running')
    return config,request,returned,row,raw


class InertBuildTransport:
    corrupt_candidate=False
    def __init__(self,vm):pass
    def execute(self,request,files,out):
        # No process: synthetic failure; real VMBridge must bind and verify it.
        (out/'build.log').write_bytes(b'complete synthetic build error for R1\n')
        (out/'check.log').write_bytes(b'synthetic check succeeded\n')
        evidence=[dict(path=name,bytes=(out/name).stat().st_size,sha256=sha(out/name)) for name in ('build.log','check.log')]
        raw={k:copy.deepcopy(request[k]) for k in ('attempt_id','case_id','round','candidate_hash','dsc_sha256','source_files')}
        raw.update(schema='evident-vm-receipt-v1',feedback_source='local_development',request_sha256=bridge.request_digest(request),
            vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,image_id=request['route']['image_id'],script_sha256=request['route']['script_sha256'],
            status='source_failure',phase='build',returncode=1,check_returncode=0,log_complete=True,log='build.log',check_log='check.log',
            files=evidence,artifacts=[],immutable_case_verified=True,input_verified=True,
            final_probe=dict(complete=True,processes=[],containers=[]))
        if self.corrupt_candidate:raw['candidate_hash']='0'*64
        save(out/'receipt.json',raw);return raw
    def probe(self,request):
        from tools.evident_eval.vm_authority import HostProbe
        return HostProbe({k:request[k] for k in ('attempt_id','case_id','round','candidate_hash')},(),(),True)


def actual_driver(root,config):
    obj=driver.Experiment.__new__(driver.Experiment);obj.run_dir=root;root.mkdir(exist_ok=True)
    obj.config=config;return obj


def validated_first(root):
    config,request,returned,row,raw=returned_round(root/'r1')
    obj=actual_driver(root/'run',config)
    obj.finalize(row,Path(row['workspace']),raw,returned,[],request=request)
    with patch.object(local,'frozen',return_value=(config,{bridge.ECTRANS:dict(case_id=bridge.ECTRANS)})), \
         patch.object(bridge,'SshTransport',InertBuildTransport),patch.object(bridge,'HOST_SERIAL',root/'serial'), \
         patch('tools.evident_eval.vm_resources.host_check'),patch('tools.evident_eval.vm_resources.host_snapshot',return_value={}):
        first=local.validate_case(obj.run_dir,bridge.ECTRANS,1)
    return obj,config,first


def request_second(obj,config,first):
    class TransferOnly:
        def install_feedback(self,bundle):pass
    previous=obj.previous([first],TransferOnly())
    _,stage,_,binding=__import__('tools.evident_eval.tests.test_vm_experiment',fromlist=['ExperimentTests']).ExperimentTests().request_fixture()
    for key,field in [('agent_package','package_sha256'),('source_archive','source_archive_sha256'),('case_manifest','case_manifest_sha256')]:
        stage[key]['sha256']=config[field]
    from tools.evident_eval.vm_authority import bound_config_sha256
    binding=dict(binding,case_id=bridge.ECTRANS,round=2,config_sha256=bound_config_sha256(config),package_sha256=config['package_sha256'])
    return driver.request_for(config,stage,dict(case_id=bridge.ECTRANS),2,binding,'http://127.0.0.1:1',previous,'2'*32)


class PosixRoundsTests(unittest.TestCase):
    def test_website_R1_consumes_compact_native_proof_and_actual_Agent_hash_metadata(self):
        m=module(self)
        with tempfile.TemporaryDirectory() as tmp:
            config,request,returned,row,raw=returned_round(Path(tmp)/'r1',website_r1=True)
            native_original=row['original_hash']
            self.assertNotEqual(native_original,platform.digest(raw['original_inventory']))
            result=m.finalize_round(row,returned,request,[],config)
            self.assertEqual(result['status'],'delivered')
            self.assertEqual(result['original_hash'],native_original)
            self.assertEqual(m.verified_delivery(result,config)['dsc_sha256'],raw['delivery']['dsc_sha256'])

    def test_website_R1_does_not_accept_an_unrelated_or_mixed_input_hash(self):
        m=module(self)
        with tempfile.TemporaryDirectory() as tmp:
            for kind in ('wrong','mixed'):
                def mutate(external):
                    external['round_start_hash']='0'*64 if kind=='wrong' else '1'*64
                config,request,returned,row,raw=returned_round(Path(tmp)/kind,website_r1=True,external_mutator=mutate)
                with self.subTest(kind=kind),self.assertRaisesRegex(ValueError,'guest_input_identity_changed'):
                    m.finalize_round(row,returned,request,[],config)

    def test_explicit_frozen_route_only_and_default_pair_unchanged(self):
        m=module(self);config=frozen_config()
        self.assertTrue(m.enabled(config,bridge.ECTRANS))
        self.assertFalse(m.enabled(config,bridge.PYBIGWIG))
        self.assertFalse(m.enabled(bridge.template_config(),bridge.CORE))
        bad=copy.deepcopy(config);bad['vm_runner']['routes'][bridge.ECTRANS]['source_return_mode']='guess'
        with self.assertRaises(ValueError):m.enabled(bad,bridge.ECTRANS)
        bad=copy.deepcopy(config);bad['vm_runner']['routes'][bridge.ECTRANS]['source_return_mode']=None
        with self.assertRaises(ValueError):m.enabled(bad,bridge.ECTRANS)

    def test_real_archive_admission_and_again_delivery_preserve_original_and_start(self):
        m=module(self)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config,request,returned,row,raw=returned_round(root/'r1')
            first=m.finalize_round(row,returned,request,[],config)
            self.assertEqual(first['status'],'delivered');self.assertEqual(first['quality']['changed_paths'],['code'])
            self.assertFalse((Path(first['workspace'])/'work/repo').exists())
            self.assertFalse((Path(first['workspace'])/'original-source').exists())
            m.verified_delivery(first,config)
            config2,request2,returned2,row2,raw2=returned_round(root/'r2',2,first['delivery']['roundtrip_inventory_sha256'])
            with self.assertRaises(ValueError,msg='R2 without actual R1 feedback/request history must be refused'):
                m.finalize_round(row2,returned2,request2,[first],config2)

    def test_driver_archive_build_feedback_and_R2_request_use_real_validators(self):
        m=module(self)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config,request,returned,row,raw=returned_round(root/'r1')
            obj=actual_driver(root/'run',config)
            first=obj.finalize(row,Path(row['workspace']),raw,returned,[],request=request)
            case=dict(case_id=bridge.ECTRANS)
            with patch.object(local,'frozen',return_value=(config,{bridge.ECTRANS:case})), \
                 patch.object(bridge,'SshTransport',InertBuildTransport),patch.object(bridge,'HOST_SERIAL',root/'build-serial'), \
                 patch('tools.evident_eval.vm_resources.host_check'),patch('tools.evident_eval.vm_resources.host_snapshot',return_value={}):
                first=local.validate_case(obj.run_dir,bridge.ECTRANS,1)
            self.assertEqual(first['validation']['status'],'build_failed')
            self.assertEqual(first['validation']['candidate_hash'],first['delivery']['roundtrip_inventory_sha256'])
            local.validate_feedback(first,first['validation'],config)
            self.assertEqual(local.next_round([first]),2)
            class FeedbackSink:
                def install_feedback(self,bundle):
                    # Transfer boundary only: verify byte/hash facts in the actual generated bundle.
                    for item in bundle['files']:
                        if sha(Path(bundle['stage_dir'])/item['path'])!=item['sha256']:raise AssertionError('bad transfer fixture')
            previous=obj.previous([first],FeedbackSink())
            self.assertNotIn('posix_archive',previous['rows'][0], 'native guest must validate its real original/delivery trees')
            self.assertEqual(previous['rows'][0]['validation']['candidate_hash'],first['delivery']['roundtrip_inventory_sha256'])
            _,stage,case0,binding0=__import__('tools.evident_eval.tests.test_vm_experiment',fromlist=['ExperimentTests']).ExperimentTests().request_fixture()
            for key,field in [('agent_package','package_sha256'),('source_archive','source_archive_sha256'),('case_manifest','case_manifest_sha256')]:
                stage[key]['sha256']=config[field]
            from tools.evident_eval.vm_authority import bound_config_sha256
            binding=dict(binding0,case_id=bridge.ECTRANS,round=2,config_sha256=bound_config_sha256(config),package_sha256=config['package_sha256'])
            req2=driver.request_for(config,stage,case,2,binding,'http://127.0.0.1:1',previous,'2'*32)
            self.assertEqual(req2['previous']['rows'][0]['delivery']['roundtrip_inventory_sha256'],first['delivery']['roundtrip_inventory_sha256'])
            staged=Path(obj.paths(bridge.ECTRANS,1)[0])/'guest-feedback'
            log=staged/'independent-final-workspace/output'
            self.assertTrue(any(p.read_bytes()==b'complete synthetic build error for R1\n' for p in log.rglob('build.log')))
            cfg2,req2,returned2,row2,raw2=returned_round(root/'r2',2,first['delivery']['roundtrip_inventory_sha256'],request_override=req2)
            second=obj.finalize(row2,Path(row2['workspace']),raw2,returned2,[first],request=req2)
            self.assertEqual(second['status'],'delivered')
            self.assertEqual(second['round_start_hash'],first['delivery']['roundtrip_inventory_sha256'])
            self.assertEqual(len(obj.book()['cases'][bridge.ECTRANS]),2)

    def test_receipt_candidate_drift_blocks_feedback_and_round_two(self):
        m=module(self)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config,request,returned,row,raw=returned_round(root/'r1')
            obj=actual_driver(root/'run',config);obj.finalize(row,Path(row['workspace']),raw,returned,[],request=request)
            with patch.object(local,'frozen',return_value=(config,{bridge.ECTRANS:dict(case_id=bridge.ECTRANS)})), \
                 patch.object(bridge,'SshTransport',InertBuildTransport),patch.object(bridge,'HOST_SERIAL',root/'serial'), \
                 patch.object(InertBuildTransport,'corrupt_candidate',True), \
                 patch('tools.evident_eval.vm_resources.host_check'),patch('tools.evident_eval.vm_resources.host_snapshot',return_value={}):
                with self.assertRaisesRegex(ValueError,'receipt_identity'):
                    local.validate_case(obj.run_dir,bridge.ECTRANS,1)
            self.assertIsNone(local.next_round([obj.book()['cases'][bridge.ECTRANS][0]]))
            self.assertFalse((Path(row['workspace'])/'output/local-build-feedback.json').exists())

    def test_fresh_claim_exports_and_consumes_real_archive_once(self):
        module(self)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);config,request,returned,row,raw=returned_round(root/'r1')
            obj=link.VMLink({},link.REMOTE+'/sessions/fixture')
            audit_remote=obj.root+'/audits/new-'+request['attempt_id']
            audit_path=Path(returned['native_audit']['directory'])
            exported=dict(files=[dict(item,path=audit_remote+'/'+item['relative']) for item in returned['native_audit']['files']])
            maps={'/fixture/raw.tar':Path(returned['archive']['path'])}
            maps.update({item['path']:audit_path/item['relative'] for item in exported['files']})
            obj.client=FlatClient(maps)
            meta=dict(path='/fixture/raw.tar',bytes=returned['archive']['bytes'],sha256=returned['archive']['sha256'],
                      receipt_sha256=returned['receipt']['sha256'],receipt_mode=0o600)
            def external_python(code,*args,**kwargs):
                return json.dumps(exported if len(args)==5 else dict(pid=1234)).encode()
            obj.python=external_python
            obj.write=lambda name,value:obj.root+'/'+name
            claim=dict(attempt_id=request['attempt_id'],case_id=request['case_id'],round=1,candidate_hash=link.digest(request))
            job,_=obj.start_agent(request,b'inert synthetic token',claim=claim)
            with patch.object(obj,'receipt',return_value=raw),patch.object(obj,'_export_job_archive',return_value=meta), \
                 patch.object(Path,'symlink_to',side_effect=AssertionError('host links forbidden')), \
                 patch.object(os,'symlink',side_effect=AssertionError('host links forbidden')):
                actual=obj.fetch_new_archive(job,root/'fresh-return',request,claim=claim)
                self.assertEqual(json.loads(Path(actual['receipt']['path']).read_bytes()),raw)
                self.assertFalse((root/'fresh-return/workspace').exists())
                with self.assertRaises(ValueError):obj.fetch_new_archive(job,root/'again',request,claim=claim)
            self.assertFalse((root/'again').exists())

    def test_independent_quality_requirement_survives_generic_clean_next_candidate(self):
        m=module(self)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);obj,config,first=validated_first(root)
            output=Path(first['workspace'])/'independent-final-workspace/output'
            log=output/'independent-reproduction.log';log.write_bytes(b'required output missing\n')
            first['quality_review']=dict(status='rejected',summary='required output missing',evidence=[],
                reproduction=dict(log_path=str(log),log_sha256=sha(log)))
            review=output/'independent-review.json';save(review,first['quality_review'])
            first['quality_review_evidence']=dict(path=str(review),sha256=sha(review))
            request2=request_second(obj,config,first)
            cfg2,request2,returned2,row2,raw2=returned_round(root/'r2',2,first['delivery']['roundtrip_inventory_sha256'],request_override=request2)
            second=m.finalize_round(row2,returned2,request2,[first],cfg2)
            self.assertTrue(second.get('quality_review_required'),'generic clean must not erase independent required feedback')
            self.assertEqual(second['required_quality_review']['review']['summary'],'required output missing')
            self.assertEqual(local.quality_status(second),'review_required')

    def test_unsupported_archive_recovery_refuses_before_reading_intents_or_credentials(self):
        module(self)
        with tempfile.TemporaryDirectory() as tmp:
            obj=actual_driver(Path(tmp),frozen_config())
            with patch.object(platform,'read',side_effect=AssertionError('unsupported recovery read old state')):
                with self.assertRaisesRegex(ValueError,'POSIX_archive_recovery_not_supported'):
                    obj.recover(bridge.ECTRANS,1)

    def test_R2_rejects_self_consistent_log_or_history_that_drops_real_R1_feedback(self):
        m=module(self)
        for drift in ('log','history','case','external-case','max-rounds','feedback-source'):
            with self.subTest(drift=drift),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);obj,config,first=validated_first(root)
                request2=request_second(obj,config,first)
                kwargs={}
                if drift=='log':kwargs['log_override']=b'self-consistent but unrelated log\n'
                elif drift=='history':kwargs['history_mutator']=lambda histories:histories[0].pop('feedback')
                elif drift=='case':request2['case']['package']={'name':'declared-but-missing','version':'1'}
                elif drift=='external-case':kwargs['external_mutator']=lambda value:value.update(case_id='other')
                elif drift=='max-rounds':kwargs['external_mutator']=lambda value:value.update(max_rounds=99)
                else:kwargs['external_mutator']=lambda value:value.update(feedback_source='official_development_validation')
                cfg2,req2,returned2,row2,raw2=returned_round(root/'r2',2,first['delivery']['roundtrip_inventory_sha256'],request_override=request2,**kwargs)
                with self.assertRaises(ValueError,msg='R2 real input must equal the complete bound previous round'):
                    m.finalize_round(row2,returned2,req2,[first],cfg2)

    def test_final_selection_refuses_even_filtered_archive_rows_before_writing_empty_selection(self):
        m=module(self)
        for state in ('unchanged','duplicate','quality_rejected'):
            with self.subTest(state=state),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);config,request,returned,row,raw=returned_round(root/'r1')
                row=m.finalize_round(row,returned,request,[],config);row['status']=state
                book=dict(cases={bridge.ECTRANS:[row],bridge.PYBIGWIG:[]})
                with self.assertRaisesRegex(ValueError,'POSIX_archive_final_selection_not_supported'):
                    local._final_selection(root,config,book)
                self.assertFalse((root/'final-selection.json').exists())

    def test_full_mode_mismatch_between_terminal_tar_and_native_tree_tar_is_refused(self):
        m=module(self)
        from tools.evident_eval import vm_posix_archive as arc
        with tempfile.TemporaryDirectory() as tmp:
            config,request,returned,row,raw=returned_round(Path(tmp)/'r1')
            audit=Path(returned['native_audit']['directory']);tree=audit/'source-trees.tar';members=[]
            with tarfile.open(tree,'r:') as source:
                for member in source:
                    item=dict(path=member.name,mode=0o751 if member.name=='candidate/code' else member.mode)
                    if member.isdir():item['kind']='directory'
                    elif member.issym():item.update(kind='symlink',link=member.linkname)
                    else:item.update(kind='file',data=source.extractfile(member).read())
                    members.append(item)
            tar_fixture(tree,members)
            index=arc.validate_archive(tree,roots=['original','candidate','roundtrip']);save(audit/'source-tree-index.json',index)
            proof=json.loads((audit/'audit-proof.json').read_bytes());proof['source_tree_archive_sha256']=sha(tree);save(audit/'audit-proof.json',proof)
            for entry in returned['native_audit']['files']:
                entry.update(bytes=(audit/entry['relative']).stat().st_size,sha256=sha(audit/entry['relative']))
            with self.assertRaises(ValueError,msg='0755 and 0751 are both executable but are not the same terminal mode'):
                m.finalize_round(row,returned,request,[],config)

    def test_stale_start_proof_source_or_attachment_never_enters_round_book(self):
        m=module(self)
        for kind in ('start','proof','tree','attachment'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as tmp:
                config,request,returned,row,raw=returned_round(Path(tmp)/'r1')
                if kind=='start':row['round_start_hash']='0'*64
                elif kind=='proof':
                    p=Path(returned['native_audit']['directory'])/'audit-proof.json';q=json.loads(p.read_bytes());q['round']=2;save(p,q)
                elif kind=='tree':(Path(returned['native_audit']['directory'])/'source-trees.tar').write_bytes(b'tampered')
                else:
                    # raw tar attachment drift is detected by the actual archive consumer/admission.
                    Path(returned['archive']['path']).write_bytes(b'tampered')
                with self.assertRaises(ValueError):m.finalize_round(row,returned,request,[],config)
                self.assertFalse((Path(row['workspace'])/'output/local-quality.json').exists())

    def test_fresh_archive_export_needs_in_memory_started_claim_not_old_cache(self):
        m=module(self)
        self.assertTrue(hasattr(link.VMLink,'fetch_new_archive'),'fresh export requires a distinct claimed-new-episode API')
        with tempfile.TemporaryDirectory() as tmp:
            config,request,returned,row,raw=returned_round(Path(tmp)/'r1')
            obj=link.VMLink({},link.REMOTE+'/sessions/fixture')
            with self.assertRaises(ValueError):obj.fetch_new_archive(raw['workspace'].rsplit('/workspace',1)[0],Path(tmp)/'new',request,
                claim=dict(attempt_id=request['attempt_id'],case_id=request['case_id'],round=1,candidate_hash=link.digest(request)))


@unittest.skipUnless(os.name=='posix','native Linux links/modes; Windows never impersonates POSIX')
class NativePosixRoundChain(unittest.TestCase):
    def test_native_prepare_keeps_links_modes_original_and_full_R1_feedback_before_R2_delivery(self):
        self.native_chain(website_r1=False)
    def test_website_native_snapshot_keeps_compact_proof_and_Agent_metadata_through_delivery(self):
        self.native_chain(website_r1=True)
    def native_chain(self,*,website_r1):
        m=module(self)
        from tools.evident_eval import vm_agent,vm_posix_archive as arc
        from tools.evident_eval.vm_authority import bound_config_sha256
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);session=root/'native-session';job=session/'jobs'/('a'*32);ws=job/'workspace'
            for folder in ('input','output/agent-delivery','original-source/empty','work/repo','output/agent-delivery/roundtrip'):
                (ws/folder).mkdir(parents=True,exist_ok=True)
            original=ws/'original-source';(original/'code').write_bytes(b'version zero\n');(original/'code').chmod(0o751)
            (original/'empty').chmod(0o700)
            os.symlink('generated/future',original/'dangling');os.symlink('code',original/'target');os.symlink('target',original/'chain')
            for destination in (ws/'work/repo',ws/'output/agent-delivery/roundtrip'):
                shutil.copytree(original,destination,symlinks=True,dirs_exist_ok=True)
                (destination/'code').write_bytes(b'version one\n')
            dsc=ws/'output/agent-delivery/toy.dsc';dsc.write_bytes(b'dsc\n')
            source=dsc.parent/'toy.tar';source.write_bytes(b'source\n')
            config=frozen_config(website_r1);config.update(max_build_attempts=0,
                vm_original_trees={bridge.ECTRANS:platform.digest(inventory(original)),bridge.PYBIGWIG:'9'*64})
            if website_r1:
                from tools.evident_eval.case_catalog import digest
                config['vm_original_trees'][bridge.ECTRANS]=digest(inventory(original))
            config.pop('case_manifest',None);config.pop('case_manifest_sha256',None)
            config['agent_package']=str(root/'unused-agent.zip');config['source_archive']=str(root/'unused-source.zip')
            config['source_archive_sha256']=hashlib.sha256(b'unused source').hexdigest()
            Path(config['source_archive']).write_bytes(b'unused source')
            cfg=root/'config.json';save(cfg,config);bound=bound_config_sha256(config)
            binding=dict(session_id='native-fixture',case_id=bridge.ECTRANS,round=1,config_sha256=bound,package_sha256=bridge.PACKAGE_SHA)
            request=dict(schema='evident-vm-agent-request-v1',attempt_id='a'*32,case_id=bridge.ECTRANS,round=1,
                config_path=str(cfg),config_sha256=sha(cfg),config_binding_sha256=bound,broker=dict(binding=binding),
                agent_package=dict(path=config['agent_package'],sha256=bridge.PACKAGE_SHA),
                source_archive=dict(path=config['source_archive'],sha256=config['source_archive_sha256']),
                path_mapping=[dict(host=config[key],guest=config[key]) for key in ('agent_package','source_archive')],case=dict(case_id=bridge.ECTRANS),previous=dict(rows=[]))
            save(job/'request.json',request)
            delivery=dict(status='verified',dsc=str(dsc),dsc_sha256=sha(dsc),candidate_hash=platform.digest(inventory(ws/'work/repo')),
                roundtrip_inventory_sha256=platform.digest(inventory(dsc.parent/'roundtrip')),source_files=[dict(name=source.name,bytes=source.stat().st_size,sha256=sha(source))],metadata_changes=[],identity=dict(Source='toy',Version='1'))
            process=dict(exit_code=0,watchdog_timeout=False,cleanup_error=None)
            result=dict(model_status='completed',stop_reason='model_finish',agent_delivery=copy.deepcopy(delivery),agent_process=process)
            external=dict(number=1,max_rounds=3,case_id=bridge.ECTRANS,original_hash=config['vm_original_trees'][bridge.ECTRANS],
                round_start_hash=config['vm_original_trees'][bridge.ECTRANS],history=[],log_sha256=hashlib.sha256(b'original toy log\n').hexdigest(),feedback_source='local_development')
            if website_r1:external.update(max_rounds=1,original_hash=platform.digest(inventory(original)),round_start_hash=platform.digest(inventory(original)))
            case=dict(case_id=bridge.ECTRANS,external_round=external)
            save(ws/'input/case.json',case);save(ws/'input/external-history.json',external)
            (ws/'input/initial-build.log').write_bytes(b'original toy log\n')
            save(ws/'output/trajectory.json',[dict(observed='native R1 manual fixture')]);save(ws/'output/case-result.json',result)
            save(ws/'agent-process-receipt.json',process)
            raw=dict(schema='evident-vm-agent-receipt-v1',workspace=str(ws),request_sha256=link.digest(request),binding=binding,
                **{k:request[k] for k in ('attempt_id','case_id','round','config_sha256','config_binding_sha256')},
                vm_uuid=bridge.VM_UUID,engine_id=bridge.ENGINE,agent_process=process,result=result,delivery=delivery,
                original_inventory=inventory(original),candidate_inventory=inventory(ws/'work/repo'),roundtrip_inventory=inventory(dsc.parent/'roundtrip'),
                final_probe=dict(complete=True,processes=[],containers=[]),files=vm_agent.evidence(job))
            save(job/'receipt.json',raw)
            claim=dict(attempt_id='a'*32,case_id=bridge.ECTRANS,round=1,candidate_hash=link.digest(request))
            # Execute the production archive script locally, never its launcher or Agent.
            obj=object.__new__(link.VMLink);obj.root=str(session)
            def local_python(code,*args,**kwargs):
                import sys
                output=io.StringIO()
                with patch.object(sys,'argv',['offline-export',*map(str,args)]),contextlib.redirect_stdout(output):exec(compile(code,'offline-export','exec'),{})
                return output.getvalue().encode()
            obj.python=local_python
            exported=obj._export_job_archive(job,raw,read_only=False)
            audit=session/'audits'/('new-'+request['attempt_id'])
            audit_meta=m.snapshot_round(job/'request.json',job,audit,session,claim)
            # fetch_archive is the same real consumer used on Windows; external SFTP only is inert.
            obj.client=FlatClient({exported['path']:Path(exported['path'])})
            with patch.object(obj,'receipt',return_value=raw),patch.object(obj,'_export_job_archive',return_value=exported):
                returned=obj.fetch_archive(str(job),root/'host-return',request)
            returned['native_audit']=dict(directory=str(audit),files=[{k:v for k,v in f.items() if k!='path'} for f in audit_meta['files']])
            row=dict(case_id=bridge.ECTRANS,round=1,workspace=str(root/'host-return/workspace'),vm_guest_workspace=str(ws),
                original_hash=external['original_hash'],round_start_hash=external['round_start_hash'],status='running')
            if website_r1:row.update(original_hash=config['vm_original_trees'][bridge.ECTRANS],round_start_hash=config['vm_original_trees'][bridge.ECTRANS])
            host=actual_driver(root/'host-run',config)
            row=host.finalize(row,Path(row['workspace']),raw,returned,[],request=request)
            if website_r1:
                self.assertEqual(platform.read(audit/'audit-proof.json')['original_hash'],config['vm_original_trees'][bridge.ECTRANS])
                self.assertEqual(row['status'],'delivered')
                self.assertEqual(m.verified_delivery(row,config)['dsc_sha256'],delivery['dsc_sha256'])
                return
            with patch.object(local,'frozen',return_value=(config,{bridge.ECTRANS:dict(case_id=bridge.ECTRANS)})), \
                 patch.object(bridge,'SshTransport',InertBuildTransport),patch.object(bridge,'HOST_SERIAL',root/'serial'), \
                 patch('tools.evident_eval.vm_resources.host_check'),patch('tools.evident_eval.vm_resources.host_snapshot',return_value={}):
                row=local.validate_case(host.run_dir,bridge.ECTRANS,1)
            class LocalTransfer:
                def install_feedback(self,bundle):
                    # External transfer: copy only the already validated production bundle.
                    for item in bundle['files']:
                        src=Path(bundle['stage_dir'])/item['path'];dest=ws/item['path']
                        dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dest)
            previous=host.previous([row],LocalTransfer())
            second_job=session/'jobs'/('b'*32);second_job.mkdir()
            def extract_source(argv,cwd,log):
                self.assertEqual(argv[:2],['dpkg-source','-x'])
                shutil.copytree(dsc.parent/'roundtrip',Path(argv[-1]),symlinks=True)
                Path(log).write_bytes(b'inert source extraction; no binary build\n')
            request2=dict(request,round=2,attempt_id='b'*32,previous=previous,case=dict(case_id=bridge.ECTRANS),
                broker=dict(binding=dict(binding,round=2,session_id='native-fixture-R2')))
            with patch.object(platform,'command',side_effect=extract_source):
                ext2=vm_agent.Executor().prepare(request2,second_job,config)
            second=second_job/'workspace'
            self.assertEqual(ext2['round_start_hash'],delivery['roundtrip_inventory_sha256'])
            self.assertEqual(ext2['original_hash'],external['original_hash'])
            self.assertEqual((second/'original-source/code').read_bytes(),b'version zero\n')
            self.assertEqual((second/'work/repo/code').read_bytes(),b'version one\n')
            self.assertEqual(os.readlink(second/'work/repo/dangling'),'generated/future')
            self.assertFalse((second/'work/repo/dangling').exists())
            self.assertEqual((second/'work/repo/chain').read_bytes(),b'version one\n')
            self.assertEqual((second/'work/repo/code').stat().st_mode&0o777,0o751)
            self.assertEqual((second/'work/repo/empty').stat().st_mode&0o777,0o700)
            self.assertEqual((second/'input/initial-build.log').read_bytes(),b'complete synthetic build error for R1\n')
            self.assertEqual(ext2['history'][0]['trajectory'][0]['observed'],'native R1 manual fixture')
            (second/'work/repo/code').write_bytes(b'version two\n')
            second_index=arc.capture_trees({'candidate':second/'work/repo'},root/'second-delivery.tar')
            arc.restore_archive(root/'second-delivery.tar',root/'second-restored',expected=second_index['entries'],roots=['candidate'])
            self.assertEqual((root/'second-restored/candidate/chain').read_bytes(),b'version two\n')
            # Finish another synthetic delivery, then consume it with the real R2 archive path.
            delivery_dir=second/'output/agent-delivery';delivery_dir.mkdir()
            shutil.copyfile(dsc,delivery_dir/'toy.dsc');shutil.copyfile(source,delivery_dir/'toy.tar')
            shutil.copytree(second/'work/repo',delivery_dir/'roundtrip',symlinks=True)
            delivery2=dict(delivery,dsc=str(delivery_dir/'toy.dsc'),candidate_hash=platform.digest(inventory(second/'work/repo')),
                           roundtrip_inventory_sha256=platform.digest(inventory(delivery_dir/'roundtrip')))
            result2=dict(result,agent_delivery=copy.deepcopy(delivery2))
            save(second/'agent-process-receipt.json',process);save(second/'output/case-result.json',result2)
            save(second/'output/trajectory.json',[dict(observed='native R2 manual fixture')]);save(second_job/'request.json',request2)
            raw2=dict(raw,workspace=str(second),request_sha256=link.digest(request2),binding=request2['broker']['binding'],
                attempt_id='b'*32,round=2,result=result2,delivery=delivery2,candidate_inventory=inventory(second/'work/repo'),
                roundtrip_inventory=inventory(delivery_dir/'roundtrip'),files=vm_agent.evidence(second_job))
            save(second_job/'receipt.json',raw2)
            claim2=dict(attempt_id='b'*32,case_id=bridge.ECTRANS,round=2,candidate_hash=link.digest(request2))
            export2=obj._export_job_archive(second_job,raw2,read_only=False)
            audit2=session/'audits'/('new-'+'b'*32)
            audit_meta2=m.snapshot_round(second_job/'request.json',second_job,audit2,session,claim2)
            obj.client=FlatClient({export2['path']:Path(export2['path'])})
            with patch.object(obj,'receipt',return_value=raw2),patch.object(obj,'_export_job_archive',return_value=export2):
                returned2=obj.fetch_archive(str(second_job),root/'second-host-return',request2)
            returned2['native_audit']=dict(directory=str(audit2),files=[{k:v for k,v in f.items() if k!='path'} for f in audit_meta2['files']])
            row2=dict(case_id=bridge.ECTRANS,round=2,workspace=str(root/'second-host-return/workspace'),vm_guest_workspace=str(second),
                original_hash=external['original_hash'],round_start_hash=ext2['round_start_hash'],status='running')
            final2=host.finalize(row2,Path(row2['workspace']),raw2,returned2,[row],request=request2)
            self.assertEqual(final2['status'],'delivered')
            self.assertEqual(final2['original_hash'],row['original_hash'])
            self.assertNotEqual(final2['delivery']['roundtrip_inventory_sha256'],row['delivery']['roundtrip_inventory_sha256'])
            m.verified_delivery(final2,config)


if __name__=='__main__':unittest.main()
