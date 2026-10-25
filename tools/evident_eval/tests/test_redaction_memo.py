"""Repeated retained scalar redaction stays exact and bounded per invocation."""
import json,unittest
from unittest import mock
from tools.evident_eval import failure_index as f,trace_capture as t
from tools.evident_eval.tests.test_failure_index import command

class RedactionMemo(unittest.TestCase):
    def state(self,count=32,word='shared-value'):
        state=f.ContextStore('memo',initial_cwd='/shared/path',initial_root='/')
        for sequence in range(1,count+1):
            event=t.parse_record(command(sequence,program='/bin/tool',args=json.dumps(word)+','+json.dumps(word)).rstrip(),sequence)
            f.record_process_event(event,state)
        return state

    def test_repeated_scalars_are_evaluated_once_without_changing_state(self):
        state=self.state();before=state.snapshot()
        with mock.patch.object(t,'redact_string',wraps=t.redact_string) as redactor:
            state._redact_known(('CANARY-not-present',))
        self.assertEqual(state.snapshot(),before)
        counts={}
        for call in redactor.call_args_list:counts[call.args[0]]=counts.get(call.args[0],0)+1
        self.assertTrue(counts)
        self.assertTrue(all(n==1 for n in counts.values()),counts)

    def test_new_secret_and_later_context_cannot_reuse_an_old_answer(self):
        state=self.state(2,'CANARY-first')
        state._redact_known(('different-secret',))
        self.assertIn('CANARY-first',json.dumps(state.snapshot()))
        state._redact_known(('CANARY-first',))
        self.assertNotIn('CANARY-first',json.dumps(state.snapshot()))
        event=t.parse_record(command(20,args='"CANARY-first", "CANARY-second"').rstrip(),3)
        f.record_process_event(event,state)
        state._redact_known(('CANARY-first','CANARY-second'))
        self.assertNotIn('CANARY-',json.dumps(state.snapshot()))
        context=state.contexts[state.processes[20]]
        context['argv']=['CANARY-first']
        state._redact_known(('CANARY-first',))
        self.assertEqual(context['argv'],[''])
        self.assertIn('context_values_redacted',context['missing_context'])

    def test_unicode_large_and_nonplain_strings_keep_exact_projection(self):
        class UnhashableString(str):
            __hash__=None
        state=self.state(1)
        context=next(iter(state.contexts.values()))
        values=['甲🙂'*12,'x'*1025,'z'*70000,UnhashableString('secret-marker')]
        context['argv']=[*values,*values]
        expected=[t.redact_string(v,('secret-marker','甲')) for v in context['argv']]
        with mock.patch.object(t,'redact_string',wraps=t.redact_string) as redactor:
            state._redact_known(('secret-marker','甲'))
        self.assertEqual(context['argv'],expected)
        for value in values[1:]:
            self.assertEqual(sum(call.args[0]==value for call in redactor.call_args_list),2)
        state._dirty.add(context['context_id']);state._enforce()
        self.assertLessEqual(state.context_bytes,state.context_budget)
        self.assertLessEqual(len(f.encoded(context)),f.CONTEXT_LIMIT)

    def test_no_secret_is_no_work_and_capacity_never_changes_redaction(self):
        state=self.state(1)
        with mock.patch.object(t,'redact_string',wraps=t.redact_string) as redactor:state._redact_known(())
        redactor.assert_not_called()
        context=next(iter(state.contexts.values()))
        values=['value-'+str(n) for n in range(300)]
        context['argv']=[*values,*values]
        with mock.patch.object(t,'redact_string',wraps=t.redact_string) as redactor:state._redact_known(('value-299',))
        self.assertEqual(context['argv'],[t.redact_string(v,('value-299',)) for v in [*values,*values]])
        # Bounded memo stops admitting keys. Tail values still receive real checks.
        self.assertEqual(sum(call.args[0]=='value-298' for call in redactor.call_args_list),2)

if __name__=='__main__':unittest.main()
