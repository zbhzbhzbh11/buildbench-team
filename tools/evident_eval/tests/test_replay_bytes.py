import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tools.evident_eval.source import clean_replay, save


class ReplayBytesTests(unittest.TestCase):
    def test_reports_use_utf8_on_every_host(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'report.json'
            save(p,{'path':'架构迁移验证'})
            import json
            self.assertEqual(json.loads(p.read_text(encoding='utf-8'))['path'],'架构迁移验证')

    def test_user_autocrlf_configuration_cannot_change_candidate_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); original=root/'original-source'; original.mkdir()
            (original/'file.c').write_bytes(b'int x = 1;\n')
            shutil.copytree(original,root/'work/repo')
            (root/'work/repo/file.c').write_bytes(b'int x = 2;\n')
            with patch.dict(os.environ, {'GIT_CONFIG_COUNT':'1',
                    'GIT_CONFIG_KEY_0':'core.autocrlf','GIT_CONFIG_VALUE_0':'true'}):
                try:
                    result=clean_replay(root,root/'audit')
                except ValueError as exc:
                    self.fail('Git changed candidate bytes: '+str(exc))
            self.assertTrue(result['verified'])
            self.assertEqual((root/'audit/replay/file.c').read_bytes(),b'int x = 2;\n')

