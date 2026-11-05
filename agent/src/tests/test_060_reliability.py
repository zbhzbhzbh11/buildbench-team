"""Offline regression evidence for the twelve-case reliability findings."""
from copy import deepcopy
import json
import unittest

from src.common import AgentError, digest
from src.knowledge_context import KnowledgeContext
from src.progress_guard import facts
from src.retrieval import Retriever
from src.tests import test_direct_controller as fixture
from src.tests import test_060_delivery as delivery_fixture
from src.test_contract import classify_test_contract, check_test_contract
from src.budget import CaseBudget
from src.providers import TransportError


class KnowledgeReliabilityTests(unittest.TestCase):
    def context(self):
        return KnowledgeContext(Retriever(), {
            'ecosystem': 'debian', 'build_system': 'cmake', 'target_arch': 'arm64'})

    def test_macro_conflict_does_not_inject_atomic_link_advice(self):
        result = self.context().automatic_search(
            "error: pasting '__arm_streaming' and '_compatible' does not give a valid preprocessing token",
            'compile')
        self.assertNotIn('aarch64-outline-atomic-helpers', [x['id'] for x in result['items']])

    def test_generic_undefined_reference_does_not_establish_atomic_applicability(self):
        result = self.context().search('undefined reference to missing_function', 'link')
        self.assertNotIn('aarch64-outline-atomic-helpers', [x['id'] for x in result['items']])

    def test_real_atomic_symbol_keeps_its_guidance(self):
        result = self.context().search('undefined reference to __aarch64_cas4_acq_rel', 'link')
        self.assertIn('aarch64-outline-atomic-helpers', [x['id'] for x in result['items']])

    def test_internal_test_timeout_does_not_inject_build_resource_advice(self):
        result = self.context().automatic_search('Assertion failed: timeout != expected_duration', 'test')
        self.assertNotIn('history200-build-timeout', [x['id'] for x in result['items']])

    def test_empty_queries_stop_after_three_even_when_words_change_and_resume(self):
        context = self.context()
        for query in ('shim anchor absent', 'global object rename', 'javascript bootstrap mismatch'):
            self.assertEqual(context.search(query, 'compile')['items'], [])
        restored = self.context()
        restored.restore(context.export())
        result = restored.search('another synonym without evidence', 'compile')
        self.assertEqual(result.get('search_status'), 'paused_empty_searches')
        self.assertEqual(result['items'], [])
        self.assertIn('source', result['guidance'])
        self.assertEqual(restored.report()['blocked_searches'], 1)

    def test_new_observed_failure_can_resume_paused_search_but_same_failure_cannot(self):
        context = self.context()
        original = 'error: missing bootstrap anchor'
        context.automatic_search(original, 'compile')
        for query in ('zz unknown one', 'zz unknown two', 'zz unknown three'):
            context.search(query, 'compile')
        context.automatic_search(original, 'compile')
        self.assertEqual(context.search('zz unknown four', 'compile').get('search_status'),
                         'paused_empty_searches')
        context.automatic_search('help2man: cannot get --help info', 'package')
        result = context.search('help2man', 'package')
        self.assertIn('history200-documentation-wrapper', [x['id'] for x in result['items']])

    def test_same_failure_with_omitted_stage_cannot_reopen_search(self):
        context = self.context()
        context.automatic_search('error: missing old header', 'compile')
        for word in ('a', 'b', 'c'):
            context.search('zzzzzz '+word, 'compile')
        context.automatic_search('error: missing old header')
        self.assertEqual(context.search('zzzzzz d', 'compile').get('search_status'), 'paused_empty_searches')

    def test_fresh_failure_reopens_explicit_search_after_automatic_quota(self):
        context = self.context()
        for number in range(6):
            context.automatic_search('error: missing_input_'+str(number), 'compile')
        for word in ('a', 'b', 'c'):
            context.search('zzzzzz '+word, 'compile')
        context.automatic_search('help2man: cannot get --help info', 'package')
        result = context.search('help2man', 'package')
        self.assertIn('history200-documentation-wrapper', [x['id'] for x in result['items']])

    def test_query_rewording_and_empty_searches_are_not_new_progress(self):
        a = facts([{'action': 'search_knowledge', 'query': 'one'}],
                  [{'ok': True, 'items': [], 'deferred': []}])
        b = facts([{'action': 'search_knowledge', 'query': 'two'}],
                  [{'ok': True, 'items': [], 'deferred': [], 'cache_hit': True}])
        self.assertEqual(a, b)
        self.assertEqual(
            facts([{'action': 'search_text', 'query': 'one'}], [{'ok': True, 'matches': []}]),
            facts([{'action': 'search_text', 'query': 'two'}], [{'ok': True, 'matches': []}]))


class SourceRecoveryTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script

    def test_line_offset_confusion_returns_actionable_units_and_valid_range(self):
        def check(history):
            receipt = next(json.loads(x['output']) for x in reversed(history)
                           if x.get('type') == 'function_call_output')
            self.assertEqual(receipt['error_code'], 'source_line_out_of_range')
            self.assertEqual(receipt['total_lines'], 1)
            self.assertEqual(receipt['units']['start'], '1-based physical line')
            self.assertEqual(receipt['recovery']['arguments']['path'], 'input/value.c')
            self.assertEqual(receipt['recovery']['arguments']['start'], 1)
            return {'action': 'finish', 'message': 'No supported patch yet.'}
        report, _, _ = self.run_script([
            {'action': 'read_lines', 'path': 'input/value.c', 'start': 39000}, check],
            direct_delivery=True)
        self.assertFalse(report['candidate']['modified_paths'])


class DeliveryReliabilityTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def test_zero_change_finish_is_complete_but_ineligible_for_submission(self):
        report, _, _ = self.run_script([{'action': 'finish'}], direct_delivery=True)
        self.assertEqual(report['termination']['kind'], 'model_finished')
        self.assertFalse(report.get('delivery_eligibility', {}).get('eligible', True))
        self.assertEqual(report['delivery_eligibility']['reason'], 'no_net_source_change')
        result = json.loads((self.root/'output/agent-result.json').read_text())
        self.assertEqual(result['status'], 'failed')

    def test_restoring_original_source_cannot_be_submitted_as_a_repair(self):
        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/value.c'}, self.edit(),
            {'action': 'read_file', 'path': 'input/value.c'},
            self.edit('2', '1', digest(b'int value = 2;\n')),
            {'action': 'finish'}], direct_delivery=True)
        self.assertFalse(report['candidate']['modified_paths'])
        self.assertFalse(report['delivery_eligibility']['eligible'])

    def test_new_architecture_option_requires_independent_observed_support(self):
        recipe = self.root/'work/repo/input/Makefile'
        recipe.write_text('CFLAGS = -O2\n')
        change = {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': 'input/Makefile',
            'old_text': '-O2', 'new_text': '-O2 -mno-unverified-feature',
            'reason': 'An unverified compiler option is a guess.'}]}
        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/Makefile'}, change, {'action': 'finish'}],
            direct_delivery=True)
        self.assertFalse(report['tool_results'][1]['ok'])
        self.assertEqual(report['tool_results'][1]['error_code'], 'build_option_evidence_required')
        self.assertEqual(recipe.read_text(), 'CFLAGS = -O2\n')

    def test_supported_option_is_allowed_after_reading_current_build_evidence(self):
        recipe = self.root/'work/repo/input/Makefile'
        recipe.write_text('CFLAGS = -O2\n')
        (self.root/'work/repo/input/compiler-options.txt').write_text('compiler supports -fPIC for shared objects\n')
        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/Makefile'},
            {'action': 'read_file', 'path': 'input/compiler-options.txt'},
            {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': 'input/Makefile',
                'old_text': '-O2', 'new_text': '-O2 -fPIC', 'reason': 'The observed compiler configuration supports PIC.'}]},
            {'action': 'read_file', 'path': 'input/Makefile'},
            {'action': 'finish'}], direct_delivery=True)
        self.assertIn('-fPIC', recipe.read_text())
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_option_in_explicit_rejection_is_counterevidence(self):
        (self.root/'input/initial-build.log').write_text(
            'cc: error: unrecognized command-line option -munknown\n')
        recipe = self.root/'work/repo/input/Makefile'
        recipe.write_text('CFLAGS = -O2\n')
        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/Makefile'},
            {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': 'input/Makefile',
                'old_text': '-O2', 'new_text': '-O2 -munknown', 'reason': 'Must reject contradictory evidence.'}]},
            {'action': 'finish'}], direct_delivery=True)
        self.assertEqual(report['tool_results'][1].get('error_code'), 'build_option_evidence_required')

    def test_changed_recipe_requires_current_source_review_before_delivery(self):
        recipe = self.root/'work/repo/input/Makefile'
        recipe.write_text('all:\n\tcc -c value.c\n')
        report, _, _ = self.run_script([
            {'action': 'read_file', 'path': 'input/Makefile'},
            {'action': 'apply_edits', 'edits': [{'kind': 'edit', 'path': 'input/Makefile',
                'old_text': 'cc -c value.c', 'new_text': '$(CC) -c value.c',
                'reason': 'Respect the selected compiler and retain compilation.'}]},
            {'action': 'finish'},
            {'action': 'read_file', 'path': 'input/Makefile'}, {'action': 'finish'}],
            direct_delivery=True, tokens=240000)
        self.assertFalse(report['tool_results'][2]['finished'])
        self.assertEqual(report['tool_results'][2]['error'], 'candidate_changed_source_review_required')
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_later_edit_cannot_erase_earlier_unread_changed_range(self):
        recipe = self.root/'work/repo/input/Makefile'
        recipe.write_text('one = 1\ntwo = 1\n')
        def change(old, new):
            return {'action':'apply_edits','edits':[{'kind':'edit','path':'input/Makefile',
                'old_text':old,'new_text':new,'reason':'Correct the observed build configuration.'}]}
        report, _, _ = self.run_script([
            {'action':'read_file','path':'input/Makefile'}, change('one = 1','one = 2'),
            {'action':'read_lines','path':'input/Makefile','start':2,'count':1},
            change('two = 1','two = 2'),
            {'action':'read_lines','path':'input/Makefile','start':2,'count':1},
            {'action':'finish'},
            {'action':'read_file','path':'input/Makefile'}, {'action':'finish'}],
            direct_delivery=True, tokens=240000)
        self.assertFalse(report['tool_results'][5]['finished'])
        self.assertTrue(report['delivery_eligibility']['eligible'])

    def test_unknown_warning_option_is_negative_evidence(self):
        (self.root/'input/initial-build.log').write_text(
            "src/value.c:1: error: invalid constant\n"
            "clang: warning: unknown warning option '-Wno-madeup-flag' [-Wunknown-warning-option]\n")
        recipe = self.root/'work/repo/input/Makefile'
        recipe.write_text('CFLAGS = -O2\n')
        report, _, _ = self.run_script([
            {'action':'read_file','path':'input/Makefile'},
            {'action':'apply_edits','edits':[{'kind':'edit','path':'input/Makefile',
                'old_text':'-O2','new_text':'-O2 -Wno-madeup-flag','reason':'Must reject this unsupported option.'}]},
            {'action':'finish'}], direct_delivery=True)
        self.assertEqual(report['tool_results'][1].get('error_code'), 'build_option_evidence_required')


