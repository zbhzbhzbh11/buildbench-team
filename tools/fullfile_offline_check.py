"""Run all applicable contracts with network/build subprocesses disabled.

The excluded tests are integration contracts which actually construct Debian
packages. Their historical code is preserved; this command never runs them.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import unittest
import urllib.request
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
BUILD_TESTS = {
    'test_source_check_roundtrips_upstream_full_file_change',
    'test_source_check_uses_dsc_format_when_native_format_file_is_omitted',
    'test_record_build_requires_matching_artifact_and_preserves_agent_status',
    'test_real_dsc_is_unpacked_in_isolated_workspace',
    'test_symlink_case_bundle_rebuilds_complete_source_package',
    'test_report_verifies_complete_build_evidence_and_exports_consistent_rows',
    'test_success_without_matching_changes_artifact_is_unverified',
    'test_success_without_clean_replay_is_unverified',
    'test_success_with_replay_for_different_paths_is_unverified',
}
POSIX_TESTS = {'test_replay_preserves_symlinks_modes_and_file_without_final_newline',
               'test_replay_rejects_file_mode_changes', 'test_replay_ignores_nonsemantic_permission_bits_from_umask',
               'test_scoped_umask_applies_during_extraction_and_restores_caller'}


def flat(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flat(item)
        else:
            yield item


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', type=Path)
    args = parser.parse_args(argv)
    sys.path.insert(0, str(REPO))
    os.chdir(REPO)
    suite = unittest.defaultTestLoader.discover(str(REPO / 'tools/tests'))
    selected, excluded = [], []
    for test in flat(suite):
        name = test.id().rsplit('.', 1)[-1]
        reason = 'requires_debian_package_construction_or_unpacking' if name in BUILD_TESTS else (
                 'requires_posix_permissions_or_symlinks' if os.name != 'posix' and name in POSIX_TESTS else None)
        if reason:
            excluded.append({'test': test.id(), 'reason': reason})
        else:
            selected.append(test)
    def deny(*_args, **_kwargs):
        raise RuntimeError('offline_network_disabled')
    original_popen = subprocess.Popen
    def popen(command, *positional, **kwargs):
        # Only offline git patch replay and a Windows temporary-directory junction are used by contracts.
        if not isinstance(command, (list, tuple)) or not command:
            raise RuntimeError('offline_subprocess_disabled')
        executable = Path(str(command[0])).name.lower()
        allowed = (executable in ('git', 'git.exe') and ('apply' in command or ('diff' in command and '--no-index' in command))) or (
            executable in ('cmd', 'cmd.exe') and any(str(x).lower() == 'mklink' for x in command))
        if not allowed:
            raise RuntimeError('offline_subprocess_disabled:' + executable)
        return original_popen(command, *positional, **kwargs)
    with patch('socket.create_connection', deny), patch.object(socket.socket, 'connect', deny), \
         patch('urllib.request.urlopen', deny), patch.object(urllib.request.OpenerDirector, 'open', deny), \
         patch('subprocess.Popen', popen):
        result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(selected))
    summary = {'method_id': 'paper-fullfile-reliability.2', 'offline_only': True,
               'network_enabled': False, 'package_builds_enabled': False, 'platform': sys.platform,
               'run': result.testsRun, 'failures': len(result.failures), 'errors': len(result.errors),
               'skipped': [{'test': t.id(), 'reason': reason} for t, reason in result.skipped],
               'excluded': excluded, 'passed': result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped)}
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
