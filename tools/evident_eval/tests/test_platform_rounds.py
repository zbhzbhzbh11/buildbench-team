import copy
import hashlib
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval import platform_rounds as rounds
from tools.evident_eval.source import save, sha


class Rounds(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def test_missing_smoke_closes_paid_gate(self):
        with self.assertRaisesRegex(ValueError, 'smoke'):
            rounds.require_smoke({'package_sha256':'x'})

    def test_tariff_must_cover_full_episode_before_paid_start(self):
        import datetime
        now=datetime.datetime(2026,10,21,23,50,tzinfo=datetime.timezone.utc)
        with self.assertRaisesRegex(ValueError,'pricing_window'):
            rounds.require_price_window({},1200,now)
        with self.assertRaisesRegex(ValueError,'pricing_window_insufficient'):
            rounds.require_price_window({'pricing_valid_until_utc':'2026-10-22T00:00:00Z'},1200,now)
        rounds.require_price_window({'pricing_valid_until_utc':'2026-10-22T01:00:00Z'},1200,now)

    def test_optional_tariff_start_blocks_early_and_includes_start_boundary(self):
        import datetime
        start=datetime.datetime(2026,10,23,1,0,tzinfo=datetime.timezone.utc)
        config={'pricing_valid_from_utc':'2026-10-23T01:00:00Z',
                'pricing_valid_until_utc':'2026-10-23T02:00:00Z'}
        with self.assertRaisesRegex(ValueError,'not_started'):
            rounds.require_price_window(config,1200,start-datetime.timedelta(microseconds=1))
        rounds.require_price_window(config,1200,start)
        with self.assertRaises(ValueError):
            rounds.require_price_window({**config,'pricing_valid_from_utc':'2026-10-23T01:00:00'},1200,start)

    def test_smoke_requires_exact_zip_all_stages_and_original_evidence(self):
        package=self.root/'agent.zip';package.write_bytes(b'exact zip')
        evidence=self.root/'raw.json'; evidence.write_text('{"official":"fixture"}')
        receipt=self.root/'smoke.json'
        value={'submission_id':'submission-fixture','run_id':'hosted-fixture','source_url':
            'https://matrix.cstcloud.cn/build-bench/my-submissions.html',
            'zip_sha256':sha(package),'model_access':'passed','agent_execution':'passed',
            'independent_final_validation':'passed','status':'passed',
            'evidence':[{'path':str(evidence),'sha256':sha(evidence)}]}
        save(receipt,value)
        config={'agent_package':str(package),'package_sha256':sha(package),
            'hosted_smoke_receipt':str(receipt),'hosted_smoke_receipt_sha256':sha(receipt)}
        rounds.require_smoke(config)
        for field,bad in [('zip_sha256','old'),('model_access','queued'),('evidence',[])]:
            changed={**value,field:bad};save(receipt,changed)
            config['hosted_smoke_receipt_sha256']=sha(receipt)
            with self.subTest(field=field),self.assertRaises(ValueError):rounds.require_smoke(config)
        save(receipt,value);config['hosted_smoke_receipt_sha256']=sha(receipt)
        evidence.write_text('changed')
        with self.assertRaises(ValueError):rounds.require_smoke(config)

    def test_progress_only_on_actionable_source_failure(self):
        for status in ['queued','environment_error','timeout','delivery_failed','pending','success']:
            row={'round':1,'status':'delivered','validation':{'status':status,'actionable':False}}
            self.assertIsNone(rounds.next_round([row]))
        row={'round':1,'status':'delivered','validation':{'status':'build_failed','actionable':True}}
        self.assertEqual(rounds.next_round([row]),2)
        row['round']=3;self.assertIsNone(rounds.next_round([row]))

    def test_pass_quality_hold_and_duplicate_stop(self):
        self.assertEqual(rounds.next_round([]),1)
        for status in ['quality_pending','succeeded','duplicate','interrupted','delivery_failed']:
            self.assertIsNone(rounds.next_round([{'round':1,'status':status}]))

    def test_feedback_rejects_wrong_case_source_missing_log_and_environment(self):
        dsc=self.root/'candidate.dsc'; dsc.write_bytes(b'candidate')
        log=self.root/'build.log';log.write_bytes(b'new compile error')
        row={'case_id':'case-a','round':1,'delivery':{'dsc_sha256':sha(dsc)},'status':'delivered'}
        raw=self.root/'official.json';raw.write_bytes(b'raw terminal receipt')
        receipt={'case_id':'case-a','round':1,'task_id':'DV-fixture','source_url':
            'https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-fixture',
            'dsc_sha256':sha(dsc),'status':'build_failed','actionable':True,
            'log_path':str(log),'log_sha256':sha(log),'log_complete':True,'build_seconds':2,'queue_seconds':3,
            'evidence':[{'path':str(raw),'sha256':sha(raw)}]}
        rounds.validate_feedback(row,receipt)
        for key,bad in [('case_id','case-b'),('dsc_sha256','wrong'),('log_sha256','wrong'),
                        ('status','environment_error'),('task_id','other')]:
            with self.subTest(key=key),self.assertRaises(ValueError):
                rounds.validate_feedback(row,{**receipt,key:bad})

    def test_budget_upgrade_preserves_all_records_and_unknown_reservations(self):
        book=self.root/'ledger.json';records=[{'id':'old','status':'settled','cost_cny':62.9},
            {'id':'unknown','status':'unsettled','reservation_cny':36.2}]
        save(book,{'schema':'evident.budget.v1','limit_cny':100,'records':records})
        receipt=rounds.authorize_200(book,self.root/'upgrade.json')
        self.assertEqual(json.loads(book.read_text())['records'],records)
        self.assertEqual(json.loads(book.read_text())['limit_cny'],200)
        self.assertEqual(receipt['records_count'],2)
        self.assertEqual(rounds.authorize_200(book,self.root/'upgrade.json'),receipt)
        json_value=json.loads(book.read_text());json_value['records'][1]['reservation_cny']=0
        save(book,json_value)
        with self.assertRaises(ValueError):rounds.authorize_200(book,self.root/'upgrade.json')

    def test_immutable_receipt_cannot_be_overwritten(self):
        target=self.root/'receipt.json'; rounds.once(target,{'a':1})
        rounds.once(target,{'a':1})
        with self.assertRaises(ValueError):rounds.once(target,{'a':2})

    def test_completed_process_recovery_never_replays_model(self):
        ws=self.root/'workspace';(ws/'output').mkdir(parents=True)
        save(ws/'output/case-result.json',{'model_status':'completed'})
        save(ws/'agent-process-receipt.json',{'exit_code':0})
        cfg={'case_ids':['case-a'],'package_sha256':'fixture'}
        book={'cases':{'case-a':[{'round':1,'status':'running','workspace':str(ws)}]}}
        save(self.root/'rounds.json',book)
        def finalize(ws,row,rows):row['status']='delivery_failed'
        with patch.object(rounds,'frozen',return_value=(cfg,{'case-a':{}})), \
             patch.object(rounds,'require_smoke'),patch.object(rounds,'require_log_audit'),patch('tools.evident_eval.controlled_runtime.authorization'), \
             patch('tools.evident_eval.runner.snapshot'),patch.object(rounds,'report'), \
             patch.object(rounds,'finalize_row',side_effect=finalize), \
             patch('tools.evident_eval.controlled_runtime.run_episode') as model:
            result=rounds.run_batch(self.root,self.root,['case-a'],1)
            model.assert_not_called()
            self.assertEqual(result['cases']['case-a'][0]['status'],'delivery_failed')

    def test_partial_process_requires_audit_instead_of_model_replay(self):
        cfg={'case_ids':['case-a'],'package_sha256':'fixture'}
        save(self.root/'rounds.json',{'cases':{'case-a':[{'round':1,'status':'running','workspace':str(self.root/'partial')}]}})
        with patch.object(rounds,'frozen',return_value=(cfg,{'case-a':{}})), \
             patch.object(rounds,'require_smoke'),patch.object(rounds,'require_log_audit'),patch('tools.evident_eval.controlled_runtime.authorization'), \
             patch('tools.evident_eval.runner.snapshot'), \
             patch('tools.evident_eval.controlled_runtime.run_episode') as model:
            with self.assertRaisesRegex(ValueError,'requires_audit'):
                rounds.run_batch(self.root,self.root,['case-a'],1)
            model.assert_not_called()

    def test_upload_intent_reuse_does_not_build_new_bundle(self):
        cfg={'case_ids':['case-a'],'package_sha256':'fixture'}
        save(self.root/'rounds.json',{'cases':{'case-a':[{'case_id':'case-a','round':1,'status':'delivered',
            'delivery':{'dsc_sha256':'fixture'}}]}})
        archive=self.root/'bundle.zip';archive.write_bytes(b'fixed bytes')
        intent={'path':str(archive),'sha256':sha(archive),'case_ids':['case-a'],
            'upload_id':'round-1-0123456789abcdef','dsc_sha256':{'case-a':'fixture'}}
        save(self.root/'round-1-0123456789abcdef-upload-intent.json',intent)
        with patch.object(rounds,'frozen',return_value=(cfg,{'case-a':{}})),patch.object(rounds,'make_bundle') as create:
            self.assertEqual(rounds.bundle(self.root,1),intent)
            self.assertEqual(rounds.bundle(self.root,1),intent)
            create.assert_not_called()

    @unittest.skipUnless(__import__('sys').platform=='linux','requires Debian source tools')
    def test_round_two_uses_delivered_tree_fresh_log_history_and_original_quality(self):
        import shutil, subprocess
        from tools.evident_eval.source import export_worktree
        from tools.evident_eval.quality import review_candidate
        ws=self.root/'first';repo=ws/'work/repo';(repo/'debian/source').mkdir(parents=True)
        (ws/'input/source').mkdir(parents=True);(ws/'output').mkdir()
        (repo/'debian/control').write_text('Source: toy\nSection: devel\nPriority: optional\nMaintainer: Test <test@example.com>\nStandards-Version: 4.5.0\n\nPackage: toy\nArchitecture: any\nDescription: toy\n toy\n')
        (repo/'debian/changelog').write_text('toy (1.0-1) unstable; urgency=medium\n\n  * Test.\n\n -- Test <test@example.com>  Wed, 14 Oct 2026 00:00:00 +0000\n')
        (repo/'debian/rules').write_text('#!/usr/bin/make -f\n%:\n\tdh $@\n')
        (repo/'debian/rules').chmod(0o755)
        (repo/'debian/source/format').write_text('3.0 (quilt)\n')
        orig=self.root/'toy-1.0';orig.mkdir();(orig/'hello').write_text('original\n')
        shutil.copyfile(orig/'hello',repo/'hello')
        subprocess.run(['tar','czf',str(ws/'input/source/toy_1.0.orig.tar.gz'),'-C',str(self.root),'toy-1.0'],check=True)
        shutil.copytree(repo,ws/'original-source'); original_hash=rounds.digest(rounds.inventory(repo))
        (repo/'hello').write_text('first candidate\n')
        (repo/'debian/rules').write_text('#!/usr/bin/make -f\n%:\n\tdh $@\noverride_dh_auto_test:\n\ttrue\n')
        case={'case_id':'case-a','package':{'name':'toy','version':'1.0-1'}}
        save(ws/'input/case.json',case)
        delivery=export_worktree(ws,ws/'output/agent-delivery')
        delivery['roundtrip_inventory_sha256']=rounds.digest(rounds.inventory(ws/'output/agent-delivery/roundtrip'))
        save(ws/'output/trajectory.json',[{'tool':'modify_file_tool','observed':'first round edit'}])
        log=self.root/'new.log';log.write_bytes(b'new error bound to first candidate\n')
        raw=self.root/'raw.json';raw.write_text('official fixture')
        feedback={'case_id':'case-a','round':1,'task_id':'DV-fixture','source_url':
            'https://matrix.cstcloud.cn/build-bench/development-validation-run.html?run=DV-fixture',
            'dsc_sha256':delivery['dsc_sha256'],'status':'build_failed','actionable':True,
            'log_path':str(log),'log_sha256':sha(log),'log_complete':True,'evidence':[{'path':str(raw),'sha256':sha(raw)}]}
        row={'case_id':'case-a','round':1,'workspace':str(ws),'status':'delivered','delivery':delivery,
            'validation':feedback,'original_hash':original_hash,'quality':review_candidate(ws/'original-source',repo)}
        second=self.root/'second'
        external=rounds.prepare_round(None,case,second,ws,[row])
        self.assertEqual((second/'work/repo/hello').read_text(),'first candidate\n')
        self.assertEqual((second/'original-source/hello').read_text(),'original\n')
        self.assertEqual((second/'input/initial-build.log').read_bytes(),log.read_bytes())
        self.assertEqual(external['original_hash'],original_hash)
        self.assertEqual(external['round_start_hash'],delivery['roundtrip_inventory_sha256'])
        self.assertEqual(external['history'][0]['trajectory'][0]['observed'],'first round edit')
        self.assertEqual(external['history'][0]['quality']['status'],'rejected')
        # Existing quilt patches are already applied; a second source export also works.
        (second/'work/repo/hello').write_text('second candidate\n')
        second_export=export_worktree(second,second/'output/agent-delivery')
        self.assertEqual(second_export['status'],'verified')
        self.assertEqual((second/'output/agent-delivery/roundtrip/hello').read_text(),'second candidate\n')

    def test_actionable_timeout_progresses_but_unknown_timeout_pauses(self):
        row={'round':1,'status':'delivered','validation':{'status':'timeout','actionable':True}}
        self.assertEqual(rounds.next_round([row]),2)
        row['validation']['actionable']=False
        self.assertIsNone(rounds.next_round([row]))

    def test_case_can_repair_while_other_case_is_still_queued(self):
        cfg={'case_ids':['case-a','case-b'],'package_sha256':'fixture','source_archive':'unused'}
        save(self.root/'rounds.json',{'cases':{
            'case-a':[{'round':1,'workspace':'previous','status':'delivered',
                'validation':{'status':'build_failed','actionable':True}}],
            'case-b':[{'round':1,'status':'delivered','validation':{'status':'queued'}}]}})
        with patch.object(rounds,'frozen',return_value=(cfg,{'case-a':{},'case-b':{}})), \
             patch.object(rounds,'require_smoke'),patch.object(rounds,'require_log_audit'),patch('tools.evident_eval.controlled_runtime.authorization'), \
             patch('tools.evident_eval.runner.snapshot'),patch.object(rounds,'report'), \
             patch.object(rounds,'prepare_round',return_value={'original_hash':'original','round_start_hash':'prior'}), \
             patch.object(rounds,'finalize_row',side_effect=lambda ws,row,rows:row.update(status='delivered')), \
             patch('tools.evident_eval.controlled_runtime.run_episode') as model:
            result=rounds.run_batch(self.root,self.root,cfg['case_ids'],2)
            self.assertEqual(model.call_count,1)
            self.assertEqual(len(result['cases']['case-a']),2)
            self.assertEqual(len(result['cases']['case-b']),1)
