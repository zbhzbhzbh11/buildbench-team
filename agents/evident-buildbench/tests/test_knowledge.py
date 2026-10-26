import hashlib
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch


def record(key, title, content, arch='aarch64', category='reference'):
    return {'id': key, 'title': title, 'content': content, 'architectures': [arch],
            'content_hash': hashlib.sha256(content.encode('utf-8')).hexdigest(),
            'classification': category, 'applicability': ['Linux only; GCC 15.2; verify target ISA.'],
            'evidence_limits': ['Documentation only; not a validated repair.'],
            'sources': {'urls': ['https://example.org/manual#'+key], 'documents': [],
                        'license_notices': [], 'license_status': 'unknown', 'verification': 'local_only'},
            'provenance': [{'file': 'fixture.csv', 'record_number': 1}]}


def resource(root, records):
    root.mkdir(parents=True, exist_ok=True)
    data = ''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in records).encode('utf-8')
    (root/'records.jsonl').write_bytes(data)
    (root/'manifest.json').write_text(json.dumps({'schema_version': 1, 'version': 'test-v1',
        'records_file': 'records.jsonl', 'records_sha256': hashlib.sha256(data).hexdigest(),
        'record_count': len(records)}), encoding='utf-8')
    return root


class Knowledge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def index(self, rows):
        from src.knowledge import KnowledgeIndex
        return KnowledgeIndex(resource(self.root/'kb', rows))

    def test_identifiers_flags_header_and_chinese_match_without_spaces(self):
        index = self.index([
            record('arm', 'arm_neon.h vaddq_s32 target specific option mismatch', '-march=armv8-a needs NEON. 栈对齐和参数传递规则。'),
            record('generic', 'Introduction', 'Linux user mode reference.')])
        for query in ('arm_neon.h', 'vaddq_s32', '-march=armv8-a', 'target specific option mismatch', '如何检查栈对齐', 'arm_neon.h 头文件'):
            with self.subTest(query=query):
                result = index.search(query, 'x86_64', 'aarch64')
                self.assertEqual(result['matches'][0]['id'], 'arm')
                self.assertIn('GCC 15.2', ' '.join(result['matches'][0]['applicability']))
                self.assertEqual(result['loaded_records'], 2)
                self.assertEqual(result['version'], 'test-v1')

    def test_unrelated_empty_or_architecture_only_query_returns_no_filler(self):
        index = self.index([record('arm', 'AArch64 introduction', 'Linux user mode.')])
        for query in ('', '   ', 'galactic_unicorn_absent_zz42', 'aarch64'):
            self.assertEqual(index.search(query, 'x86_64', 'aarch64')['matches'], [])

    def test_target_priority_keeps_source_and_third_architecture_eligible(self):
        index = self.index([record('arm', 'atomic_compare_exchange', 'ARM atomic ordering.', 'aarch64'),
                            record('x86', 'atomic_compare_exchange', 'X86 atomic ordering.', 'x86_64'),
                            record('rv', 'atomic_compare_exchange', 'RISC-V atomic ordering.', 'riscv64')])
        result = index.search('atomic_compare_exchange', 'x86_64', 'aarch64')
        self.assertEqual([r['id'] for r in result['matches']], ['arm', 'x86', 'rv'])
        for _ in range(3):
            self.assertEqual(index.search('atomic_compare_exchange', 'x86_64', 'aarch64')['matches'], result['matches'])

    def test_source_specific_error_is_found_across_architecture(self):
        index = self.index([record('source', 'immintrin.h _mm_add_epi32', 'x86 intrinsic unavailable on RISC-V.', 'x86_64')])
        result = index.search('immintrin.h', 'x86_64', 'riscv64')
        self.assertEqual(result['matches'][0]['architectures'], ['x86_64'])

    def test_title_and_rare_error_terms_beat_generic_body_mentions(self):
        index = self.index([record('noise', 'Overview', 'linux compiler '+('undefined reference '*30)),
                            record('error', 'undefined reference to __atomic_compare_exchange_16', 'GCC atomics.')])
        self.assertEqual(index.search('undefined reference __atomic_compare_exchange_16', 'x86_64', 'aarch64')['matches'][0]['id'], 'error')

    def test_explicit_error_keywords_outrank_incidental_body_mentions(self):
        index = self.index([record('a-incidental', 'Reference', 'In passing: rare_failure_symbol.'),
                            record('z-keywords', 'Reference', '故障/检索关键词：rare_failure_symbol')])
        self.assertEqual(index.search('rare_failure_symbol', 'x86_64', 'aarch64')['matches'][0]['id'], 'z-keywords')

    def test_compiler_option_trailing_punctuation_is_not_part_of_option(self):
        index = self.index([record('flag', 'Compiler', 'Use -march=armv8-a.')])
        self.assertEqual(index.search('-march=armv8-a', 'x86_64', 'aarch64')['matches'][0]['id'], 'flag')

    def test_budget_does_not_return_a_sliver_before_the_matching_text(self):
        for padding in (*range(680, 981, 40), 1197):
            rows = [record(str(i), 'Reference', ('lead '*1000)+'rare_marker'+str(i)) for i in range(3)]
            for row in rows:
                row['applicability'] = ['Important restriction '+('x'*padding)]
            index = self.index(rows)
            result = index.search('rare_marker0 rare_marker1 rare_marker2', 'x86_64', 'aarch64')
            for hit in result['matches']:
                self.assertIn('rare_marker', hit['excerpt'], str(padding))

    def test_omitted_counter_growth_cannot_overflow_the_complete_response(self):
        first = record('a', 'needle', 'needle')
        first['applicability'][0] += 'x'*5148
        others = [record('z'+str(i), 'needle', 'needle '+str(i)) for i in range(11)]
        for row in others:
            row['applicability'] = ['x'*10000]
        result = self.index([first, *others]).search('needle', 'x86_64', 'aarch64')
        self.assertGreaterEqual(result['omitted_for_budget'], 11)
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 6000)

    def test_response_budget_includes_metadata_and_preserves_scope_sources(self):
        rows = [record(str(i), 'needle failure', 'lead '*1000+'needle failure'+' tail'*2000) for i in range(5)]
        # Make each document distinct: true duplicate bodies must be removed.
        for i, row in enumerate(rows):
            row['content'] += str(i)
            row['content_hash'] = hashlib.sha256(row['content'].encode()).hexdigest()
        index = self.index(rows)
        result = index.search('needle', 'x86_64', 'aarch64', limit=99)
        self.assertLessEqual(len(json.dumps(result, ensure_ascii=False)), 6000)
        self.assertGreater(len(result['matches']), 0)
        self.assertLessEqual(len(result['matches']), 3)
        for hit in result['matches']:
            self.assertTrue(hit['truncated'])
            self.assertTrue(hit['excerpt_label'])
            self.assertIn('needle', hit['excerpt'])
            self.assertEqual(hit['applicability'], ['Linux only; GCC 15.2; verify target ISA.'])
            self.assertEqual(len(hit['sources']['urls']), 1)
            self.assertTrue(hit['evidence_limits'])

    def test_duplicate_content_not_repeated_and_answer_conflict_records_not_enabled(self):
        index = self.index([record('a', 'needle', 'needle body'), record('b', 'duplicate', 'needle body'),
                            record('answer', 'needle known repair', 'needle case patch', category='answer_material'),
                            record('conflict', 'needle bypass', 'needle disable all tests', category='conflicting_instruction')])
        result = index.search('needle', 'x86_64', 'aarch64')
        self.assertEqual([h['id'] for h in result['matches']], ['a'])
        self.assertEqual(result['loaded_records'], 1)
        self.assertEqual(result['excluded_records'], 3)

    def test_cached_resource_is_read_once_and_no_network_is_used(self):
        index = self.index([record('a', 'needle', 'needle body')])
        with patch('socket.create_connection', side_effect=AssertionError('network forbidden')):
            self.assertEqual(index.search('needle', 'x86_64', 'aarch64')['status'], 'available')
            with patch.object(pathlib.Path, 'read_bytes', side_effect=AssertionError('unexpected reread')):
                self.assertEqual(index.search('needle', 'x86_64', 'aarch64')['matches'][0]['id'], 'a')

    def test_missing_bad_hash_malformed_and_wrong_schema_are_visible_unavailable(self):
        from src.knowledge import KnowledgeIndex
        missing = KnowledgeIndex(self.root/'absent').search('needle', 'x86_64', 'aarch64')
        self.assertEqual(missing['status'], 'unavailable')
        self.assertTrue(missing['reason'])
        for fault in ('hash', 'json', 'schema', 'record'):
            root = resource(self.root/fault, [record('a', 'needle', 'needle body')])
            manifest = json.loads((root/'manifest.json').read_text())
            if fault == 'hash':
                (root/'records.jsonl').write_text('garbage')
            elif fault == 'schema':
                manifest['schema_version'] = 99
            elif fault == 'record':
                data = b'{"id":"broken"}\n'
                (root/'records.jsonl').write_bytes(data)
                manifest['records_sha256'] = hashlib.sha256(data).hexdigest()
            else:
                (root/'manifest.json').write_text('{broken')
            if fault != 'json':
                (root/'manifest.json').write_text(json.dumps(manifest))
            result = KnowledgeIndex(root).search('needle', 'x86_64', 'aarch64')
            self.assertEqual(result['status'], 'unavailable', fault)
            self.assertEqual(result['matches'], [])

    def test_zero_limit_is_empty_and_oversized_metadata_is_not_silently_cut(self):
        row = record('a', 'needle', 'needle body')
        row['applicability'] = ['Version restriction '+('critical condition '*1000)]
        index = self.index([row])
        self.assertEqual(index.search('needle', 'x86_64', 'aarch64', limit=0)['matches'], [])
        result = index.search('needle', 'x86_64', 'aarch64')
        self.assertEqual(result['matches'], [])
        self.assertGreater(result['omitted_for_budget'], 0)


if __name__ == '__main__':
    unittest.main()
