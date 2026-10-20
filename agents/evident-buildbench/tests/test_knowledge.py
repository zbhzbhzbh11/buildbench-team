"""Exercise real CSV retrieval through the production repair loop."""
import hashlib
import csv
import io
import itertools
import json
from pathlib import Path
import tempfile
import unittest

from src.case_adapter import CaseContext
from src.controller import AutoRepairClient
from src.knowledge import ArchitectureKnowledge
from test_controller import Sequence, call, response


QUERIES = {
    'riscv64': '__riscv_xlen RISC-V ABI -march -mabi',
    'aarch64': 'vaddq_s32 arm_neon.h Neon AArch64',
    'x86_64': '__m256 _mm256 AVX -mavx2 immintrin.h',
}
HASHES = {
    'riscv64': '2ace04ba46930f76f911812d06bbc95fa1ca32d20b07dc9627ccc78228ff5c6b',
    'aarch64': 'ec77bbfd144a3752b8fad470c324490d8d078acc5eaa846893aa923e13ca2ce5',
    'x86_64': '562d719be2671980de83960b7556d8aaf8d4ffe01ec169690800b3589e2a5183',
}


def workspace(root, source='x86_64', target='riscv64'):
    for name in ('input', 'work/repo', 'output'):
        (root / name).mkdir(parents=True)
    (root / 'input/case.json').write_text(json.dumps({
        'case_id': 'knowledge-flow', 'platform': {'source_arch': source, 'target_arch': target}}))
    (root / 'input/initial-build.log').write_text('error: incompatible target instruction\n')
    (root / 'work/repo/main.c').write_text('int main(void) { return 0; }\n')
    return CaseContext.load(root)


