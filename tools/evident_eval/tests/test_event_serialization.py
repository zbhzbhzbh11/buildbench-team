"""Fixed event projection must match old bytes and exclude transient secrets."""
from dataclasses import asdict,fields
import unittest

from tools.evident_eval import trace_capture
from tools.evident_eval.failure_index import encoded,ContextStore,record_process_event,ProcessEvent


class EventSerializationTests(unittest.TestCase):
    def test_fixed_fields_match_old_bytes_for_critical_and_metadata_events(self):
        self.assertTrue(hasattr(trace_capture,'event_fields'),'fixed event projection absent')
        records=[b'10 execve("/bin/ld", ["ld", "--token", "CANARY", "CANARY"], []) = 0',
                 b'10 close(3) = -1 ENOSYS (CANARY)',b'10 chdir("/tmp") = 0',
                 b'10 +++ killed by SIGSEGV +++',b'10 nonsense CANARY']
        state=ContextStore('serialization')
        for sequence,raw in enumerate(records,1):
            event=trace_capture.parse_record(raw,sequence)
            event.unlisted='CANARY-private-attribute'
            before=encoded(asdict(event))
            record_process_event(event,state)
            projected=encoded(trace_capture.event_fields(event))
            self.assertEqual(projected,before)
            self.assertNotIn(b'CANARY',projected)
            self.assertNotIn(b'_known_secrets',projected)
            self.assertNotIn(b'CANARY-private-attribute',projected)
            self.assertEqual(set(trace_capture.event_fields(event)),{field.name for field in fields(ProcessEvent)})

    def test_encoded_payload_is_independent_of_later_event_mutation(self):
        self.assertTrue(hasattr(trace_capture,'event_fields'),'fixed event projection absent')
        event=trace_capture.parse_record(b'10 close(3) = 0',1)
        data=encoded(trace_capture.event_fields(event))
        event.data['name']='changed'
        self.assertNotIn(b'changed',data)

    def test_nested_allowed_values_match_exact_old_encoding(self):
        self.assertTrue(hasattr(trace_capture,'event_fields'),'fixed event projection absent')
        event=ProcessEvent(1,5,'syscall',data={'nested':[{'value':None,'number':7},['ok']]})
        self.assertEqual(encoded(trace_capture.event_fields(event)),encoded(asdict(event)))
