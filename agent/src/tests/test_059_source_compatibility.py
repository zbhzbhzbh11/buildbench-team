"""Original source identity must not be confused with model access rights."""
import json
import unittest
from src.common import AgentError
from src.case_loader import Workspace
from src.source_tools import SourceTools
from src.tests import test_direct_controller as fixture


class SourceCompatibilityTests(unittest.TestCase):
    setUp = fixture.DirectTests.setUp
    run_script = fixture.DirectTests.run_script
    edit = fixture.DirectTests.edit

    def test_environment_description_is_normal_source_not_a_secret_prefix(self):
        description = self.file.parent / '.environmentLinux.yaml'
        description.write_text('name: portable-library\n', encoding='utf-8')
        report, _, _ = self.run_script([
            {'action':'read_file','path':'input/.environmentLinux.yaml'},
            {'action':'read_file','path':'input/value.c'}, self.edit(), {'action':'finish'}], direct_delivery=True)
        self.assertTrue(report['tool_results'][0]['ok'])
        self.assertEqual(self.file.read_bytes(), b'int value = 2;\n')

    def test_protected_original_is_preserved_but_never_read_searched_or_edited(self):
        private = self.file.parent / '.env.production'
        private.write_bytes(b'TOKEN=synthetic-do-not-transmit\n')
        report, _, _ = self.run_script([
            {'action':'read_file','path':'input/.env.production'},
            {'action':'search_text','query':'TOKEN='},
            {'action':'read_file','path':'input/value.c'}, self.edit(), {'action':'finish'}], direct_delivery=True)
        self.assertFalse(report['tool_results'][0]['ok'])
        self.assertNotIn('synthetic-do-not-transmit', json.dumps(report))
        self.assertEqual(report['candidate']['modified_paths'], ['input/value.c'])
        tools = SourceTools(Workspace.load(self.root, development=False), self.root/'output/runtime/source-state')
        replay = self.root/'replayed'
        tools.store.replay(replay)
        self.assertEqual((replay/'input/.env.production').read_bytes(), private.read_bytes())
        with self.assertRaises(AgentError):
            tools.apply_edits([{'kind':'edit','path':'input/.env.production','old_text':'TOKEN',
                                'new_text':'CHANGED','reason':'Disallowed secret edit'}])

    def test_external_mutation_of_opaque_original_is_rejected_before_diff(self):
        private = self.file.parent/'.env'
        private.write_text('SECRET=before\n')
        tools = SourceTools(Workspace.load(self.root, development=False), self.root/'output/state')
        private.write_text('SECRET=changed\n')
        with self.assertRaises(AgentError):
            tools.candidate()

    def test_nested_env_directory_is_preserved_without_model_access(self):
        private = self.file.parent/'.env'
        private.mkdir()
        (private/'settings').write_text('synthetic-private\n')
        tools = SourceTools(Workspace.load(self.root, development=False), self.root/'output/state')
        self.assertIn('input/.env/settings', tools.store.baseline)
        with self.assertRaises(AgentError):
            tools.read_file('input/.env/settings')
        tools.store.replay(self.root/'replayed')
        self.assertEqual((self.root/'replayed/input/.env/settings').read_text(), 'synthetic-private\n')

    def test_protected_secret_names_remain_denied(self):
        from src.policy_guard import relative_path
        for name in ('.env','.env.production','.env.local','.envrc','.env-backup','.ssh/id_rsa','.git/config'):
            with self.subTest(name=name), self.assertRaises(AgentError):
                relative_path('input/'+name)


class LogSchemaTests(unittest.TestCase):
    def test_invalid_windows_are_rejected_by_the_advertised_runtime_schema(self):
        from src.providers import Provider
        from src.direct_controller import specs
        p = Provider('https://api.deepseek.com', 'synthetic', 'synthetic', provider_id='deepseek',
                     protocol='responses', mode='native', parameters={}, tool_specs=specs())
        for args in ({'start':0},{'start':1,'count':101},{'start':1,'count':0}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                p.validate_action('read_log_window', args)
        self.assertEqual(p.validate_action('read_log_window', {'start':1,'count':100})['count'], 100)
