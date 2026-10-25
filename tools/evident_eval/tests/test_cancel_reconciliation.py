"""Actual cancellation control must never become an ordinary repair failure."""
import dataclasses,tempfile,unittest,time
from pathlib import Path
from tools.evident_eval.tests import test_build_outcome_channel as fixtures


@dataclasses.dataclass(frozen=True)
class Result:
    exit_code: int|None
    infrastructure_error: str|None=None
    timed_out: bool=False


class CancellationReconciliation(unittest.TestCase):
    def test_cancel_known_wait_and_prelaunch_unknown_remain_control_stops(self):
        helper=fixtures.OutcomeContract();api=helper.api()
        for prelaunch in (False,True):
            with self.subTest(prelaunch=prelaunch),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);marker=root/'started'
                observed=[]
                def cancel():
                    if prelaunch:return True
                    if marker.exists() and not observed:observed.append(time.monotonic())
                    return bool(observed and time.monotonic()-observed[0]>.5)
                fact=helper.run_target(root,'import pathlib,time;pathlib.Path('+repr(str(marker))+').write_text("once");time.sleep(30)',
                    cancel=cancel)
                self.assertEqual(fact['control_state'],'cancelled')
                self.assertEqual(fact['result_known'],not prelaunch)
                result=api.reconcile_build_result(Result(7),fact)
                self.assertEqual(result.infrastructure_error,'target_cancelled')
                self.assertFalse(result.timed_out)
                self.assertEqual(result.exit_code,-fact['signal'] if fact['result_known'] else None)

    def test_normal_failure_and_conflict_keep_their_existing_meanings(self):
        helper=fixtures.OutcomeContract();api=helper.api()
        with tempfile.TemporaryDirectory() as tmp:
            fact=helper.run_target(Path(tmp),'raise SystemExit(7)')
            self.assertEqual(api.reconcile_build_result(Result(7),fact),Result(7))
            conflict={**fact,'result_known':False,'resolution_status':'outcome_conflict','control_state':'cancelled'}
            self.assertEqual(api.reconcile_build_result(Result(7),conflict).infrastructure_error,'outcome_conflict')
