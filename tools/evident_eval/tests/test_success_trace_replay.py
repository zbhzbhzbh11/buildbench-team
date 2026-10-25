"""Offline trace compatibility checks, never evidence of fresh repair ability.

Only synthetic source/answers live in Git. Local regression scripts may import
these helpers to replay explicitly supplied, archived responses. The historical
build result is accepted only for its exact candidate; no compiler is run.
"""
import copy
import hashlib
import importlib
import importlib.util
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch


REPO = pathlib.Path(__file__).resolve().parents[3]


class ReplayMismatch(BaseException):
    """Do not let the Agent convert a replay assertion into a model retry."""


def json_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def load_agent(root, name):
    """Import an independent source snapshot without contaminating ``src``."""
    path = pathlib.Path(root)/'src/__init__.py'
    spec = importlib.util.spec_from_file_location(name, path, submodule_search_locations=[str(path.parent)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return {part: importlib.import_module(name+'.'+part)
            for part in ('controller', 'case_adapter', 'file_tools', 'provider')}


def normalize_request(payload, path_aliases=None):
    """Normalize only enumerated filesystem path values in evidence JSON.

    Source content, tool arguments, hashes, line numbers, errors, call IDs,
    tool schemas and ordering remain exact. This deliberately does not replace
    substrings globally or discard timing fields. JSON encoded evidence is
    decoded only at the known request-message envelope locations.
    """
    aliases = path_aliases or {}
    def evidence(value):
        if isinstance(value, list):
            return [evidence(item) for item in value]
        if isinstance(value, dict):
            return {key: aliases.get(item, item) if key in ('path', 'log_path') and isinstance(item, str)
                    else evidence(item) for key, item in value.items()}
        return value
    payload = copy.deepcopy(payload)
    for item in payload.get('input', []):
        key = 'output' if item.get('type') == 'function_call_output' else (
            'content' if item.get('role') == 'user' else None)
        if key is None or not isinstance(item.get(key), str):
            continue
        try:
            encoded = json.loads(item[key])
        except (ValueError, TypeError):
            continue
        item[key] = json.dumps(evidence(encoded), sort_keys=True, ensure_ascii=False)
    return payload


class ArchivedTransport:
    """One-for-one request matching and byte-preserving archived responses."""
    def __init__(self, pairs, path_aliases=None):
        self.pairs = copy.deepcopy(pairs)
        self.path_aliases = path_aliases or {}
        self.comparisons = []

    def __call__(self, raw):
        index = len(self.comparisons)
        if index >= len(self.pairs):
            raise ReplayMismatch('unexpected_extra_request')
        actual = json.loads(raw)
        expected = self.pairs[index]['request']
        actual_normalized = normalize_request(actual, self.path_aliases)
        expected_normalized = normalize_request(expected, self.path_aliases)
        equal = actual_normalized == expected_normalized
        self.comparisons.append({'round': index+1, 'equal': equal,
            'actual_sha256': json_hash(actual_normalized),
            'expected_sha256': json_hash(expected_normalized),
            'raw_actual_sha256': hashlib.sha256(raw).hexdigest(),
            'response_sha256': json_hash(self.pairs[index]['response'])})
        if not equal:
            raise ReplayMismatch('request_mismatch_at_round_'+str(index+1))
        return copy.deepcopy(self.pairs[index]['response'])

    def assert_consumed(self):
        if len(self.comparisons) != len(self.pairs) or not all(row['equal'] for row in self.comparisons):
            raise ReplayMismatch('archive_not_consumed_exactly')


class ArchivedFeedback:
    """Historical feedback only, never a new successful package build."""
    def __init__(self, rows):
        self.rows = copy.deepcopy(rows)
        self.comparisons = []

    def __call__(self, candidate):
        index = len(self.comparisons)
        if index >= len(self.rows):
            raise ReplayMismatch('unexpected_build_feedback_request')
        archived = self.rows[index]
        equal = archived.get('candidate_hash') == candidate
        self.comparisons.append({'candidate_hash': candidate,
            'archived_candidate_hash': archived.get('candidate_hash'), 'equal': equal,
            'kind': 'archived_feedback_replay', 'new_build_executed': False})
        if not equal:
            raise ReplayMismatch('candidate_does_not_match_archived_feedback')
        return copy.deepcopy(archived)

    def assert_consumed(self):
        if len(self.comparisons) != len(self.rows) or not all(row['equal'] for row in self.comparisons):
            raise ReplayMismatch('feedback_not_consumed_exactly')


class SyntheticLedger:
    """Provider protocol bookkeeping with zero real spend or credentials."""
    def __init__(self):
        self.count = 0

    def reserve(self, amount, stage):
        self.count += 1
        return 'offline-'+str(self.count)

    def settle(self, *args):
        pass


def instrument_dispatch(client, expected):
    original = client.dispatch
    comparisons = []
    def dispatch(name, raw):
        index = len(comparisons)
        if index >= len(expected):
            raise ReplayMismatch('unexpected_extra_tool')
        archived = expected[index]
        actual = original(name, raw)
        equal = name == archived['tool'] and actual == archived['result']
        comparisons.append({'index': index+1, 'tool': name, 'call_id': archived['call_id'],
            'arguments_sha256': hashlib.sha256(raw.encode()).hexdigest(), 'equal': equal,
            'actual_sha256': json_hash(actual), 'expected_sha256': json_hash(archived['result'])})
        if not equal:
            raise ReplayMismatch('tool_result_mismatch_at_'+str(index+1))
        return actual
    client.dispatch = dispatch
    return comparisons


class SuccessTraceReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent = load_agent(REPO/'agents/evident-buildbench', '_synthetic_success_trace_agent')

    def test_request_normalization_preserves_source_arguments_and_timing(self):
        payload = {'input': [
            {'role': 'user', 'content': json.dumps({'evidence': {'path': '/old/log', 'elapsed_seconds': 2}})},
            {'type': 'function_call', 'arguments': json.dumps({'file_path': '/old/log', 'new_content': '/old/log'})}]}
        normalized = normalize_request(payload, {'/old/log': '<log>'})
        self.assertEqual(json.loads(normalized['input'][0]['content']),
                         {'evidence': {'path': '<log>', 'elapsed_seconds': 2}})
        self.assertEqual(normalized['input'][1], payload['input'][1])

    def test_changed_request_is_rejected_before_response(self):
        expected = {'input': [{'type': 'function_call_output', 'output': '{"sha256":"original"}'}]}
        transport = ArchivedTransport([{'request': expected, 'response': {'output': []}}])
        altered = copy.deepcopy(expected)
        altered['input'][0]['output'] = '{"sha256":"changed"}'
        with self.assertRaises(ReplayMismatch):
            transport(json.dumps(altered).encode())
        self.assertFalse(transport.comparisons[0]['equal'])

    def test_feedback_rejects_stale_candidate_and_extra_builds(self):
        backend = ArchivedFeedback([{'candidate_hash': 'expected', 'status': 'success', 'artifacts': ['synthetic']}])
        with self.assertRaises(ReplayMismatch):
            backend('changed')
        backend = ArchivedFeedback([{'candidate_hash': 'expected', 'status': 'success', 'artifacts': ['synthetic']}])
        self.assertEqual(backend('expected')['status'], 'success')
        with self.assertRaises(ReplayMismatch):
            backend('expected')

    def test_leftover_responses_are_rejected(self):
        transport = ArchivedTransport([{'request': {}, 'response': {}}])
        with self.assertRaises(ReplayMismatch):
            transport.assert_consumed()

    def test_real_controller_replays_guarded_utf8_edit_on_independent_original_tree(self):
        controller = self.agent['controller']
        files = self.agent['file_tools']
        Provider = self.agent['provider'].Provider
        Context = self.agent['case_adapter'].CaseContext
        old = '/* synthetic original */\nint value = 1;\n'
        new = '/* synthetic 修复 */\nint value = 2;\n'
        before = hashlib.sha256(old.encode()).hexdigest()
        after = hashlib.sha256(new.encode()).hexdigest()
        def response(index, name, args):
            return {'status': 'completed', 'output': [{'type': 'function_call', 'call_id': 'synthetic-'+str(index),
                'name': name, 'arguments': json.dumps(args, ensure_ascii=False)}]}
        responses = [response(1, 'get_file_content_tool', {'file_path': 'probe.c'}),
            response(2, 'modify_file_tool', {'file_path': 'probe.c', 'expected_hash': before, 'new_content': new}),
            response(3, 'check_build_result', {})]
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            def context(name):
                ws = root/name
                for child in ('input', 'work/repo', 'output'):
                    (ws/child).mkdir(parents=True)
                (ws/'input/case.json').write_text(json.dumps({'case_id': 'synthetic-trace',
                    'platform': {'source_arch': 'amd64', 'target_arch': 'riscv64'}}), encoding='utf-8')
                (ws/'input/initial-build.log').write_bytes(b'error: synthetic fixture\n')
                (ws/'work/repo/probe.c').write_bytes(old.encode())
                return Context.load(ws, 'development')
            first = context('record')
            candidate_inventory = files.inventory(first.repo)
            candidate_inventory['probe.c']['sha256'] = after
            candidate = hashlib.sha256(json.dumps(candidate_inventory, sort_keys=True).encode()).hexdigest()
            feedback = {'candidate_hash': candidate, 'status': 'success', 'artifacts': ['synthetic-only'],
                        'validator': 'archived_synthetic_feedback'}
            pairs = []
            def record(raw):
                item = {'request': json.loads(raw), 'response': responses[len(pairs)]}
                pairs.append(copy.deepcopy(item))
                return copy.deepcopy(item['response'])
            with patch('urllib.request.urlopen', side_effect=AssertionError('network_forbidden')):
                provider = Provider('offline-placeholder', SyntheticLedger(), first.output/'wire', transport=record, retries=0)
                original = controller.AutoRepairClient(first, provider, feedback_backend=ArchivedFeedback([feedback]))
                recorded = original.run()
                second = context('replay')
                aliases = {str(first.log): '<initial-log>', str(second.log): '<initial-log>'}
                transport = ArchivedTransport(pairs, aliases)
                backend = ArchivedFeedback([feedback])
                provider = Provider('offline-placeholder', SyntheticLedger(), second.output/'wire', transport=transport, retries=0)
                client = controller.AutoRepairClient(second, provider, feedback_backend=backend)
                expected = [row for row in original.events if 'tool' in row]
                comparisons = instrument_dispatch(client, expected)
                actual = client.run()
                transport.assert_consumed()
                backend.assert_consumed()
            self.assertEqual(actual['candidate_hash'], recorded['candidate_hash'])
            self.assertEqual(actual['changed_paths'], ['probe.c'])
            self.assertEqual(files.inventory(first.repo), files.inventory(second.repo))
            self.assertEqual((second.repo/'probe.c').read_bytes(), new.encode())
            self.assertEqual(client.events, original.events)
            self.assertTrue(all(row['equal'] for row in comparisons))
            self.assertEqual(comparisons[1]['tool'], 'modify_file_tool')
            self.assertFalse(backend.comparisons[0]['new_build_executed'])

    def test_stale_expected_hash_cannot_edit_source(self):
        with tempfile.TemporaryDirectory() as directory:
            p = pathlib.Path(directory)/'probe.c'
            p.write_bytes(b'synthetic original\n')
            files = self.agent['file_tools'].Files(directory)
            with self.assertRaisesRegex(ValueError, 'stale_hash'):
                files.replace('probe.c', 'synthetic changed\n', '0'*64)
            self.assertEqual(p.read_bytes(), b'synthetic original\n')


if __name__ == '__main__':
    unittest.main()
