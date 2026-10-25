import hashlib, json, os, pathlib, tempfile, unittest
from unittest.mock import patch
from src.file_tools import Files, tree_hash
from src.case_adapter import CaseContext
from src.evidence import EvidenceState
from src.budget import Ledger, BudgetExceeded
from src.debian_tools import metadata, log_excerpt

class Boundaries(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); self.addCleanup(self.t.cleanup)
        self.root=pathlib.Path(self.t.name); self.repo=self.root/'work/repo';self.repo.mkdir(parents=True)
        (self.root/'input').mkdir();(self.root/'output').mkdir()
        self.p=self.repo/'file';self.p.write_text('first\n'); self.files=Files(self.repo)
    def case(self):
        (self.root/'input/case.json').write_text(json.dumps({'case_id':'some-case','platform':{'source_arch':'arm64','target_arch':'amd64'},'release':{'version':'v0.1'}}))
        (self.root/'input/initial-build.log').write_text('error at first\n')
        return CaseContext.load(self.root)
    def test_normalizes_architecture(self):
        c=self.case();self.assertEqual((c.source_arch,c.target_arch),('aarch64','x86_64'))
    def test_missing_log_rejected(self):
        self.case();(self.root/'input/initial-build.log').unlink()
        with self.assertRaises(ValueError):CaseContext.load(self.root)
    def test_initial_input_cannot_be_written(self):
        self.case()
        with self.assertRaises(ValueError):self.files.read('../../input/case.json')
    def test_absolute_path_rejected(self):
        with self.assertRaises(ValueError):self.files.read(str(self.p))
    @unittest.skipIf(os.name=='nt','link permission tested on Linux')
    def test_symlink_escape_rejected(self):
        (self.repo/'link').symlink_to(self.root/'input',target_is_directory=True)
        with self.assertRaises(ValueError):self.files.read('link/case.json')
    def test_full_long_read_and_repeat_allowed(self):
        self.p.write_bytes(b'abc\n'*30000);r=self.files.read('file')
        self.assertEqual(r['content'],'abc\n'*30000);self.assertEqual(self.files.read('file'),r)
    def test_stale_write_rejected_and_original_preserved(self):
        r=self.files.read('file');self.p.write_text('other\n')
        with self.assertRaises(ValueError):self.files.replace('file','new\n',r['sha256'])
        self.assertEqual(self.p.read_text(),'other\n')
    def test_complete_write_receipt_matches_actual_bytes(self):
        r=self.files.read('file');receipt=self.files.replace('file','second\n',r['sha256'])
        self.assertTrue(receipt['changed']);self.assertEqual(self.p.read_bytes(),b'second\n')
        self.assertEqual(receipt['after_hash'],hashlib.sha256(b'second\n').hexdigest())
    def test_empty_diff_not_claimed_changed(self):
        r=self.files.read('file');receipt=self.files.replace('file',r['content'],r['sha256'])
        self.assertFalse(receipt['changed'])
    def test_fragment_cannot_replace_large_complete_file(self):
        old=''.join('int value_%d = %d;\n'%(i,i) for i in range(3292))
        self.p.write_text(old);r=self.files.read('file')
        with self.assertRaisesRegex(ValueError,'suspicious_full_file_replacement'):
            self.files.replace('file',''.join(old.splitlines(True)[:57]),r['sha256'])
        self.assertEqual(self.p.read_text(),old)
    def test_large_file_minimal_complete_edit_remains_allowed(self):
        old=''.join('int value_%d = %d;\n'%(i,i) for i in range(200))
        self.p.write_text(old);r=self.files.read('file');new=old.replace('value_100 = 100','value_100 = 101')
        self.assertTrue(self.files.replace('file',new,r['sha256'])['changed'])
        self.assertEqual(self.p.read_text(),new)
    def test_nonempty_file_cannot_be_replaced_with_blank_content(self):
        r=self.files.read('file')
        with self.assertRaisesRegex(ValueError,'empty_full_file_replacement'):
            self.files.replace('file',' \n',r['sha256'])
        self.assertEqual(self.p.read_text(),'first\n')
    def test_failed_replace_keeps_original(self):
        r=self.files.read('file')
        with patch('src.file_tools.os.replace',side_effect=OSError('disk fault')):
            with self.assertRaises(OSError):self.files.replace('file','new',r['sha256'])
        self.assertEqual(self.p.read_text(),'first\n')
    def test_postwrite_read_failure_restores_original_bytes(self):
        r=self.files.read('file');old=self.p.read_bytes();real=pathlib.Path.read_bytes;calls=[]
        def read(p):
            if p==self.p:
                calls.append(1)
                if len(calls)==2:raise OSError('postwrite fault')
            return real(p)
        with patch.object(pathlib.Path,'read_bytes',read):
            with self.assertRaises(OSError):self.files.replace('file','new',r['sha256'])
        self.assertEqual(self.p.read_bytes(),old)
    def test_parallel_reservations_cannot_overspend(self):
        from concurrent.futures import ThreadPoolExecutor
        p=self.root/'ledger.json';Ledger(p,30)
        def reserve(_):
            try:Ledger(p,30).reserve(20,'parallel');return True
            except BudgetExceeded:return False
        with ThreadPoolExecutor(2) as pool:result=list(pool.map(reserve,range(2)))
        self.assertEqual(sorted(result),[False,True]);self.assertEqual(Ledger(p,30).summary()['reserved_cny'],20)
    def test_edit_invalidates_findings_but_keeps_history_and_feedback(self):
        s=EvidenceState({'candidate_hash':'old','status':'build_failed'});s.findings['x']={'candidate_hash':'old'}
        s.edited({'changed':True,'path':'file'},'new')
        self.assertEqual(s.findings,{});self.assertEqual(len(s.history),1)
        self.assertEqual(s.current('new')['current_build_status'],'unverified')
    def test_feedback_replaces_previous_only_for_matching_candidate(self):
        s=EvidenceState({'candidate_hash':'old','status':'build_failed'})
        with self.assertRaises(ValueError):s.update_feedback({'candidate_hash':'old','status':'success','artifacts':['a']},'new')
        s.update_feedback({'candidate_hash':'new','status':'build_failed'},'new')
        self.assertEqual(s.feedback['candidate_hash'],'new')
    def test_success_without_artifacts_rejected(self):
        s=EvidenceState({})
        with self.assertRaises(ValueError):s.update_feedback({'candidate_hash':'new','status':'success','artifacts':[]},'new')
    def test_debian_metadata_and_series_preserved(self):
        d=self.repo/'debian';(d/'source').mkdir(parents=True);(d/'patches').mkdir()
        (d/'control').write_text('Source: abc\nBuild-Depends: gcc,\n pkg-config\n\nPackage: abc\nArchitecture: any\n')
        (d/'changelog').write_text('abc (1.2-3) unstable; urgency=medium\n')
        (d/'source/format').write_text('3.0 (quilt)\n');(d/'patches/series').write_text('# comment\nfix.patch -p1\n')
        m=metadata(self.files);self.assertEqual(m['patches'],['fix.patch']);self.assertEqual(m['version'],'1.2-3')
    def test_log_excerpt_references_real_lines(self):
        p=self.root/'log';p.write_text('ok\ncompile\nfatal error: missing\nstop\n')
        r=log_excerpt(p);self.assertIn('3: fatal error: missing',r['excerpt']);self.assertEqual(r['total_lines'],4)
    def test_first_failure_is_not_lost_among_many_downstream_errors(self):
        p=self.root/'log';p.write_text('fatal error: ROOT_CAUSE\n'+'context\n'*20+
            ''.join('error: downstream_%d\n'%i for i in range(100)))
        r=log_excerpt(p)
        self.assertIn('1: fatal error: ROOT_CAUSE',r['excerpt'])
        self.assertIn('error: downstream_99',r['excerpt'])
    def test_budget_unknown_retained_after_resume(self):
        p=self.root/'ledger.json';l=Ledger(p,limit=30);ticket=l.reserve(1,'a')
        l=Ledger(p,limit=30);self.assertEqual(l.summary()['reserved_cny'],1)
        l.settle(ticket,0.1,{'input_tokens':1});self.assertAlmostEqual(Ledger(p,limit=30).summary()['spent_cny'],0.1)
    def test_budget_cannot_reset_by_new_limit(self):
        p=self.root/'ledger.json';l=Ledger(p,limit=30);l.reserve(29,'a')
        with self.assertRaises(ValueError):Ledger(p,limit=60)
    def test_budget_refuses_before_crossing_limit(self):
        l=Ledger(self.root/'ledger.json',limit=30);l.reserve(29.9,'a')
        with self.assertRaises(BudgetExceeded):l.reserve(.2,'b')
        self.assertEqual(l.summary()['http_calls'],1)
    def test_no_http_or_token_total_limit(self):
        l=Ledger(self.root/'ledger.json',limit=30)
        for _ in range(110):l.settle(l.reserve(.01,'a'),.001,{'input_tokens':100000})
        self.assertEqual(l.summary()['http_calls'],110)
        self.assertAlmostEqual(l.summary()['spent_cny'],.11)

if __name__=='__main__':unittest.main()
