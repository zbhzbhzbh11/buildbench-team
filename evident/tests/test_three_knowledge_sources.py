"""Verify that all three configured libraries reach the repair tool boundary."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server
from config_utils import PROJECT_ROOT, load_config
from tools.analysis_and_repair import historical_case as history


class ThreeKnowledgeSourcesTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for key in ('EVIDENT_HISTORY_MODE', 'EVIDENT_HISTORY_DATA_PATH',
                    'EVIDENT_HISTORY_METHODS', 'EVIDENT_HISTORY_EXCLUSIONS_PATH'):
            os.environ.pop(key, None)

    def test_default_history_returns_reviewed_build_evidence(self):
        results = server.history_case_tool('nothing provides libpython3_8-1_0 = 3.8.5')
        self.assertTrue(results)
        row = results[0]
        self.assertEqual(row['id'], 'obs-issue-10020-row-3')
        self.assertEqual(row['metadata'].get('input_kind'), 'reviewed_jsonl')
        self.assertEqual(row['metadata'].get('source_url'),
                         'https://github.com/openSUSE/open-build-service/issues/10020')
        self.assertFalse(row.get('current_repair_verified', True))

    def test_pr_merge_is_not_a_confirmed_method(self):
        row = server.history_case_tool('nothing provides libpython3_8-1_0 = 3.8.5')[0]
        self.assertEqual(row['solution'], '尚无已确认修复办法')
        self.assertEqual(row.get('methods'), [])
        self.assertTrue(row.get('candidate_methods'))

    def test_unknown_error_does_not_return_arbitrary_cases(self):
        self.assertEqual(server.history_case_tool('zzzzneverobservedtoken999'), [])

    def test_curated_tool_returns_scoped_method_and_missing_materials(self):
        tool = getattr(server, 'curated_case_tool', None)
        self.assertTrue(callable(tool), 'Curated library needs its own model-visible tool')
        row = tool('fail2ban _libexecdir tmpfiles.d fail2ban.conf')[0]
        self.assertEqual(row['id'], 'obs-issue-10186-row-21')
        self.assertTrue(row['metadata']['selected'])
        self.assertTrue(row['methods'][0]['scope'])
        self.assertTrue(row['methods'][0]['evidence'])
        self.assertTrue(row['missing_materials'])
        self.assertFalse(row['current_repair_verified'])

    def test_mcp_exposes_all_three_tools_to_the_model(self):
        names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
        self.assertTrue({'history_case_tool', 'curated_case_tool',
                         'arch_knowledge_search_tool'}.issubset(names))

    def test_missing_enriched_file_does_not_silently_use_old_csv(self):
        config = load_config()
        config['paths']['history_enriched'] = str(PROJECT_ROOT / 'missing-review.jsonl')
        with patch.object(history, 'load_config', return_value=config):
            with self.assertRaises(FileNotFoundError):
                server.history_case_tool('fail2ban')

    def test_curated_manifest_controls_selection(self):
        # The checked-in manifest is authoritative; flags alone must not define a library.
        tool = getattr(server, 'curated_case_tool', None)
        self.assertTrue(callable(tool))
        config = load_config()
        config['paths']['history_selection'] = str(PROJECT_ROOT / 'missing-selection.json')
        with patch.object(history, 'load_config', return_value=config):
            with self.assertRaises(FileNotFoundError):
                tool('fail2ban')

    def test_manifest_without_reviewed_selected_record_fails_closed(self):
        tool = getattr(server, 'curated_case_tool', None)
        self.assertTrue(callable(tool))
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / 'selection.json'
            manifest.write_text(json.dumps({'schema_version': 1,
                                            'cases': [{'issue_number': 99999999}]}), encoding='utf-8')
            config = load_config()
            config['paths']['history_selection'] = str(manifest)
            with patch.object(history, 'load_config', return_value=config):
                with self.assertRaises(ValueError):
                    tool('fail2ban')

    def test_control_switches_apply_to_curated_tool_too(self):
        tool = getattr(server, 'curated_case_tool', None)
        self.assertTrue(callable(tool))
        with patch.dict(os.environ, {'EVIDENT_HISTORY_MODE': 'off'}):
            self.assertEqual(tool('fail2ban'), [])
        with patch.dict(os.environ, {'EVIDENT_HISTORY_METHODS': 'hide'}):
            row = tool('fail2ban _libexecdir tmpfiles.d fail2ban.conf')[0]
            self.assertEqual(row['methods'], [])
            self.assertEqual(row['candidate_methods'], [])
            self.assertEqual(row['solution'], '尚无已确认修复办法')

    def test_advice_embedded_in_log_is_not_exposed_by_hidden_control(self):
        query = 'unresolvable preinstalls have choice libstdc++.so.6 groff-base'
        shown = server.history_case_tool(query)
        with patch.dict(os.environ, {'EVIDENT_HISTORY_METHODS': 'hide'}):
            hidden = server.history_case_tool(query)
        shown = next(row for row in shown if row['id'] == 'obs-issue-17065-row-648')
        hidden = next(row for row in hidden if row['id'] == 'obs-issue-17065-row-648')
        self.assertNotIn('Prefer: gcc-13.2.0-SLES-15', hidden['log_description'])
        self.assertNotIn('To fix it', json.dumps(hidden['log_evidence']))
        self.assertEqual(shown['log_description'], hidden['log_description'])
        self.assertEqual(shown['log_evidence'], hidden['log_evidence'])
        self.assertEqual(shown['similarity'], hidden['similarity'])


if __name__ == '__main__':
    unittest.main()
