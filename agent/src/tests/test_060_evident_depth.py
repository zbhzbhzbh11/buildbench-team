"""Paper-to-implementation gaps exercised through generic offline fixtures."""
import json
import unittest

from src.common import AgentError, digest
from src.hosted_delivery import delivery_specs
from src.direct_controller import specs
from src.tests import test_direct_controller as fixture
from src.build_contracts import analyze_documents
from src.evidence_context import EvidenceContext
from src.tests import test_060_hypotheses as hypothesis_fixture
from src.log_analyzer import analyze
from pathlib import Path
from tempfile import TemporaryDirectory
from src.error_coverage import ErrorCoverage
from src.inquiry_state import InquiryState
from src.knowledge_context import KnowledgeContext
from src.retrieval import Retriever
from unittest.mock import patch
from src.log_analyzer import window
from src.direct_controller import _search_log


class HostedAnalysisTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def test_existing_read_only_analysis_tools_are_in_hosted_registry(self):
        names={row['name'] for row in delivery_specs(specs())}
        self.assertTrue({'locate_source','inspect_relations','inspect_impact','inspect_errors'}<=names)
        self.assertFalse(names & {'build','shell','upload_file_to_obs_tool'})

    def test_hosted_analysis_cannot_replace_current_source_observation(self):
        report, _, _ = self.run_script([
            {'action':'locate_source','reference':'value.c:1'},
            {'action':'inspect_relations','query':'value','relation':'reference'},
            {'action':'inspect_impact'}, self.edit(), {'action':'finish'}], direct_delivery=True)
        self.assertTrue(all(row['ok'] for row in report['tool_results'][:3]))
        self.assertFalse(report['tool_results'][3]['ok'])
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')

    def test_hosted_hypothesis_receipts_feed_the_real_context_projection(self):
        calls=[]
        original=EvidenceContext.set_priority_evidence
        def record_context(context,refs):
            calls.append(refs)
            return original(context,refs)
        def hypothesis(history):
            receipts=[json.loads(row['output']) for row in history
                      if row.get('type')=='function_call_output']
            ids=receipts[-1]['evidence_ids']
            return {'action':'record_hypothesis','claim':'The source constant may conflict with the required definition.',
                    'status':'investigating','support_ids':ids,'explanation':'Observed the actual declaration.',
                    'gaps':['Need to verify the required constant.']}
        with patch.object(EvidenceContext,'set_priority_evidence',record_context):
            report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},
                                       hypothesis,{'action':'finish'}],direct_delivery=True)
        self.assertTrue(report['tool_results'][1]['ok'])
        self.assertTrue(any(any(row.get('path')=='input/value.c' for row in refs) for refs in calls))


