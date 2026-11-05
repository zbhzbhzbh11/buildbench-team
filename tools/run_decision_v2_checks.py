"""Bounded offline regression run. Never starts real model or child processes."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
TEMP=ROOT.parent/'evidence-decision-v2-test-temp'
TEMP.mkdir(exist_ok=True)
os.environ['TEMP']=os.environ['TMP']=tempfile.tempdir=str(TEMP)
sys.path.insert(0,str(ROOT/'agent'))


def offline_only(event,args):
    if event in {'socket.connect','socket.connect_ex','socket.getaddrinfo','subprocess.Popen','os.system'}:
        raise AssertionError('offline checks prohibit network and subprocess execution: '+event)


sys.addaudithook(offline_only)
MODULES=[
    'test_decision_v2_focus','test_decision_v2_projection','test_decision_v2_controller',
    'test_decision_evidence_selection','test_decision_selection_config',
    'test_decision_selection_controller','test_decision_selection_boundaries','test_decision_selection_development_cli',
    'test_058_context','test_060_hypotheses','test_060_projection_allocation','test_060_projection_boundaries',
    'test_060_edit_reason_retention','test_060_analysis_cache','test_060_paged_findings',
    'test_060_paged_findings_boundaries','test_060_candidate_projection','test_060_patch_rationales',
    'test_059_evidence_planning','test_inquiry_controller','test_inquiry_state','test_source_tools',
    'test_policy_guard','test_hosted_delivery','test_repair_profile']

if __name__=='__main__':
    # Prompt-file migration is a separate task and may still be uncommitted in
    # a shared checkout. Verify it when present without depending on its files.
    if (ROOT/'agent/src/tests/test_prompt_externalization.py').is_file():
        MODULES.append('test_prompt_externalization')
    suite=unittest.defaultTestLoader.loadTestsFromNames(['src.tests.'+name for name in MODULES])
    from src.tests.test_source_tools import SourceToolTests
    for name in ('test_group_process_death_recovers_original_file',
        'test_inert_git_marker_is_preserved_hashed_and_protected_through_import_replay',
        'test_process_death_inside_write_removes_only_journaled_temporary',
        'test_process_death_journal_recovers_on_restart','test_recovery_refuses_changed_symlink_and_can_retry',
        'test_windows_junction_read_and_creation_are_rejected'):
        setattr(SourceToolTests,name,unittest.skip('bounded offline run prohibits subprocess; existing platform/process coverage not rerun')(
            getattr(SourceToolTests,name)))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
