"""Run the relevant stdlib-only suite with real sockets/subprocesses blocked."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TEMP = ROOT / '.offline-temp'
TEMP.mkdir(exist_ok=True)
os.environ['TEMP'] = os.environ['TMP'] = str(TEMP)
tempfile.tempdir = str(TEMP)
sys.path.insert(0, str(ROOT / 'agent'))


def offline_only(event, args):
    if event in {'socket.connect', 'socket.connect_ex', 'socket.getaddrinfo',
                 'subprocess.Popen', 'os.system'}:
        raise AssertionError('offline checks prohibit network and subprocess execution: ' + event)


sys.addaudithook(offline_only)
MODULES = [
    'test_decision_evidence_selection', 'test_decision_selection_config',
    'test_decision_selection_controller', 'test_decision_selection_boundaries',
    'test_decision_selection_development_cli',
    'test_058_context', 'test_060_hypotheses', 'test_060_projection_allocation',
    'test_060_projection_boundaries', 'test_060_edit_reason_retention',
    'test_060_analysis_cache', 'test_060_paged_findings', 'test_060_paged_findings_boundaries',
    'test_060_candidate_projection', 'test_060_patch_rationales',
    'test_059_evidence_planning', 'test_inquiry_controller', 'test_inquiry_state',
    'test_source_tools', 'test_policy_guard', 'test_hosted_delivery', 'test_repair_profile',
]
if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromNames(['src.tests.' + name for name in MODULES])
    # This bounded run does not exercise preexisting process-death/junction/OS
    # discovery subprocess tests. Keep the prohibition active rather than launch
    # any child from a controller test accidentally. These are explicit skips,
    # not passing source-transaction or platform checks.
    subprocess_tests={
        'test_group_process_death_recovers_original_file',
        'test_inert_git_marker_is_preserved_hashed_and_protected_through_import_replay',
        'test_process_death_inside_write_removes_only_journaled_temporary',
        'test_process_death_journal_recovers_on_restart',
        'test_recovery_refuses_changed_symlink_and_can_retry',
        'test_windows_junction_read_and_creation_are_rejected',
    }
    from src.tests.test_source_tools import SourceToolTests
    for name in subprocess_tests:
        setattr(SourceToolTests,name,unittest.skip('bounded offline run prohibits subprocess; existing subprocess/platform coverage not rerun')(
            getattr(SourceToolTests,name)))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