class RecipeContextTests(unittest.TestCase):
    def test_rpm_macros_stage_and_arch_conditions_are_preserved_as_declarations(self):
        text=("%global abi 64\n%ifarch aarch64\nBuildRequires: runtime-devel >= 2\n"
              "%else\nBuildRequires: other-devel\n%endif\n%build\n%cmake -DENABLE_ABI=%{abi}\n"
              "%check\nctest --output-on-failure\n")
        result=analyze_documents({'input/pkg.spec':text},{})
        facts=result.get('recipe_facts',[])
        macros=[r for r in facts if r['kind']=='macro']
        self.assertEqual(macros[0]['name'],'abi')
        deps=[r for r in facts if r['kind']=='dependency_declaration']
        self.assertEqual(deps[0]['conditions'],['%ifarch aarch64'])
        self.assertIn('else',deps[1]['conditions'][0])
        test=next(r for r in facts if r.get('value')=='ctest --output-on-failure')
        self.assertEqual(test['stage'],'%check')
        self.assertFalse(result['build_verified'])

    def test_make_target_flags_and_conditional_branches_are_linked_without_execution(self):
        text=("export DEB_CFLAGS_MAINT_APPEND = -DPLATFORM_BUILD\nifeq ($(TARGET),arm64)\n"
              "CFLAGS += -mfeature\nendif\noverride_dh_auto_build:\n\tdh_auto_build -- FLAGS='$(CFLAGS)'\n")
        facts=analyze_documents({'input/debian/rules':text},{})['recipe_facts']
        flag=next(r for r in facts if r.get('name')=='CFLAGS')
        self.assertEqual(flag['conditions'],['ifeq ($(TARGET),arm64)'])
        command=next(r for r in facts if r['kind']=='command')
        self.assertEqual(command['stage'],'override_dh_auto_build')
        self.assertIn('$(CFLAGS)',command['value'])

    def test_make_else_if_keeps_prior_branch_exclusion_and_new_architecture(self):
        text=("ifeq ($(TARGET),arm64)\nCFLAGS += -moutline-atomics\n"
              "else ifeq ($(TARGET),riscv64)\nCFLAGS += -march=rv64gc\n"
              "else\nCFLAGS += -fPIC\nendif\n")
        facts=analyze_documents({'input/Makefile':text},{})['recipe_facts']
        riscv=next(row for row in facts if '-march=rv64gc' in row['value'])
        self.assertIn('ifeq ($(TARGET),riscv64)',riscv['conditions'])
        self.assertTrue(any('else of' in condition and 'arm64' in condition for condition in riscv['conditions']))

    def test_make_branch_comments_do_not_change_conditional_scope(self):
        text=("ifeq ($(TARGET),arm64) # architecture branch\nCFLAGS += -moutline-atomics\n"
              "else # other targets\nCFLAGS += -fPIC\nendif # end branch\nLDFLAGS += -shared\n")
        facts=analyze_documents({'input/Makefile':text},{})['recipe_facts']
        alternate=next(row for row in facts if '-fPIC' in row['value'])
        self.assertIn('else of ifeq ($(TARGET),arm64)',alternate['conditions'])
        outside=next(row for row in facts if '-shared' in row['value'])
        self.assertEqual(outside['conditions'],[])


class EvidencePriorityTests(unittest.TestCase):
    def test_support_and_counter_survive_newer_unrelated_reads_within_budget(self):
        context=EvidenceContext({'failure_log_sha256':'a'*64})
        source='int supported_fact = 1;\n'
        version=digest(source.encode())
        context.observe('read_file',{'path':'input/cause.c','sha256':version,'offset':0,'content':source})
        context.observe('read_log_window',{'text':'91: error: counterexample\n'})
        for number in range(12):
            context.observe('read_file',{'path':'input/noise'+str(number)+'.c',
                'sha256':digest(str(number).encode()),'offset':0,'content':'/* noise */\n'*200})
        context.set_priority_evidence([
            {'kind':'source','path':'input/cause.c','sha256':version,'offset':0,'end_offset':len(source)},
            {'kind':'log','sha256':'a'*64,'line':91}])
        restored=EvidenceContext.restore(context.export())
        history,visible,_=restored.project(6500,recent_groups=0)
        self.assertIn('supported_fact',json.dumps(history))
        self.assertIn('counterexample',json.dumps(history))
        self.assertTrue(any(row['path']=='input/cause.c' for row in visible))

    def test_pins_cannot_resurrect_stale_or_never_read_source(self):
        context=EvidenceContext({'failure_log_sha256':'a'*64})
        context.observe('read_file',{'path':'input/value.c','sha256':'b'*64,'offset':0,'content':'old secret text'})
        context.invalidate(['input/value.c'])
        context.set_priority_evidence([
            {'kind':'source','path':'input/value.c','sha256':'b'*64,'offset':0,'end_offset':15},
            {'kind':'source','path':'input/unread.c','sha256':'c'*64,'offset':0,'end_offset':99}])
        history,visible,_=context.project(6000,0)
        self.assertFalse(visible)
        self.assertNotIn('old secret text',json.dumps(history))

    def test_hypothesis_ids_return_actual_recovery_choices(self):
        ledger,_,source,_=hypothesis_fixture.LedgerTests().ledger()
        row=ledger.record(claim='A supported observation',status='supported',
                          support_ids=[source],explanation='Actual source observed.')
        with self.assertRaises(AgentError) as failed:
            ledger.record(id='invented',claim='Another claim',status='investigating',explanation='Need correction.')
        self.assertIn(row['id'],failed.exception.refusal['current_hypothesis_ids'])


