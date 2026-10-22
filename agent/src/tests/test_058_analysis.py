import tempfile
import unittest
from pathlib import Path

from src.source_tools import SourceTools
from src.common import AgentError, digest


class Analysis058Tests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name);self.repo=self.root/'repo';self.repo.mkdir()

    def put(self,path,text):
        p=self.repo/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(text.encode('utf-8'))

    def tools(self):return SourceTools(self.repo,self.root/'state')

    def test_line_read_keeps_unicode_crlf_offsets_and_grants_only_returned_source(self):
        self.put('src/a.c','// 中文\r\nint x = 1;\r\nint y = 2;\r\n')
        tools=self.tools()
        self.assertTrue(hasattr(tools,'read_lines'),'line navigation is missing')
        r=tools.read_lines('src/a.c',start=2,count=1)
        self.assertEqual(r['content'],'int x = 1;\r\n')
        self.assertEqual(r['offset'],7)
        self.assertEqual(r['next_line'],3)
        self.assertFalse(tools._covered('src/a.c',r['sha256'],0,7))
        self.assertTrue(tools._covered('src/a.c',r['sha256'],7,19))

    def test_log_reference_ambiguity_lists_candidates_without_read_authority(self):
        self.put('a/main.rs','fn main() {}\n');self.put('b/main.rs','fn main() {}\n')
        tools=self.tools()
        self.assertTrue(hasattr(tools,'locate_source'),'log reference resolver is missing')
        r=tools.locate_source('/usr/src/BUILD/main.rs:17:4')
        self.assertEqual(r['total'],2)
        self.assertTrue(r['ambiguous'])
        self.assertEqual(r['line'],17)
        self.assertFalse(tools._observed)
        with self.assertRaises(AgentError):tools.locate_source('../main.rs:1')

    def test_control_alternatives_profiles_and_unknown_availability_are_preserved(self):
        from importlib.util import find_spec
        self.assertIsNotNone(find_spec('src.build_contracts'),'build constraint analyzer missing')
        from src.build_contracts import analyze_documents
        r=analyze_documents({'input/debian/control':'Source: demo\nBuild-Depends: alpha (>= 2) [arm64] <!nocheck> | beta,\n gamma:any\n'}, {})
        self.assertEqual(len(r['dependencies']),2)
        first=r['dependencies'][0]
        self.assertEqual([x['name'] for x in first['alternatives']],['alpha','beta'])
        self.assertIn('[arm64]',first['declaration'])
        self.assertEqual(first['availability'],'unknown')
        self.assertFalse(r['build_verified'])

    def test_inventory_absence_only_known_with_explicit_complete_inventory(self):
        from importlib.util import find_spec
        self.assertIsNotNone(find_spec('src.build_contracts'))
        from src.build_contracts import analyze_documents
        docs={'debian/control':'Source: demo\nBuild-Depends: absent\n'}
        self.assertEqual(analyze_documents(docs,{'available_build_dependencies':['present']})['dependencies'][0]['availability'],'unknown')
        r=analyze_documents(docs,{'available_build_dependencies':['present'],'dependency_inventory_complete':True})
        self.assertEqual(r['dependencies'][0]['availability'],'absent')

    def test_build_audit_warns_backend_switch_and_never_observes_scanned_files(self):
        self.put('debian/rules','override_dh_auto_test:\n\tdune runtest -p demo\n')
        self.put('dune-project','(lang dune 2.0)\n');self.put('Makefile','test:\n\techo test\n')
        tools=self.tools()
        self.assertTrue(hasattr(tools,'inspect_build'))
        tools.read_file('debian/rules')
        tools.apply_edits([{'kind':'edit','path':'debian/rules','expected_sha256':digest((self.repo/'debian/rules').read_bytes()),
            'old_text':'dune runtest -p demo','new_text':'dh_auto_test -- -p demo','reason':'Preserve intended test backend'}])
        r=tools.inspect_build()
        self.assertTrue(any(x['kind']=='test_backend_change' for x in r['warnings']))
        self.assertNotIn('Makefile',tools._observed)

    def test_related_atomic_sites_are_discovered_without_proving_a_repair(self):
        self.put('a.c','int f() { return __atomic_exchange_n(&x, 1, 0); }\n')
        self.put('b.c','char f() { return __atomic_exchange_n(&y, 1, 0); }\n')
        tools=self.tools();tools.read_file('a.c')
        self.assertTrue(hasattr(tools,'inspect_impact'))
        tools.apply_edits([{'kind':'edit','path':'a.c','expected_sha256':digest((self.repo/'a.c').read_bytes()),
            'old_text':'&x','new_text':'&z','reason':'Fix the observed shared address'}])
        r=tools.inspect_impact()
        self.assertTrue(any(x['path']=='b.c' and x['family']=='atomic' for x in r['related_sites']))
        self.assertFalse(r['repair_verified'])
        self.assertNotIn('b.c',tools._observed)

    def test_direct_edit_parameter_error_explains_required_payload(self):
        self.put('a.c','int value = 1;\n');tools=self.tools()
        with self.assertRaises(AgentError) as caught:
            tools.apply_edits([{'kind':'replace','path':'a.c','new_text':'wrong field','reason':'fix'}])
        self.assertIn('content',getattr(caught.exception,'refusal',{}).get('required_fields',[]))
        self.assertEqual((self.repo/'a.c').read_text(),'int value = 1;\n')

    def test_single_large_analysis_entry_is_bounded_and_explicitly_incomplete(self):
        from src.source_navigation import page
        import json
        r=page({'dependencies':[{'path':'debian/control','line':2,'alternatives':['x'*1000]*100}]},['dependencies'])
        self.assertLess(len(json.dumps(r)),40000)
        self.assertTrue(r['dependencies'][0]['entry_truncated'])

    def test_unreadable_recipe_is_explicit_missing_evidence_not_empty_complete_analysis(self):
        self.put('debian/control','Source: fixture\n')
        (self.repo/'debian/control').write_bytes(b'Source: fixture\nBuild-Depends: \xff\n')
        r=self.tools().inspect_build()
        self.assertFalse(r['scan_complete'])
        self.assertTrue(any(x['kind']=='unreadable_source' for x in r['warnings']))

    def test_dune_declaration_is_not_misidentified_as_generic_make_project(self):
        from src.environment_profile import profile
        self.put('dune-project','(lang dune 3.0)\n');self.put('Makefile','all:\n\tdune build\n')
        self.assertEqual(profile({},self.repo)['build_system'],'dune')

    def test_general_backend_and_generated_source_references_are_retrievable(self):
        from src.retrieval import Retriever
        r=Retriever()
        backend=r.search('dh_auto_test backend parameter forwarding',{'ecosystem':'debian'},'test',limit=5)
        self.assertIn('debian-test-backend-contract',{x['id'] for x in backend['items']})
        generated=r.search('OUT_DIR build.rs generated bindings rerun-if-changed',{'build_system':'cargo'},'compile',limit=5)
        self.assertIn('cargo-generated-source-provenance',{x['id'] for x in generated['items']})

    def test_explicit_resource_configuration_allows_paged_large_generated_source(self):
        import subprocess,sys,os,json
        self.put('large.c','x'*(1024*1024)+'MARKER')
        script=('import json,sys;from pathlib import Path;from src.source_tools import SourceTools;'
            't=SourceTools(Path(sys.argv[1]),Path(sys.argv[2]));'
            'print(json.dumps(t.read_file("large.c",offset=1048576,limit=6)))')
        result=subprocess.run([sys.executable,'-c',script,str(self.repo),str(self.root/'child-state')],
            env={**os.environ,'BB_AGENT_SOURCE_MAX_FILE_BYTES':'4194304'},capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['content'],'MARKER')



if __name__=='__main__':unittest.main()
