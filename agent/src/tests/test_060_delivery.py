"""Known-response correction and real finish capacity, independent of case content."""
import json
import unittest
from unittest.mock import patch
from src.tests import test_hosted_integration as hosted
from src.tests import test_direct_controller as fixture


def prose(text='Candidate edited, ready for the platform build.'):
    return {'choices':[{'finish_reason':'stop','message':{'role':'assistant','content':text}}],
            'usage':{'prompt_tokens':50,'completion_tokens':20}}


class FormatTests(unittest.TestCase):
    setUp=hosted.HostedIntegrationTests.setUp
    provider=hosted.HostedIntegrationTests.provider
    reply=hosted.HostedIntegrationTests.reply
    workspace=hosted.HostedIntegrationTests.workspace

    def test_known_complete_prose_is_correctable_but_never_an_action(self):
        p=self.provider();b=p.parse(prose())
        self.assertTrue(p.recoverable_response(b));self.assertEqual(b.calls,[])
        self.assertTrue(b.history)

    def test_unknown_truncated_reflected_or_bad_identity_is_terminal(self):
        for mutate in (lambda e:e.pop('usage'),
                       lambda e:e['choices'][0].update(finish_reason='length'),
                       lambda e:e['choices'][0]['message'].update(content='synthetic-platform-token')):
            e=prose();mutate(e);p=self.provider()
            self.assertFalse(p.recoverable_response(p.parse(e)))
        p=self.provider();e=self.reply();e['choices'][0]['message']['tool_calls']*=2
        self.assertFalse(p.recoverable_response(p.parse(e)))

    def run_hosted(self,steps):
        from src.main import main
        from src.hosted_provider import HostedProvider
        import os
        self.provider()  # Initialize Windows TLS before clearing process environment.
        self.workspace();sent=[];remaining=iter(steps)
        def complete(provider,body):
            sent.append(json.loads(body));return provider.parse(next(remaining))
        with patch.dict(os.environ,{**self.env,'BB_WORKSPACE':str(self.root)},clear=True), \
             patch('src.deadline.Deadline.guard'),patch.object(HostedProvider,'complete_prepared',complete):
            code=main()
        return code,sent,json.loads((self.root/'output/runtime-state/run-report.json').read_text())

    def test_text_only_finish_is_corrected_by_actual_tool_and_accounted(self):
        code,sent,report=self.run_hosted([prose(),self.reply()])
        self.assertEqual(code,0);self.assertEqual(report['termination']['kind'],'model_finished')
        self.assertEqual(report['http_attempts'],2)
        self.assertIn('correction',json.dumps(sent[1]))
        self.assertEqual(report['global_budget']['unknown_attempts'],0)

    def test_repeated_prose_stops_after_two_corrections(self):
        code,sent,report=self.run_hosted([prose()]*4)
        self.assertEqual(code,1);self.assertEqual(len(sent),3)
        self.assertEqual(report['termination']['kind'],'protocol_failure')

    def test_successful_read_does_not_reset_format_correction_allowance(self):
        read=self.reply();call=read['choices'][0]['message']['tool_calls'][0]
        call['id']='one-read';call['function']={'name':'read_file','arguments':'{"path":"input/value.c"}'}
        listing=self.reply();call=listing['choices'][0]['message']['tool_calls'][0]
        call['id']='one-list';call['function']={'name':'list_files','arguments':'{}'}
        code,sent,report=self.run_hosted([prose(),read,prose(),listing,prose(),self.reply()])
        self.assertEqual(code,1);self.assertEqual(len(sent),5)
        self.assertEqual(report['termination']['kind'],'protocol_failure')


class FinishCapacityTests(unittest.TestCase):
    setUp=fixture.DirectTests.setUp
    run_script=fixture.DirectTests.run_script
    edit=fixture.DirectTests.edit

    def test_limit_that_fits_only_small_finish_does_not_send_unaffordable_read(self):
        # Measure actual serialization, not model token estimates or case names.
        initial,p,_=self.run_script([{'action':'finish'}],direct_delivery=True,tokens=240000)
        from src.direct_controller import prepare_fitting_request
        from src.budget import CaseBudget
        body=json.loads(p.bodies[0]);history=body['input'][1:-1]
        # Main assertion uses a budget comfortably above finish-subset schema,
        # but below the complete normal request. All accounting remains real.
        self.setUp()
        report,provider,_=self.run_script([{'action':'finish','message':'Insufficient room for more investigation.'}],
            direct_delivery=True,tokens=14000)
        self.assertEqual(report['termination']['kind'],'model_finished')
        tools=json.loads(provider.bodies[0])['tools']
        self.assertEqual([t['name'] for t in tools],['finish'])
        self.assertEqual(report['http_attempts'],1)