class ProtocolRecoveryTests(unittest.TestCase):
    setUp = delivery_fixture.FormatTests.setUp
    provider = delivery_fixture.FormatTests.provider
    reply = delivery_fixture.FormatTests.reply
    workspace = delivery_fixture.FormatTests.workspace
    run_hosted = delivery_fixture.FormatTests.run_hosted

    def mismatch(self):
        envelope = self.reply()
        envelope['choices'][0]['finish_reason'] = 'stop'
        call = envelope['choices'][0]['message']['tool_calls'][0]
        call['id'] = 'refused-mutation'
        call['function'] = {'name': 'apply_edits', 'arguments': json.dumps({
            'edits': [{'kind': 'edit', 'path': 'input/value.c', 'old_text': '1', 'new_text': '99',
                       'reason': 'This ambiguous response must never execute.'}]})}
        return envelope

    def test_complete_mismatched_finish_is_corrected_without_executing_calls(self):
        p = self.provider()
        response = p.parse(self.mismatch())
        self.assertTrue(p.recoverable_response(response))
        code, sent, report = self.run_hosted([self.mismatch(), self.reply()])
        self.assertEqual(len(sent), 2)
        self.assertEqual((self.root/'work/repo/input/value.c').read_bytes(), b'int value = 1;\n')
        self.assertFalse(report['tool_results'][0]['ok'])
        self.assertEqual(report['global_budget']['unknown_attempts'], 0)
        self.assertEqual(report['format_corrections'], 1)
        self.assertIn('correction', json.dumps(sent[1]))

    def test_mismatch_does_not_mask_other_response_faults(self):
        for fault in ('usage', 'refusal', 'truncation', 'role', 'duplicate', 'credential'):
            with self.subTest(fault=fault):
                envelope = self.mismatch()
                message = envelope['choices'][0]['message']
                if fault == 'usage':
                    envelope.pop('usage')
                elif fault == 'refusal':
                    message['refusal'] = 'Rejected'
                elif fault == 'truncation':
                    envelope['choices'][0]['finish_reason'] = 'length'
                elif fault == 'role':
                    message['role'] = 'user'
                elif fault == 'duplicate':
                    message['tool_calls'] *= 2
                else:
                    message['content'] = 'synthetic-platform-token'
                p = self.provider()
                self.assertFalse(p.recoverable_response(p.parse(envelope)))


