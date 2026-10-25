import pathlib,tempfile,unittest,subprocess,json,shutil,hashlib
from unittest.mock import patch
try:
    from tools.evident_eval import evidence_tools
except ImportError:evidence_tools=None


class EvidenceTools(unittest.TestCase):
    def setUp(self):self.assertIsNotNone(evidence_tools,'bounded evidence capability missing')
    def test_Q1_static_package_does_not_claim_actual_installation(self):
        identity={'target_arch':'amd64','series':'noble','dependency_lock_hash':'lock'}
        result=evidence_tools.query_index([{'package':'libx-dev','version':'1','sha256':'fixture','files':['usr/lib/elsewhere/x.mod']}],
                                          'x.mod',identity,identity,'candidate')
        self.assertEqual(result['status'],'found');self.assertEqual(result['installation_status'],'unknown')
        self.assertEqual(result['evidence_type'],'frozen_package_contents');self.assertEqual(result['candidate_hash'],'candidate')
    def test_Q2_wrong_environment_is_unknown_not_absent(self):
        result=evidence_tools.query_index([], 'x.h',{'target_arch':'arm64'},{'target_arch':'amd64'},'h')
        self.assertEqual(result['status'],'unknown');self.assertEqual(result['reason'],'environment_identity_mismatch')
    def test_Q4_missing_limit_failure_and_truncation_are_distinct(self):
        with tempfile.TemporaryDirectory() as t:
            result=evidence_tools.query_packages(pathlib.Path(t),'x',{},'h',timeout=None)
        self.assertEqual(result['status'],'unavailable')
        found=evidence_tools.query_index([{'package':'x','files':['x1','x2']}],'x',{}, {},'h',limit=1)
        self.assertTrue(found['truncated'])
        missing=evidence_tools.query_index([], 'x',{}, {},'h')
        self.assertEqual(missing['status'],'not_found')
    def test_V1_malformed_symbols_is_rejected_before_build(self):
        with tempfile.TemporaryDirectory() as t:
            a=pathlib.Path(t)/'old';b=pathlib.Path(t)/'new'
            for p in (a,b):(p/'debian').mkdir(parents=True)
            (a/'debian/libx.symbols').write_text('libx.so.1 libx #MINVER#\n symbol@Base 1\n')
            (b/'debian/libx.symbols').write_text('libx.so.1 libx #MINVER#\n+#MISSING: 1# symbol@Base 1\n')
            result=evidence_tools.review_patch(a,b)
        self.assertEqual(result['status'],'rejected');self.assertEqual(result['findings'][0]['line'],2)
    def test_T6_normal_source_edit_does_not_need_test_justification(self):
        with tempfile.TemporaryDirectory() as t:
            a=pathlib.Path(t)/'old';b=pathlib.Path(t)/'new';a.mkdir();b.mkdir()
            (a/'source.c').write_text('int x=0;\n');(b/'source.c').write_text('int x=1;\n')
            self.assertEqual(evidence_tools.review_patch(a,b)['status'],'pass')
    def test_execution_absence_is_unknown_and_positive_has_source(self):
        e=evidence_tools.execution_evidence('cc -fno-lto x.c',{'rules':{'added':'-fno-lto -fPIC'}},'h','log')
        self.assertEqual({x['token']:x['state'] for x in e},{'-fno-lto':'observed_in_log','-fPIC':'unknown'})

    @unittest.skipUnless(shutil.which('perl'),'native Perl parser smoke is WSL-only')
    def test_matching_symbol_parser_smoke_accepts_legal_missing_annotation(self):
        with tempfile.TemporaryDirectory() as t:
            a=pathlib.Path(t)/'old';b=pathlib.Path(t)/'new'
            a.write_text('libx.so.1 libx #MINVER#\n symbol@Base 1\n')
            b.write_text('libx.so.1 libx #MINVER#\n#MISSING: 1# symbol@Base 1\n')
            script=pathlib.Path(evidence_tools.__file__).with_name('symbols_probe.pl')
            p=subprocess.run(['perl',str(script),str(a),str(b)],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
            self.assertIn('libx.so.1',json.loads(p.stdout)[1])

    def test_Q2_query_does_not_include_unlocked_packages(self):
        with tempfile.TemporaryDirectory() as t:
            root=pathlib.Path(t);(root/'config').mkdir();(root/'dependencies').mkdir()
            good=root/'dependencies/good_1_amd64.deb';good.write_bytes(b'fixture')
            (root/'dependencies/unlocked_1_amd64.deb').write_bytes(b'unlocked')
            (root/'manifest.json').write_text(json.dumps({'build':{'dependency_dirs':['dependencies']}}))
            lock=root/'config/dependency-lock.json';lock.write_text(json.dumps({'dependencies':[{
                'filename':good.name,'package':'good','version':'1','sha256':hashlib.sha256(good.read_bytes()).hexdigest()}]}))
            identity={'dependency_lock_hash':hashlib.sha256(lock.read_bytes()).hexdigest()}
            listed=[]
            def contents(argv,**kwargs):listed.append(pathlib.Path(argv[-1]).name);return subprocess.CompletedProcess(argv,0,'-rw-r--r-- root/root 1 2026-01-01 00:00 ./usr/lib/x.mod\n','')
            with patch.object(evidence_tools.subprocess,'run',contents):
                result=evidence_tools.query_packages(root,'x.mod',identity,'h')
            self.assertEqual(listed,[good.name]);self.assertEqual(result['status'],'found')

    def test_T1_preflight_uses_the_frozen_protected_test_contract(self):
        from tools.evident_eval import preflight_v2
        import inspect
        self.assertIn('acceptance_manifest',inspect.signature(preflight_v2.run).parameters)
        with tempfile.TemporaryDirectory() as t:
            root=pathlib.Path(t);ws=root/'ws'
            for folder in ('original-source/tests','work/repo/tests'):(ws/folder).mkdir(parents=True)
            (ws/'original-source/tests/t.py').write_text('assert important()\n');(ws/'work/repo/tests/t.py').write_text('pass\n')
            manifest=root/'acceptance.json';manifest.write_text(json.dumps({'protected_tests':[{'path':'tests/t.py','token':'assert important()','required':True}]}))
            result=preflight_v2.run(ws,root/'out',root,manifest)
            self.assertEqual(result['status'],'candidate_rejected')

    def test_review_I5_symbol_ownership_is_not_inferred_from_syntax(self):
        result=evidence_tools.symbol_ownership_review({'libA.so':['a@Base'],'libB.so':['b@Base']},
            {'libA.so':[],'libB.so':['a@Base','b@Base']})
        self.assertEqual(result['status'],'pending');self.assertEqual(result['syntax_status'],'pass')
        self.assertEqual(result['ownership_changes'][0]['symbol'],'a@Base')
        proven=evidence_tools.symbol_ownership_review({'libA.so':['a@Base']},{'libB.so':['a@Base']},
            {'a@Base':['libA.so']})
        self.assertEqual(proven['status'],'rejected')
        legal=evidence_tools.symbol_ownership_review({'libA.so':['a@Base']},{'libA.so':['a@Base','new@Base']},
            {'a@Base':['libA.so'],'new@Base':['libA.so']})
        self.assertEqual(legal['status'],'pass')

    def test_review_M1_package_subprocess_timeout_has_exact_reason(self):
        with tempfile.TemporaryDirectory() as t:
            path=pathlib.Path(t)/'locked.deb';path.write_bytes(b'fixture')
            item={'package':'x','version':'1','sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
            with patch.object(evidence_tools,'locked_packages',return_value=[(path,item)]), \
                 patch.object(evidence_tools.subprocess,'run',side_effect=subprocess.TimeoutExpired('dpkg-deb',1)):
                result=evidence_tools.query_packages(t,'x.h',{},'h')
            self.assertEqual(result['query_failure'],'query_timeout');self.assertEqual(result['status'],'unknown')


if __name__=='__main__':unittest.main()
