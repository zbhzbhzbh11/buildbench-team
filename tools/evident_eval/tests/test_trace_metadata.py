"""Finite metadata retains useful numbers without retaining syscall bodies."""
import dataclasses
import json
import unittest

from tools.evident_eval.trace_capture import parse_record,TraceSession
from tools.evident_eval.failure_index import ContextStore,record_process_event


class TraceMetadataTests(unittest.TestCase):
    def test_file_metadata_has_numeric_return_errno_and_no_path_or_body(self):
        event=parse_record(b'26 openat(AT_FDCWD, "/CANARY-secret", O_RDONLY) = -1 ENOSYS (CANARY-message)',1)
        self.assertEqual(event.kind,'syscall')
        self.assertEqual(event.data,dict(name='openat',return_value=-1,errno='ENOSYS',fd_operands=[None],
                                         unknown_fields=['fd_operand_0']))
        self.assertNotIn('CANARY',json.dumps(dataclasses.asdict(event)))

    def test_fd_metadata_and_unknown_returns_are_explicit(self):
        event=parse_record(b'26 dup2(3, 9) = 9',1)
        self.assertEqual(event.data,dict(name='dup2',return_value=9,errno=None,fd_operands=[3,9],unknown_fields=[]))
        event=parse_record(b'26 mmap(NULL, 4096, PROT_READ, MAP_PRIVATE, -1, 0) = 0x7f010000',2)
        self.assertEqual(event.data['return_value'],0x7f010000)
        event=parse_record(b'26 fcntl(3, F_GETFD) = ? CANARY',3)
        self.assertIsNone(event.data['return_value'])
        self.assertIn('return_value',event.data['unknown_fields'])

    def test_metadata_does_not_invent_process_context_or_hide_sequence(self):
        state=ContextStore('metadata')
        event=parse_record(b'26 close(3) = 0',1)
        self.assertEqual(event.kind,'syscall')
        record_process_event(event,state)
        self.assertEqual(state.snapshot()['contexts'],{})
        self.assertEqual(state.last_sequence,1)

    def test_unrecognized_syscall_and_partial_records_remain_explicit(self):
        event=parse_record(b'26 imaginary_call("CANARY") = 0',1)
        self.assertEqual(event.kind,'ignored')
        self.assertNotIn('CANARY',json.dumps(dataclasses.asdict(event)))
        event=parse_record(b'26 openat(3, "CANARY" <unfinished ...>',2)
        self.assertEqual(event.kind,'gap')
        self.assertEqual(event.data['reason'],'unfinished_record')

    def test_enosys_remains_critical_when_detail_is_unavailable(self):
        session=TraceSession('enosys')
        self.addCleanup(session.close)
        session._accept_event(parse_record(b'26 openat(3, "CANARY", 0) = -1 ENOSYS (unknown)',1),70)
        capture=session.snapshot()['capture']
        self.assertEqual(capture.get('enosys_records'),1)
        self.assertEqual(capture.get('enosys_calls'),['openat'])

    def test_unknown_syscall_name_cannot_hide_enosys_or_echo_body(self):
        event=parse_record(b'26 imaginary_call("CANARY") = -1 ENOSYS (CANARY)',1)
        self.assertEqual(event.data.get('errno'),'ENOSYS')
        self.assertIsNone(event.data.get('name'))
        self.assertIn('name',event.data.get('unknown_fields',[]))
        self.assertNotIn('CANARY',json.dumps(dataclasses.asdict(event)))
