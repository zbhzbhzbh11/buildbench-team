import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class HostToolsTests(unittest.TestCase):
    def test_docker_tool_bridge_maps_only_permitted_workspace(self):
        try:
            from tools.evident_eval.host_tools import tool_command
        except ImportError:
            self.fail('Docker Debian tool bridge is missing')
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); source = root / 'input/demo.dsc'
            with patch.dict('os.environ', {'EVIDENT_HOST_TOOLS_IMAGE': 'sha256:'+'2'*64}), \
                 patch('tools.evident_eval.host_tools.shutil.which', return_value=None):
                command = tool_command(['dpkg-source', '-x', str(source), str(root/'repo')], root)
            self.assertIn('/host/input/demo.dsc', command)
            self.assertIn('/host/repo', command)
            self.assertIn('--network', command)
            self.assertEqual(command[command.index('--network')+1], 'none')
            self.assertIn(str(root)+':/host:rw', command)
            self.assertEqual(command[command.index('--entrypoint')+1], 'python3')
            self.assertIn('TemporaryDirectory',command[command.index('-c')+1])

