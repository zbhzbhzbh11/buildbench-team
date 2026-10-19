import unittest
from src.failure_memory import FailureMemory, edit_key
from src.common import AgentError


def proposal(reason='first'):
    return {'action':'apply_edits','edits':[{'kind':'edit','path':'input/a.c',
        'old_text':'one','new_text':'two','expected_sha256':'a'*64,'reason':reason}]}


class MemoryTests(unittest.TestCase):
    def test_edit_identity_ignores_reason_and_batch_order(self):
        self.assertEqual(edit_key(proposal()), edit_key(proposal('new explanation')))

    def test_repeated_rejected_edit_needs_new_evidence(self):
        memory = FailureMemory()
        for _ in range(2):
            memory.observe(proposal(), {'ok':False,'error_code':'source_edit_range_unobserved','error':'range'})
        with self.assertRaisesRegex(AgentError,'repeated_rejected_edit'):
            memory.guard_edit(proposal('different words'))
        memory.observe({'action':'read_file'}, {'ok':True,'path':'input/a.c','sha256':'a'*64,'offset':0,'content':'one'})
        memory.guard_edit(proposal())

    def test_overlapping_or_empty_reads_are_not_new_progress(self):
        memory = FailureMemory()
        receipt = {'ok':True,'path':'input/a.c','sha256':'a'*64,'offset':0,'content':'abcd'}
        memory.observe({'action':'read_file'}, receipt)
        epoch = memory.snapshot()['evidence_epoch']
        memory.observe({'action':'read_file'}, {**receipt,'offset':1,'content':'bc'})
        memory.observe({'action':'read_file'}, {**receipt,'offset':4,'content':''})
        self.assertEqual(memory.snapshot()['evidence_epoch'], epoch)

    def test_reasoning_is_bounded_and_labelled_model_judgment(self):
        memory = FailureMemory()
        for i in range(30):
            memory.record({'hypothesis':f'h{i}','status':'suspected','question':'what owns the handle?', 'next_probe':'read ownership definition','evidence':[]})
        state = memory.snapshot()
        self.assertLessEqual(len(state['hypotheses']),12)
        self.assertFalse(state['root_cause_verified'])
        self.assertEqual(state['hypotheses'][-1]['hypothesis'],'h29')

    def test_unsupported_status_or_oversized_reasoning_is_rejected(self):
        memory = FailureMemory()
        for status,text in [('verified','x'),('suspected','x'*5000)]:
            with self.assertRaises(AgentError):
                memory.record({'hypothesis':text,'status':status,'question':'q','next_probe':'p','evidence':[]})

    def test_unrelated_read_cannot_reset_same_rejected_edit(self):
        memory=FailureMemory()
        for _ in range(2):memory.observe(proposal(),{'ok':False,'error':'unchanged'})
        memory.observe({'action':'read_file'},{'ok':True,'path':'input/unrelated.c','sha256':'b'*64,'offset':0,'content':'new'})
        with self.assertRaisesRegex(AgentError,'repeated_rejected_edit'):
            memory.guard_edit(proposal())

    def test_transient_tool_unavailability_does_not_poison_edit_identity(self):
        memory=FailureMemory()
        for _ in range(2):memory.observe(proposal(),{'ok':False,'error':'tool_unavailable'})
        memory.guard_edit(proposal())

    def test_fresh_log_window_is_progress_but_redisplaying_it_is_not(self):
        memory=FailureMemory()
        receipt={'ok':True,'text':'101: unexpected error\n102: caller detail\n'}
        memory.observe({'action':'read_log_window'},receipt)
        epoch=memory.snapshot()['evidence_epoch']
        self.assertEqual(epoch,1)
        memory.observe({'action':'read_log_window'},receipt)
        self.assertEqual(memory.snapshot()['evidence_epoch'],epoch)
