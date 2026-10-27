import unittest

from .helpers import Fixture


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.close)

    def score(self, events):
        from tools.buildbench_results.snapshot import Snapshot
        from tools.buildbench_results.scoring import summarize
        return summarize(self.f.config, events, Snapshot(self.f.root/'store'))

    def test_fixed_denominator_and_duplicate_rounds(self):
        self.f.configure_cases(2)
        r = self.f.round(cid='case-000')
        s = self.score([r, r, r])
        self.assertEqual({'N': 2, 'L': 1, 'F': 0, 'B': 0, 'Q': 1, 'E': 0, 'T': 1, 'S': 0, 'unmodified_passed': 0}, s['counts'])

    def test_r1_failure_r2_success_counts_once_and_preserves_history(self):
        r2 = self.f.round(2)
        r2['previous_candidate_sha256'] = '3'*64
        s = self.score([self.f.round(status='failed'), r2])
        self.assertEqual(1, s['counts']['L'])
        self.assertEqual(2, len(s['cases'][0]['rounds']))
        self.assertEqual(2, s['cases'][0]['selected_round'])

    def test_still_resumable_failure_is_not_F(self):
        self.assertEqual(1, self.score([self.f.round(status='failed')])['counts']['Q'])
        self.assertEqual(1, self.score([self.f.round(status='failed'), self.f.ended()])['counts']['F'])

    def test_unmodified_build_pass_is_separate(self):
        r = self.f.round()
        r['candidate']['net_modified'] = False
        s = self.score([r, self.f.ended()])
        self.assertEqual(0, s['counts']['L'])
        self.assertEqual(1, s['counts']['unmodified_passed'])
        self.assertEqual(1, s['counts']['F'])

    def test_environment_and_runner_file_return_are_blocked(self):
        for category in ['environment', 'materials', 'infrastructure']:
            r = self.f.round(status='failed')
            r['failure']['category'] = category
            s = self.score([r])
            self.assertEqual(1, s['counts']['B'])
            self.assertEqual(0, s['counts']['F'])

    def test_each_required_missing_check_is_pending(self):
        for key in self.f.round()['checks']:
            r = self.f.round()
            r['checks'][key]['status'] = 'unknown'
            s = self.score([r, self.f.ended()])
            self.assertEqual(1, s['counts']['Q'], key)

    def test_success_evidence_requires_explicit_expected_hash(self):
        r=self.f.round()
        r['checks']['recipe']['evidence']=[{'path':self.f.proof['path']}]
        self.assertEqual(0,self.score([r])['counts']['L'])

    def test_net_modified_cannot_contradict_original_tree_hash(self):
        r=self.f.round()
        r['candidate']['tree_sha256']='2'*64
        r['build_candidate_sha256']='2'*64
        self.assertEqual(0,self.score([r])['counts']['L'])

    def test_optional_abi_unknown_does_not_deduct(self):
        self.assertEqual(1, self.score([self.f.round()])['counts']['L'])

    def test_original_history_and_synthetic_candidate_cannot_fill_current_numerator(self):
        for origin in ['original_fallback', 'historical_agent', 'simulation']:
            r = self.f.round()
            r['candidate']['origin'] = origin
            self.assertEqual(0, self.score([r])['counts']['L'])

    def test_local_success_without_official_upload(self):
        s = self.score([self.f.round()])
        self.assertEqual((1, 0), (s['counts']['L'], s['counts']['S']))
        self.assertEqual('not_uploaded', s['cases'][0]['official_status'])

    def test_local_and_official_disagreement_preserved_both_directions(self):
        for local, official, expected in [('passed', 'failed', (1, 0)), ('failed', 'succeeded', (0, 1))]:
            s = self.score([self.f.round(status=local), self.f.ended(), self.f.official(official)])
            self.assertEqual(expected, (s['counts']['L'], s['counts']['S']))
            self.assertEqual(official, s['cases'][0]['official_raw_status'])

    def test_wrong_version_candidate_and_unknown_identity_rejected(self):
        for key, val in [('identity_sha256', 'e'*64), ('candidate_sha256', 'e'*64), ('case_id', 'case-a-other'), ('source_sha256', 'e'*64)]:
            o = self.f.official()
            o[key] = val
            s = self.score([self.f.round(), o])
            self.assertEqual(0, s['counts']['S'], key)
            self.assertTrue(s['issues'])
        o = self.f.official()
        del o['identity_sha256']
        self.assertEqual(0, self.score([self.f.round(), o])['counts']['S'])

    def test_duplicate_and_confirmed_correction_receipts(self):
        o = self.f.official()
        corrected = self.f.official('failed', 'r2', revision=2, supersedes='r1', observed_at='2026-10-25T13:00:00Z')
        self.assertEqual(1, self.score([self.f.round(), o, o])['counts']['S'])
        s = self.score([self.f.round(), o, corrected, corrected])
        self.assertEqual(0, s['counts']['S'])
        self.assertEqual(2, len(s['cases'][0]['official_history']))
        self.assertEqual('failed', s['cases'][0]['official_raw_status'])

    def test_receipt_fork_or_conflict_does_not_pick_a_success(self):
        o = self.f.official()
        for newer in [self.f.official('failed', 'r2', revision=2), self.f.official('failed', 'r1')]:
            s = self.score([self.f.round(), o, newer])
            self.assertEqual(0, s['counts']['S'])
            self.assertEqual('unknown', s['cases'][0]['official_status'])

    def test_website_raw_passed_is_not_succeeded(self):
        s = self.score([self.f.round(), self.f.official('passed')])
        self.assertEqual(0, s['counts']['S'])
        self.assertEqual('passed', s['cases'][0]['official_raw_status'])

    def test_receipt_after_cutoff_is_not_counted(self):
        o = self.f.official(observed_at='2026-10-27T00:00:00Z')
        self.assertEqual(0, self.score([self.f.round(), o])['counts']['S'])

    def test_environment_coverage_needs_separate_verified_route(self):
        e = {**self.f.base('environment'), 'usable': True, 'route_kind': 'local_substitute'}
        s = self.score([self.f.round(), e])
        self.assertEqual(1, s['counts']['E'])
        self.assertEqual('local_substitute', s['cases'][0]['environment_route'])

    def test_conflicting_rounds_pending_not_historical_cherry_pick(self):
        s = self.score([self.f.round(), self.f.round(status='failed')])
        self.assertEqual(0, s['counts']['L'])
        self.assertEqual(1, s['counts']['Q'])

    def test_malformed_nested_records_pending_instead_of_crashing(self):
        for key, value in [('checks', []), ('candidate', 'passed'), ('failure', []), ('raw_status', [])]:
            r = self.f.round()
            r[key] = value
            s = self.score([r])
            self.assertEqual((0,1), (s['counts']['L'], s['counts']['Q']), key)
            self.assertTrue(s['issues'])

    def test_event_source_changed_after_parse_cannot_score(self):
        from tools.buildbench_results.snapshot import Snapshot
        from tools.buildbench_results.scoring import summarize
        from .helpers import write
        s = Snapshot(self.f.root/'store')
        ref = write(self.f.root, 'source.json', {'complete': True})
        s.json(ref)
        s.read(self.f.proof)
        r = self.f.round(_source=ref)
        write(self.f.root, 'source.json', b'{')
        s.finish()
        offline = Snapshot(s.root, frozen_files=s.files)
        report = summarize(self.f.config, [r], offline)
        self.assertEqual((0,1), (report['counts']['L'], report['counts']['Q']))

    def test_duplicate_record_from_another_input_does_not_conflict(self):
        from .helpers import write
        r = self.f.round()
        other = {**r, '_source': write(self.f.root, 'copy.json', {'identical_record': True})}
        s = self.score([r, other])
        self.assertEqual(1, s['counts']['L'])
        self.assertEqual(1, len(s['cases'][0]['rounds']))

    def test_conflicting_case_closure_stays_pending(self):
        ended = self.f.ended()
        running = {**ended, 'lifecycle': 'running'}
        s = self.score([self.f.round(status='failed'), ended, running])
        self.assertEqual((0,1), (s['counts']['F'], s['counts']['Q']))

    def test_failure_on_earlier_selected_candidate_not_hidden_by_later_failure(self):
        r2 = self.f.round(2, status='failed')
        r2['previous_candidate_sha256'] = '3'*64
        s = self.score([self.f.round(), r2, self.f.ended()])
        self.assertEqual(1, s['counts']['L'])
        self.assertEqual(1, s['cases'][0]['selected_round'])

    def test_failure_evidence_cannot_override_unknown_success_checks(self):
        # A claim of compiler failure alongside a passing build is a conflict.
        r = self.f.round()
        r['checks']['recipe']['status'] = 'unknown'
        r['failure'] = {'category':'source_build', 'reason':'compiler_failed', 'evidence':[self.f.proof]}
        s = self.score([r,self.f.ended()])
        self.assertEqual((0,1), (s['counts']['F'],s['counts']['Q']))

    def test_local_pending_does_not_deduct_valid_official_success(self):
        r = self.f.round()
        r['checks']['recipe']['status'] = 'unknown'
        s = self.score([r,self.f.official()])
        self.assertEqual((0,1,1), (s['counts']['L'],s['counts']['Q'],s['counts']['S']))

    def test_historical_candidate_does_not_fill_official_current_agent_numerator(self):
        r=self.f.round()
        r['candidate']['origin']='historical_agent'
        self.assertEqual(0,self.score([r,self.f.official()])['counts']['S'])

    def test_unverifiable_new_correction_keeps_official_pending(self):
        correction = self.f.official('failed', 'r2', revision=2, supersedes='r1', evidence=[{'path':str(self.f.root/'missing.json'),'sha256':'e'*64}])
        s = self.score([self.f.round(),self.f.official(),correction])
        self.assertEqual(0,s['counts']['S'])
        self.assertEqual('unknown',s['cases'][0]['official_status'])

    def test_missing_early_round_cannot_be_skipped(self):
        self.assertEqual(0, self.score([self.f.round(2)])['counts']['L'])

    def test_simulated_200_totals_are_explicit(self):
        self.f.configure_cases(200)
        events = []
        for i in range(200):
            cid = f'case-{i:03}'
            if i < 40:
                events.append(self.f.round(cid=cid))
            elif i < 60:
                events.extend([self.f.round(status='failed', cid=cid), self.f.ended(cid)])
            elif i < 160:
                r = self.f.round(status='failed', cid=cid)
                r['failure']['category'] = 'environment'
                events.append(r)
        s = self.score(events)
        self.assertEqual((200, 40, 20, 100, 40, 60), tuple(s['counts'][k] for k in ['N','L','F','B','Q','T']))
        self.assertTrue(s['simulation'])
        self.assertEqual('当前进度', s['report_status'])
        from tools.buildbench_results.reporting import write_summary
        import csv,json,collections
        out=write_summary(s,self.f.root/'simulation-report')
        stored=json.loads((out/'summary.json').read_text(encoding='utf-8'))
        with (out/'cases.csv').open(encoding='utf-8-sig',newline='') as stream:
            csv_rows=list(csv.DictReader(stream))
        self.assertEqual(200,len(csv_rows))
        self.assertEqual({'L':40,'F':20,'B':100,'Q':40},dict(collections.Counter(r['local_category'] for r in csv_rows)))
        self.assertEqual(40,stored['counts']['L'])
        self.assertIn('40/200', (out/'report.md').read_text(encoding='utf-8'))
        self.assertIn('模拟数据', (out/'report.md').read_text(encoding='utf-8'))
