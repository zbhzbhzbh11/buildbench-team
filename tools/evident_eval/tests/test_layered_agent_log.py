"""K10: the actual Agent reads and cites existing errors without a diagnosis."""
import hashlib,json,sys,unittest
from pathlib import Path
from unittest.mock import Mock


class AgentExistingLog(unittest.TestCase):
    def test_K10_existing_exact_error_has_immutable_reference_without_execution(self):
        source=Path(__file__).resolve().parents[3]
        for path in (source/'agents/evident-buildbench',source/'agents/evident-buildbench/tests'):
            sys.path.insert(0,str(path));self.addCleanup(sys.path.remove,str(path))
        from test_managed_v2 import ManagedV2
        from src.controller import AutoRepairClient
        fixture=ManagedV2();fixture.setUp();self.addCleanup(fixture.doCleanups)
        raw=b'compile widget.c\nwidget.c:17:3: error: missing member precise_field\n'
        fixture.ctx.log.write_bytes(raw)
        backend=fixture.backend([]);backend.request_diagnostic=Mock(side_effect=AssertionError('no new evidence required'))
        client=AutoRepairClient(fixture.ctx,fixture.model({}),feedback_backend=backend,time_budget=fixture.budget)
        result=client.dispatch('read_log',json.dumps(dict(start=2,end=2)))
        self.assertIn('widget.c:17:3: error: missing member precise_field',result['excerpt'])
        reference=client.state.investigation.reference(result['evidence_id'])
        self.assertEqual(reference['role'],'build_log');self.assertEqual(reference['sha256'],hashlib.sha256(raw).hexdigest())
        self.assertEqual(Path(reference['path']).read_bytes(),raw)
        backend.request_diagnostic.assert_not_called();self.assertEqual(fixture.requests,[]);self.assertEqual(fixture.calls,[])
