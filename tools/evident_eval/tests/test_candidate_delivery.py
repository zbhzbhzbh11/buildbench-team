"""No network: exercise the Linux child and independent acceptance boundaries."""
import hashlib
import json
import pathlib
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from tools.evident_eval.tests import test_controlled_runtime as fixtures

REPO = fixtures.REPO
FACTORIES = 'tools.evident_eval.tests.test_candidate_delivery:'


def provider(key, ledger, trace, config, workspace):
    from src.provider import Provider
    count = 0
    def transport(raw):
        nonlocal count
        count += 1
        json.loads(raw)  # Exercise the actual Provider serialization boundary.
        (workspace/'request-count').write_text(str(count))
        if count == 1 and config.get('no_edit'):
            name, args = 'finish', {'summary': 'no candidate found'}
        elif count == 1:
            name, args = 'modify_file_tool', {
                'file_path': 'probe', 'new_content': 'after\n',
                'expected_hash': hashlib.sha256(b'before\n').hexdigest()}
        else:
            name = config.get('end_tool', 'finish')
            args = {'summary': 'candidate ready for validation'} if name == 'finish' else {}
        return {'status': 'completed', 'output': [{'type': 'function_call',
            'call_id': 'saved-'+str(count), 'name': name, 'arguments': json.dumps(args)}],
            'usage': {'input_tokens': 10, 'output_tokens': 5}}
    return Provider(key, ledger, trace, transport=transport, retries=2,
        max_output=16000, timeout=.15, endpoint=config['provider']['endpoint'],
        model=config['provider']['model'])


def feedback(workspace, case, run, config):
    def build(candidate):
        after_exit = (workspace.parent/'agent-process-receipt.json').is_file()
        event = {'candidate_hash': candidate, 'after_agent_exit': after_exit,
                 'started_monotonic': time.monotonic()}
        with (run/'build-observations.jsonl').open('a') as stream:
            stream.write(json.dumps(event)+'\n')
        if not after_exit and config.get('slow_sync_build', True):
            process = subprocess.Popen(['sleep', '20'], start_new_session=True)
            (workspace/'build-descendant.pid').write_text(str(process.pid))
            time.sleep(10)
        if after_exit:
            time.sleep(config.get('final_delay_seconds', 0))
        return {'candidate_hash': candidate, 'status': config.get('final_status', 'success'),
                'validator': 'offline-controlled-test', 'artifacts': [{'name': 'synthetic'}],
                'after_agent_exit': after_exit, 'source_text': (workspace/'work/repo/probe').read_text()}
    return build


def slow_export(workspace, destination):
    time.sleep(10)
    return fixtures.fixture_export(workspace, destination)


def failed_export(workspace, destination):
    raise ValueError('synthetic_export_failure')