class GeneratedContractTests(unittest.TestCase):
    def before(self):
        return ("#!/bin/sh\n# Generated by GNU Autoconf 2.71\n"
                "PACKAGE_VERSION='2.3.4'\nPACKAGE_STRING='sample 2.3.4'\nVERSION='2.3.4'\n"
                "echo 'int test() { return 0; }'\n"
                "if test -z \"$CC\"; then exit 1; fi\n")

    def decision(self, before, after):
        return check_test_contract(before, after, classify_test_contract('input/configure', before))

    def test_only_literal_generated_package_identity_can_change(self):
        before = self.before()
        decision = self.decision(before, before.replace('2.3.4', '2.3.5'))
        self.assertTrue(decision.allowed)
        self.assertFalse(decision.semantic_safety_proven)
        crlf = before.replace('\n', '\r\n')
        self.assertTrue(self.decision(crlf, crlf.replace('2.3.4', '2.3.5')).allowed)

    def test_metadata_exception_cannot_hide_probe_or_shell_changes(self):
        before = self.before()
        for after in (
            before.replace('then exit 1', 'then exit 0'),
            before.replace("PACKAGE_VERSION='2.3.4'", "PACKAGE_VERSION='2.3.5'; exit 0"),
            before.replace("PACKAGE_VERSION='2.3.4'", "PACKAGE_VERSION='$(skip_tests)'"),
            before.replace('test -z', 'test -n'),
            before.replace("echo 'int test() { return 0; }'", ''),
        ):
            with self.subTest(after=after):
                self.assertFalse(self.decision(before, after).allowed)

    def test_named_version_in_a_test_registration_does_not_get_an_exception(self):
        before = "PACKAGE_VERSION='2.3.4'\nadd_test(NAME version COMMAND sample 2.3.4)\n"
        decision = check_test_contract(before, before.replace('2.3.4', '2.3.5'),
                                       classify_test_contract('input/CMakeLists.txt', before))
        self.assertFalse(decision.allowed)

    def test_nested_or_heredoc_identity_assignments_remain_frozen(self):
        for tail in (
            "check_version () {\nVERSION='1.0'\ntest \"$VERSION\" = '1.0' || exit 1\n}\ncheck_version\n",
            "if test -n \"$CC\"; then\nPACKAGE_VERSION='1.0'\nfi\n",
            "cat <<EOF\nPACKAGE_VERSION='1.0'\nEOF\n",
            "echo 'multiline\nPACKAGE_VERSION=1.0\nstring'\n",
            "# maintainer's comment\nif test x; then\nPACKAGE_VERSION='1.0'\nfi\n",
            "echo word#suffix; if test x; then\nPACKAGE_VERSION='1.0'\nfi\n",
            "time if test x; then\nPACKAGE_VERSION='1.0'\nfi\n",
            "result=`\nVERSION='1.0'\ntest \"$VERSION\" = '1.0' || exit 1\n`\n",
            "result=$(\nVERSION='1.0'\ntest \"$VERSION\" = '1.0' || exit 1\n)\n",
        ):
            before = self.before() + tail
            after = before.replace("='1.0'", "='2.0'").replace('VERSION=1.0', 'VERSION=2.0')
            with self.subTest(tail=tail):
                self.assertFalse(self.decision(before, after).allowed)


class ResumeReliabilityTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script

    def budget(self):
        return CaseBudget(seconds=1200, token_limit=240000, max_calls=12,
                          state_path=self.root/'output/shared-capacity.json')

    def test_unknown_usage_is_preserved_and_requires_reconciliation_before_resume(self):
        report, _, ledger = self.run_script([
            {'action':'read_file','path':'input/value.c'},
            TransportError('model_connection_error', recoverable=False)],
            direct_delivery=True, case_budget_override=self.budget())
        self.assertEqual(report['termination']['kind'], 'transport_error')
        before = ledger.summary()
        with self.assertRaisesRegex(AgentError, 'unreconciled_request_usage'):
            self.run_script([{'action':'finish'}], direct_delivery=True, resume=True,
                            case_budget_override=self.budget())
        self.assertEqual(before, ledger.summary())

    def test_dispatch_after_checkpoint_cannot_be_repeated_as_if_it_never_happened(self):
        self.run_script([{'action':'finish'}], direct_delivery=True, case_budget_override=self.budget())
        budget = self.budget()
        budget.reserve(100, 100)
        with self.assertRaisesRegex(AgentError, 'checkpoint'):
            self.run_script([{'action':'finish'}], direct_delivery=True, resume=True,
                            case_budget_override=budget)
