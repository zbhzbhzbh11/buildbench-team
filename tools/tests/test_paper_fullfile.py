import json
import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'baselines/paper-fullfile'))
from src.core import Files, run, prompt_for


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ('input', 'work/repo/debian', 'output'):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        (self.root / 'input/initial-build.log').write_text('compiler failed\n')
        (self.root / 'input/case.json').write_text(json.dumps({'case_id': 'fixed-case', 'platform': {'source_arch': 'aarch64', 'target_arch': 'x86_64'}}))
        (self.root / 'work/repo/debian/rules').write_text('old\n')

    def test_dynamic_prompt(self):
        p = prompt_for({'platform': {'source_arch': 'aarch64', 'target_arch': 'x86_64'}}, 'template {source_arch} to {target_arch}')
        self.assertIn('aarch64 to x86_64', p)

    def test_protocol_task_fallback(self):
        (self.root / 'input/case.json').unlink()
        (self.root / 'input/task.json').write_text(json.dumps({'case_id': 'launchpad-focal-arm64-amd64-example-123'}))
        replies = iter([{'action': 'finish', 'message': 'no repair'}])
        provider = Mock()
        provider.complete.side_effect = lambda *_: (next(replies), {'prompt_tokens': 10, 'completion_tokens': 5})
        result = run(self.root, provider, 'model', 'template {source_arch} to {target_arch}')
        self.assertEqual(result['baseline_status'], 'no_repair')
        self.assertIn('aarch64 to x86_64', provider.complete.call_args.args[0])

    def test_paths_and_full_write(self):
        fs = Files(self.root / 'work/repo')
        self.assertEqual(fs.read('debian/rules')['content'], 'old\n')
        for bad in ('../input/case.json', '/etc/passwd', 'debian/../rules', '.env'):
            with self.assertRaises(ValueError):
                fs.read(bad)
        (self.root / 'work/repo/secret.pem').write_text('fake key')
        with self.assertRaises(ValueError):
            fs.read('secret.pem')
        fs.write('debian/rules', 'new\n')
        self.assertEqual((self.root / 'work/repo/debian/rules').read_text(), 'new\n')
        self.assertEqual((self.root / 'input/case.json').read_text()[:1], '{')

    def test_loop_records_evidence_and_result(self):
        replies = iter([
            {'action': 'read_file', 'path': 'debian/rules'},
            {'action': 'write_file', 'path': 'debian/rules', 'content': 'fixed\n'},
            {'action': 'finish', 'message': 'done'},
        ])
        provider = Mock()
        provider.complete.side_effect = lambda *_: (next(replies), {'prompt_tokens': 10, 'completion_tokens': 5})
        result = run(self.root, provider, 'model', 'template {source_arch} to {target_arch}', max_rounds=4)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['changed_paths'], ['debian/rules'])
        self.assertEqual(result['usage']['total_tokens'], 45)
        self.assertTrue((self.root / 'output/events.jsonl').is_file())
        self.assertEqual(json.loads((self.root / 'output/agent-result.json').read_text())['status'], 'completed')

    def test_symlink_escape_rejected(self):
        (self.root / 'work/repo/out').symlink_to(self.root / 'input', target_is_directory=True)
        with self.assertRaises(ValueError):
            Files(self.root / 'work/repo').write('out/case.json', 'x')

    def test_write_requires_prior_read_and_rejects_test_bypass(self):
        replies = iter([{'action': 'write_file', 'path': 'debian/rules', 'content': 'exit 0\n'},
                        {'action': 'finish', 'message': 'done'}])
        provider = Mock()
        provider.complete.side_effect = lambda *_: (next(replies), {'prompt_tokens': 10, 'completion_tokens': 5})
        run(self.root, provider, 'model', 'template {source_arch} to {target_arch}')
        self.assertEqual((self.root / 'work/repo/debian/rules').read_text(), 'old\n')
        with self.assertRaises(ValueError):
            Files(self.root / 'work/repo').write('debian/rules', 'exit 0\n')

    def test_failed_provider_call_consumes_call_and_cost_reservation(self):
        provider = Mock()
        provider.complete.side_effect = RuntimeError('model_connection_error')
        result = run(self.root, provider, 'model', 'template {source_arch} to {target_arch}',
                     max_usd=1.0, input_usd_per_m=1.0, output_usd_per_m=1.0)
        self.assertEqual(result['usage']['model_calls'], 1)
        self.assertGreater(result['usage']['unmetered_reserved_usd'], 0)


if __name__ == '__main__':
    unittest.main()