class DiagnosticDiversityTests(unittest.TestCase):
    def test_repeated_high_rank_lines_do_not_evict_distinct_causal_diagnostic(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log'
            path.write_text('lib.c:3: error: missing generated header\n'+
                            'Assertion failed: same_failure\n'*70)
            result=analyze(path)
            self.assertTrue(any('missing generated header' in row['text'] for row in result['candidates']))

    def test_diagnostic_identity_preserves_meaningful_symbol_widths(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log'
            path.write_text("a.c:10: error: undefined reference to __atomic_load_8\n"
                            "a.c:20: error: undefined reference to __atomic_load_16\n")
            self.assertEqual(len(analyze(path)['candidates']),2)

    def test_expected_configure_probe_errors_are_not_mandatory_issues(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log'
            path.write_text("./configure\nchecking compiler features\ngcc -c conftest.c\n"
                            "conftest.c:1: error: expected missing feature\n"
                            "configure: error: required toolchain unavailable\n")
            coverage=ErrorCoverage(path)
            self.assertEqual(len(coverage.items),1)
            self.assertIn('required toolchain unavailable',coverage.items[0]['key'])

    def test_initial_issue_materialization_is_bounded_but_obligations_remain_known(self):
        obligations=[{'id':'E'+str(n),'key':'distinct diagnostic '+str(n)} for n in range(2000)]
        inquiry=InquiryState(obligations,log_sha256='a'*64)
        self.assertLessEqual(len(inquiry.issues),64)
        self.assertEqual(len(inquiry.obligation_ids),2000)
        self.assertEqual(inquiry.summary()['deferred_initial_obligations'],1936)
        restored=InquiryState.restore(inquiry.export())
        self.assertEqual(restored.summary()['deferred_initial_obligations'],1936)
        restored.open('Inspect deferred diagnostic',obligation_ids=['E1999'])

    def reviewed_inquiry(self):
        obligations=[{'id':'E'+str(n),'key':'diagnostic '+str(n)} for n in range(65)]
        inquiry=InquiryState(obligations,log_sha256='a'*64)
        evidence=inquiry.observe('read_log_window',{}, {'text':'1: error: observed failure\n'})['evidence_ids']
        inquiry.bind_patch('b'*64,[],[])
        inquiry.review('b'*64,[{'issue_ids':list(inquiry.issues),'disposition':'downstream',
            'reason':'A model judgment from observed evidence.','evidence_ids':evidence}],ready=False)
        return inquiry

    def test_deferred_obligations_cannot_be_implicitly_approved(self):
        inquiry=self.reviewed_inquiry()
        self.assertFalse(inquiry.ready('b'*64))
        with self.assertRaisesRegex(AgentError,'deferred'):
            inquiry.review('b'*64,[],ready=True)

    def test_expanding_an_existing_question_invalidates_its_previous_review(self):
        inquiry=self.reviewed_inquiry()
        question=next(iter(inquiry.issues.values()))
        inquiry.open(question['question'],obligation_ids=['E64'])
        self.assertEqual(inquiry.summary()['deferred_initial_obligations'],0)
        self.assertFalse(inquiry.ready('b'*64))

    def test_combining_already_observed_diagnostics_does_not_reopen_empty_search(self):
        context=KnowledgeContext(Retriever(),{'ecosystem':'debian'})
        context.automatic_search('error: missing old header','compile')
        context.automatic_search('error: invalid constant','compile')
        for word in ('a','b','c'):
            context.search('zzzzz '+word,'compile')
        context.automatic_search('1: error: missing old header\n2: error: invalid constant\n')
        self.assertEqual(context.search('zzzzz d','compile').get('search_status'),'paused_empty_searches')


class LargeLogTests(unittest.TestCase):
    def test_long_preceding_line_does_not_consume_requested_page_or_stall_cursor(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log'
            path.write_bytes(b'x'*(3*1024*1024)+b'\nerror: target_cause\nfinal\n')
            with patch('src.log_analyzer.FULL_SCAN_BYTES',1000):
                self.assertIn('2: error: target_cause',window(path,2,1)['text'])
                result=_search_log(path,'target_cause',start=2,context=0)
            self.assertEqual(result['matches'],[{'line':2,'offset':7}])
            self.assertTrue(result['next_start'] is None or result['next_start']>2)

    def test_large_search_pages_advance_without_skipping_matches(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log'
            path.write_text('progress\n'*400+'error: target\n')
            start=1;found=[]
            with patch('src.log_analyzer.FULL_SCAN_BYTES',64),patch('src.log_access.PAGE_BYTES',512), \
                 patch('src.log_access.BLOCK_BYTES',256):
                for _ in range(20):
                    result=_search_log(path,'target',start=start,context=0)
                    found.extend(result['matches'])
                    if result['next_start'] is None:break
                    self.assertGreater(result['next_start'],start)
                    start=result['next_start']
                else:self.fail('Pagination failed to reach the end')
            self.assertEqual(found,[{'line':401,'offset':7}])

    def test_sample_gaps_do_not_inherit_an_unobserved_configure_stage(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log'
            path.write_text('./configure\n'+'progress\n'*400+'error: real_tail_failure\n')
            with patch('src.log_analyzer.FULL_SCAN_BYTES',64),patch('src.log_analyzer.SAMPLE_BYTES',128):
                result=analyze(path)
                self.assertEqual(result['candidates'][0]['text'],'error: real_tail_failure')
                self.assertEqual(result['candidates'][0]['stage'],'unknown')
                self.assertTrue(any('real_tail_failure' in row['key'] for row in ErrorCoverage(path).items))

    def test_sampled_summary_and_requested_windows_keep_real_physical_lines(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log'
            path.write_text('ordinary build progress\n'*6000+'src/a.c:9: error: final_cause\n')
            with patch('src.log_analyzer.FULL_SCAN_BYTES',3000,create=True), \
                 patch('src.log_analyzer.SAMPLE_BYTES',512,create=True):
                result=analyze(path)
                self.assertFalse(result.get('scan_complete',True))
                self.assertEqual(result['total_lines'],6001)
                self.assertEqual(result['candidates'][0]['line'],6001)
                self.assertIn('6001: src/a.c:9: error: final_cause',window(path,6001,1)['text'])
                found=_search_log(path,'final_cause',start=6000)
                self.assertEqual(found['matches'][0]['line'],6001)
                self.assertEqual(found['sha256'],digest(path.read_bytes()))
                self.assertEqual(found['search_scope'],'large_log_page')
                self.assertTrue(ErrorCoverage(path).truncated)

    def test_sparse_index_preserves_line_and_character_offsets_across_blocks(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log'
            raw=('progress €\n'*170000+'error: target_漢\n').encode()
            path.write_bytes(raw)
            with patch('src.log_analyzer.FULL_SCAN_BYTES',1000),patch('src.log_analyzer.SAMPLE_BYTES',512):
                self.assertIn('170001: error: target_漢',window(path,170001,1)['text'])
                found=_search_log(path,'target_漢',start=170000,limit=2)
                self.assertEqual(found['matches'],[{'line':170001,'offset':7}])
                self.assertEqual(found['sha256'],digest(raw))

    def test_long_physical_line_search_does_not_lose_text_beyond_rendered_prefix(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log'
            path.write_text('x'*5000+'actual_cause\nsecond line\n')
            with patch('src.log_analyzer.FULL_SCAN_BYTES',3000):
                result=_search_log(path,'actual_cause',limit=1)
            self.assertEqual(result['matches'],[{'line':1,'offset':5000}])
            self.assertTrue(result['lines'][0]['truncated'])

    def test_oversized_optional_prediction_comparison_does_not_abort_repair(self):
        from src.feedback_comparison import compare_feedback
        with TemporaryDirectory() as directory:
            path=Path(directory)/'log';path.write_text('ordinary progress\n'*100)
            history={'status':'bound_untrusted_history','attempts':[{'causal_context':{'hypotheses':[
                {'id':'H1','claim':'Earlier guess','prediction':{'expected_absent':['error']}}]}}]}
            with patch('src.feedback_comparison.MAX_FEEDBACK_BYTES',32,create=True):
                result=compare_feedback(history,path)
            self.assertEqual(result['status'],'unavailable')
            self.assertEqual(result['reason'],'feedback_log_exceeds_comparison_scope')