class CandidateDelivery(unittest.TestCase):
    def make(self, directory, **options):
        ws, run, case, cfg = fixtures.ControlledRuntime().make(directory, total=1.2)
        cfg.update(options)
        cfg['controlled_runtime'].update(delivery_policy='candidate_first',
            provider_factory=FACTORIES+'provider', feedback_factory=FACTORIES+'feedback')
        return ws, run, case, cfg

    def episode(self, ws, run, case, cfg):
        from tools.evident_eval import controlled_runtime as runtime
        return runtime.run_episode(ws, REPO/'agents/evident-buildbench', case, run, cfg,
                                   secret='offline-placeholder', cleanup=lambda: [])

    def freeze(self, run, case, cfg):
        archive = run/'source.zip'; archive.write_bytes(b'fixture inputs')
        package = run/'agent.zip'; package.write_bytes(b'fixture agent')
        manifest = run/'cases.json'; manifest.write_text(json.dumps({'cases': [case]}))
        commit = subprocess.check_output(['git', '-C', str(REPO), 'rev-parse', 'HEAD'], text=True).strip()
        cfg.update(frozen=True, code_commit=commit,
            package_sha256=hashlib.sha256(package.read_bytes()).hexdigest(), agent_package=package.name,
            case_ids=[case['case_id']], case_manifest=str(manifest),
            case_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
            result_scope='offline-candidate-first', source_archive=str(archive),
            source_archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
            build_profiles={}, build_profiles_sha256=hashlib.sha256(b'{}').hexdigest())
        for name in ('freeze.json', 'run-config.json'):
            (run/name).write_text(json.dumps(cfg))

    def test_finish_saves_candidate_and_exits_without_entering_slow_build(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            result = self.episode(ws, run, case, cfg)
            self.assertEqual(result['model_status'], 'completed', result)
            self.assertEqual(result['agent_delivery']['status'], 'verified')
            self.assertEqual(result['build_status'], 'unverified')
            self.assertEqual(result['build_attempts'], 0)
            self.assertFalse((run/'build-observations.jsonl').exists())
            self.assertFalse((ws/'build-descendant.pid').exists())
            self.assertLess(result['agent_wall_seconds'], 1.2)
            self.assertEqual(result['synchronous_build_feedback_seconds'], 0)
            self.assertEqual(result['independent_acceptance_status'], 'pending')
            self.assertEqual((ws/'output/agent-delivery/delivered-probe').read_bytes(), b'after\n')
            self.assertEqual(result['model_rounds'], 2)

    def test_explicit_build_request_also_delivers_without_an_extra_model_call(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory, end_tool='check_build_result')
            result = self.episode(ws, run, case, cfg)
            self.assertEqual(result['agent_delivery']['status'], 'verified', result)
            self.assertEqual(result['model_status'], 'completed')
            self.assertEqual(result['model_rounds'], 2)
            self.assertFalse((run/'build-observations.jsonl').exists())

    def test_failed_or_timed_out_final_acceptance_does_not_invent_success(self):
        from tools.evident_eval import controlled_runtime as runtime, runner
        for final_status in ('success', 'build_failed', 'timeout'):
            with self.subTest(final_status=final_status), tempfile.TemporaryDirectory() as directory:
                root = pathlib.Path(directory)
                ws, run, case, cfg = self.make(directory, final_status=final_status, final_delay_seconds=1.4)
                self.freeze(run, case, cfg)
                def prepare(archive, case, destination): shutil.copytree(ws, destination)
                with patch.object(runner, 'snapshot', return_value=REPO/'agents/evident-buildbench'), \
                     patch.object(runner, 'credentials', return_value='offline-placeholder'), \
                     patch('tools.evident_eval.source.prepare_case', side_effect=prepare), \
                     patch.object(runner, 'record_source_export', side_effect=AssertionError('no repackaging')):
                    row = runtime.run_cases(run, root/'native', [case['case_id']])[0]
                self.assertEqual(row['model_status'], 'completed', row)
                self.assertEqual(row['episode_build_status'], 'unverified')
                self.assertEqual(row['build_status'], final_status)
                self.assertEqual(row['final_acceptance']['source_text'], 'after\n')
                self.assertTrue(row['final_acceptance']['after_agent_exit'])
                self.assertTrue(row['independent_acceptance_after_agent_exit'])
                self.assertGreaterEqual(row['independent_final_acceptance_seconds'], 1.4)
                self.assertLess(row['agent_wall_seconds'], 1.2)
                self.assertEqual(row['timed_repair_success'], final_status == 'success')
                receipt = json.loads((pathlib.Path(row['workspace'])/'output/independent-acceptance-result.json').read_text())
                self.assertEqual(receipt['status'], final_status)
                self.assertTrue(receipt['after_agent_exit'])
                observations = [json.loads(x) for x in (run/'build-observations.jsonl').read_text().splitlines()]
                self.assertEqual(len(observations), 1)
                self.assertTrue(observations[0]['after_agent_exit'])
                self.assertEqual(row['agent_delivery']['dsc_sha256'], row['source_export']['dsc_sha256'])
                self.assertEqual(row['build_attempts'], 0)

    def test_export_failure_is_delivery_error_not_completed_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory, slow_sync_build=False)
            cfg['controlled_runtime']['exporter'] = FACTORIES+'failed_export'
            result = self.episode(ws, run, case, cfg)
            self.assertEqual(result['model_status'], 'delivery_error', result)
            self.assertEqual(result['agent_delivery']['status'], 'failed')
            self.assertFalse((run/'build-observations.jsonl').exists())

    def test_export_cannot_escape_agent_deadline_or_claim_verified_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory, slow_sync_build=False)
            cfg['controlled_runtime']['exporter'] = FACTORIES+'slow_export'
            result = self.episode(ws, run, case, cfg)
            self.assertEqual(result['model_status'], 'timed_out', result)
            self.assertNotEqual(result['agent_delivery']['status'], 'verified')
            self.assertLess(result['agent_wall_seconds'], 1.6)
            self.assertEqual((ws/'work/repo/probe').read_text(), 'after\n')

    def test_no_edit_does_not_become_a_successful_agent_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory, no_edit=True)
            result = self.episode(ws, run, case, cfg)
            self.assertEqual(result['candidate_status'], 'unchanged')
            self.assertFalse((run/'build-observations.jsonl').exists())

    def test_unknown_delivery_policy_is_rejected_before_model_process(self):
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            cfg['controlled_runtime']['delivery_policy'] = 'typo'
            with self.assertRaisesRegex(ValueError, 'invalid_delivery_policy'):
                self.episode(ws, run, case, cfg)
            self.assertFalse((ws/'agent-process-start.json').exists())

    @unittest.skipUnless(shutil.which('dpkg-source'), 'Linux dpkg-source required')
    def test_real_dsc_attachments_and_clean_unpack_are_saved_before_build(self):
        from tools.evident_eval import controlled_runtime as runtime
        with tempfile.TemporaryDirectory() as directory:
            ws, run, case, cfg = self.make(directory)
            cfg['controlled_runtime']['agent_total_seconds'] = 4
            cfg['controlled_runtime'].pop('exporter')
            case['package'] = {'name': 'delivery-probe', 'version': '1.0'}
            (ws/'input/case.json').write_text(json.dumps(case))
            source = ws/'work/repo'
            (source/'debian/source').mkdir(parents=True)
            (source/'debian/source/format').write_text('3.0 (native)\n')
            (source/'debian/changelog').write_text('delivery-probe (1.0) unstable; urgency=medium\n\n  * Probe.\n\n -- Test <test@example.invalid>  Tue, 20 Oct 2026 00:00:00 +0000\n')
            (source/'debian/control').write_text('Source: delivery-probe\nSection: misc\nPriority: optional\nMaintainer: Test <test@example.invalid>\nStandards-Version: 4.6.2\n\nPackage: delivery-probe\nArchitecture: any\nDescription: offline delivery probe\n')
            (source/'debian/rules').write_text('#!/usr/bin/make -f\n'); (source/'debian/rules').chmod(0o755)
            (source/'probe-link').symlink_to('probe')
            result = self.episode(ws, run, case, cfg)
            self.assertEqual(result['agent_delivery']['status'], 'verified', result)
            checked = runtime.verified_delivery(ws, result['agent_delivery'])
            self.assertEqual(checked['identity'], {'Source': 'delivery-probe', 'Version': '1.0'})
            self.assertEqual((ws/'output/agent-delivery/roundtrip/probe').read_bytes(), b'after\n')
            self.assertTrue((ws/'output/agent-delivery/roundtrip/probe-link').is_symlink())
            self.assertTrue((ws/'output/agent-delivery/roundtrip/debian/rules').stat().st_mode & 0o111)
            self.assertFalse((run/'build-observations.jsonl').exists())


if __name__ == '__main__': unittest.main()
