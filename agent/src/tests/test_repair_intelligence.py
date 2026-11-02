"""Formal integration: real tools/ledger, scripted external model only."""
import json
import unittest
from src.tests import test_direct_controller as fixture
from src.common import digest


class IntelligenceTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def test_context_tool_returns_full_function_and_authorizes_only_returned_source(self):
        self.file.write_text('int other;\nint run() {\n return 1;\n}\nint hidden = 3;\n',encoding='utf-8')
        report,_,_=self.run_script([
            {'action':'read_context','path':'input/value.c','query':'return 1'},
            {'action':'apply_edits','edits':[{'kind':'edit','path':'input/value.c','old_text':'return 1','new_text':'return 2','reason':'correct observed return'}]},
            {'action':'apply_edits','edits':[{'kind':'edit','path':'input/value.c','old_text':'hidden = 3','new_text':'hidden = 4','reason':'unread'}]},
            {'action':'finish'}])
        self.assertIn('int run()',report['tool_results'][0]['content'])
        self.assertIn('return 2',self.file.read_text())
        self.assertIn('hidden = 3',self.file.read_text())
        self.assertFalse(report['tool_results'][2]['ok'])

    def test_reasoning_rejects_forged_range_and_marks_valid_record_stale_after_edit(self):
        ref={'path':'input/value.c','sha256':digest(self.file.read_bytes()),'offset':0,'end_offset':len(self.file.read_text())}
        record={'action':'record_reasoning','hypothesis':'constant incompatible','status':'supported',
                'question':'which value is accepted?','next_probe':'inspect consumers','evidence':[ref]}
        report,_,_=self.run_script([record,{'action':'read_file','path':'input/value.c'},record,self.edit(),{'action':'finish'}])
        self.assertFalse(report['tool_results'][0]['ok'])
        self.assertTrue(report['tool_results'][2]['ok'])
        self.assertTrue(report['repair_memory']['hypotheses'][0]['stale'])

    def test_duplicate_page_does_not_repeat_content_in_model_feedback(self):
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},
                                    {'action':'read_file','path':'input/value.c'},{'action':'finish'}])
        repeated=report['tool_results'][1]
        self.assertTrue(repeated['already_visible'])
        self.assertNotIn('content',repeated)

    def test_ready_review_cannot_hide_unchanged_required_symbol(self):
        self.file.write_bytes(b'one@Base 1.0\n two@Base 1.0\n')
        symbols=self.file.with_name('libother.symbols');self.file.rename(symbols)
        (self.root/'input/initial-build.log').write_text('#MISSING: 2# one@Base 1.0\n#MISSING: 2# two@Base 1.0\n')
        def review(history):
            output=next(json.loads(x['output']) for x in reversed(history) if x.get('type')=='function_call_output')
            packet=output['review_packet']
            return {'action':'review_candidate','candidate_sha256':packet['candidate_sha256'],'decision':'ready','reason':'all entries covered'}
        report,_,_=self.run_script([{'action':'read_file','path':'input/libother.symbols'},
            {'action':'apply_edits','edits':[{'kind':'edit','path':'input/libother.symbols','old_text':'one@Base','new_text':'(optional)one@Base','reason':'private entry requires review'}]},
            review,{'action':'finish'}],candidate_review_enabled=True,max_calls=4)
        self.assertFalse(report['tool_results'][2]['ok'])
        self.assertIn('candidate_review_unresolved_errors',report['tool_results'][2]['error'])
        self.assertEqual(report['error_coverage']['unchanged_required'],['E2'])

    def test_read_context_protected_path_is_rejected(self):
        report,_,_=self.run_script([{'action':'read_context','path':'../secret','query':'x'},{'action':'finish'}])
        self.assertFalse(report['tool_results'][0]['ok'])

    def test_repeat_failure_guard_does_not_spend_another_edit_transaction(self):
        edit=self.edit(new='1')
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},edit,edit,edit,{'action':'finish'}])
        self.assertIn('repeated_rejected_edit',report['tool_results'][3]['error'])
        self.assertEqual(self.file.read_bytes(),b'int value = 1;\n')

    def test_incomplete_model_responses_do_not_poison_valid_edit_memory(self):
        args={k:v for k,v in self.edit().items() if k!='action'}
        raw={'status':'incomplete','output':[{'type':'function_call','call_id':'not-executed',
             'name':'apply_edits','arguments':json.dumps(args)}]}
        report,_,_=self.run_script([{'action':'read_file','path':'input/value.c'},
                                    {'raw':raw},{'raw':raw},self.edit(),{'action':'finish'}],tokens=240000)
        # Isolate rejected-edit memory: both incomplete replies retain their
        # complete unknown-usage reserves, including the expanded tool schemas.
        self.assertEqual(self.file.read_bytes(),b'int value = 2;\n')
        self.assertTrue(report['tool_results'][3]['ok'])
