import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from scripts import run_local_batch


class ModelConfigTests(unittest.TestCase):
    def test_repair_cli_loads_local_env_before_credential_check(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text(
                "OPENAI_API_KEY=test-key\nLLM_MODEL=gpt-5.6-luna\n", encoding="utf-8"
            )
            report = {"summary": {"environment_error": 0}, "eligible_packages": []}
            arguments = ["run_local_batch.py", "--root", str(root), "--package", "sample",
                         "--output-dir", str(root / "out"), "--repair"]
            with patch.dict(os.environ, {}, clear=True), \
                 patch.object(run_local_batch, "PROJECT_ROOT", root), \
                 patch.object(run_local_batch, "run_local_batch", return_value=report), \
                 patch.object(run_local_batch, "run_repair_batch", new_callable=AsyncMock, return_value=report), \
                 patch("sys.argv", arguments):
                self.assertEqual(run_local_batch.main(), 0)
                self.assertEqual(os.environ["LLM_MODEL"], "gpt-5.6-luna")
                self.assertEqual(os.environ["OPENAI_API_KEY"], "test-key")


if __name__ == "__main__":
    unittest.main()