class RepairKnowledgeFlow(unittest.TestCase):
    def test_all_six_directions_retrieve_real_target_csv_and_deliver_to_model(self):
        for source, target in itertools.permutations(QUERIES, 2):
            with self.subTest(source=source, target=target), tempfile.TemporaryDirectory() as tmp:
                context = workspace(Path(tmp), source, target)
                provider = Sequence([
                    response(call('arch_knowledge_search_tool', {'query': QUERIES[target]}, 'lookup')),
                    response(call('finish', {'summary': 'architecture references read'}, 'done'))])
                result = AutoRepairClient(context, provider).run()
                trajectory = json.loads((context.output / 'trajectory.json').read_text(encoding='utf-8'))
                tool_result = next(e['result'] for e in trajectory if e.get('tool') == 'arch_knowledge_search_tool' and not e.get('origin'))
                self.assertEqual(tool_result.get('status'), 'matched')
                hits = [h for h in tool_result['matches'] if h['architecture'] == target]
                self.assertTrue(hits, f'no real {target} reference returned')
                self.assertEqual(hits[0]['library_sha256'], HASHES[target])
                self.assertTrue(hits[0]['content'].strip())
                self.assertTrue(hits[0]['sources'])
                wire_result = next(i for i in provider.requests[1] if i.get('type') == 'function_call_output')
                self.assertEqual(json.loads(wire_result['output'])['matches'], tool_result['matches'])
                state = json.loads((context.output / 'evidence-state.json').read_text(encoding='utf-8'))
                self.assertEqual(state['knowledge'], tool_result['matches'])
                self.assertEqual(result['build_status'], 'unverified')

    def test_new_build_feedback_clears_previous_failure_references(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = workspace(Path(tmp))
            context.mode = 'development'
            client = AutoRepairClient(context, Sequence([]), feedback_backend=lambda h: {
                'candidate_hash': h, 'status': 'build_failed', 'log_path': str(context.log)})
            self.assertTrue(client.dispatch('arch_knowledge_search_tool', json.dumps({'query': QUERIES['riscv64']}))['matches'])
            client.verify()
            self.assertEqual(client.state.knowledge, [])

    def test_new_feedback_preserves_the_previous_retrieval_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = workspace(Path(tmp))
            context.mode = 'development'
            client = AutoRepairClient(context, Sequence([]), feedback_backend=lambda h: {
                'candidate_hash': h, 'status': 'build_failed', 'log_path': str(context.log)})
            lookup = client.dispatch('arch_knowledge_search_tool', json.dumps({'query': QUERIES['riscv64']}))
            client.events.append({'tool': 'arch_knowledge_search_tool', 'result': lookup})
            client.verify()
            self.assertTrue(client.events[0]['result']['matches'], 'fresh feedback erased historical retrieval evidence')

    def test_disabled_search_is_reported_and_does_not_stop_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            context = workspace(Path(tmp))
            provider = Sequence([response(call('arch_knowledge_search_tool', {'query': QUERIES['riscv64']})),
                                 response(call('finish', {'summary': 'diagnose from source instead'}))])
            result = AutoRepairClient(context, provider, knowledge=ArchitectureKnowledge(enabled=False)).run()
            self.assertEqual(result['model_status'], 'completed')
            output = json.loads(provider.requests[1][-1]['output'])
            self.assertEqual(output['status'], 'disabled')


class ReferenceBoundaries(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        manifest = {'schema_version': 1, 'corpus_version': 'test', 'libraries': {}}
        for arch in QUERIES:
            content = f'{arch} SIMD __portable_add advice.\n\nhttps://example.org/{arch}/abi'
            # Keep paragraphs distinct to test bounded expansion, not just a short fixture.
            long = 'Introduction and applicability.\n\n' + 'Long section.\n\n' * 700 + '\u5411\u91cf\u6307\u4ee4 __portable_add preserves semantics.\n\nhttps://example.org/full'
            local = 'Local repair requests-hawk assertEquals __local_fixture'
            rows = [{'title': 'Portable SIMD', 'content': content},
                    {'title': 'Detailed SIMD', 'content': long},
                    {'title': 'Local example', 'content': local}]
            buffer = io.StringIO(newline='')
            writer = csv.DictWriter(buffer, fieldnames=['title', 'content'], lineterminator='\n')
            writer.writeheader(); writer.writerows(rows)
            data = buffer.getvalue().encode()
            (self.root / (arch + '.csv')).write_bytes(data)
            manifest['libraries'][arch] = {'file': arch + '.csv', 'records': 3,
                'sha256': hashlib.sha256(data).hexdigest(), 'default_sources': ['https://example.org/library'],
                'local_case_hashes': [hashlib.sha256(local.encode()).hexdigest()]}
        (self.root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        self.knowledge = ArchitectureKnowledge(self.root)

    def search(self, query='__portable_add SIMD'):
        return self.knowledge.search(query, 'riscv64', 'x86_64')

    def test_results_cover_both_case_architectures_and_no_third_architecture(self):
        hits = self.search()['matches']
        self.assertEqual(hits[0]['architecture'], 'riscv64')
        self.assertEqual({h['architecture'] for h in hits}, {'riscv64', 'x86_64'})
        self.assertEqual({h['role'] for h in hits}, {'target', 'source'})

    def test_generic_and_unknown_diagnostics_do_not_return_arbitrary_references(self):
        for query in ('error compilation failed', 'zzunseenword999', ''):
            with self.subTest(query=query):
                self.assertEqual(self.search(query)['status'], 'no_match')
                self.assertEqual(self.search(query)['matches'], [])

    def test_chinese_phrase_retrieves_relevant_content(self):
        hits = self.search('\u5411\u91cf\u6307\u4ee4')['matches']
        self.assertTrue(hits)
        self.assertTrue(all('\u5411\u91cf\u6307\u4ee4' in h['content'] for h in hits))

    def test_snippets_are_bounded_and_keep_sources_with_continuation(self):
        hits = self.search()['matches']
        long_hit = next(h for h in hits if h['truncated'])
        self.assertLessEqual(len(long_hit['content']), 2000)
        self.assertIn('https://example.org/full', long_hit['sources'])
        pieces = []; start = 0
        while start is not None:
            part = self.knowledge.read(long_hit['id'], start, 'riscv64', 'x86_64')
            self.assertLessEqual(len(part['content']), 4000)
            pieces.append(part['content']); start = part['next_start']
        self.assertEqual(hashlib.sha256(''.join(pieces).encode()).hexdigest(), long_hit['content_sha256'])

    def test_missing_library_produces_partial_results_and_explicit_error(self):
        (self.root / 'riscv64.csv').unlink()
        result = self.search()
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['errors'][0]['architecture'], 'riscv64')
        self.assertTrue(all(h['architecture'] == 'x86_64' for h in result['matches']))

    def test_cached_library_hash_mismatch_is_detected(self):
        self.search()
        (self.root / 'riscv64.csv').write_bytes(b'title,content\nchanged,tampered\n')
        result = self.search()
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['errors'][0]['reason'], 'knowledge_hash_mismatch')

    def test_missing_manifest_is_not_misreported_as_a_normal_empty_search(self):
        (self.root / 'manifest.json').unlink()
        self.assertEqual(self.search('error compilation failed')['status'], 'unavailable')

    def test_malformed_manifest_is_unavailable_without_crashing_the_flow(self):
        original = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        missing_version = {k: v for k, v in original.items() if k != 'corpus_version'}
        for invalid in ([], None, missing_version):
            with self.subTest(manifest=invalid):
                (self.root / 'manifest.json').write_text(json.dumps(invalid), encoding='utf-8')
                self.assertEqual(self.search()['status'], 'unavailable')

    def test_local_case_policy_applies_to_search_and_direct_read(self):
        self.assertEqual(self.search('__local_fixture')['matches'], [])
        shown = ArchitectureKnowledge(self.root, include_local_cases=True).search('__local_fixture', 'riscv64', 'x86_64')
        self.assertTrue(shown['matches'])
        with self.assertRaisesRegex(ValueError, 'local_reference_disabled'):
            self.knowledge.read(shown['matches'][0]['id'], 0, 'riscv64', 'x86_64')

    def test_read_rejects_other_architectures_and_stale_versions(self):
        hit = self.search()['matches'][0]
        with self.assertRaisesRegex(ValueError, 'outside_case_architectures'):
            self.knowledge.read(hit['id'], 0, 'aarch64', 'x86_64')
        stale = hit['id'].replace(hit['library_sha256'], '0' * 64)
        with self.assertRaisesRegex(ValueError, 'stale_reference_version'):
            self.knowledge.read(stale, 0, 'riscv64', 'x86_64')

    def test_repeated_query_has_identical_output_for_stagnation_detection(self):
        self.assertEqual(self.search(), self.search())
