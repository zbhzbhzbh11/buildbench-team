import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools.evident_eval.website_r1_inputs import prepare_log


class StreamingLogDelivery(unittest.TestCase):
    def test_original_copy_and_recheck_never_read_whole_file(self):
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/'original';destination=Path(d)/'input.log'
            raw=b'hello\nerror: preserved\n'*20000;source.write_bytes(raw)
            with patch.object(Path,'read_bytes',side_effect=AssertionError('whole log allocation')):
                first=prepare_log(source,destination,threshold=len(raw))
                again=prepare_log(source,destination,threshold=len(raw))
            self.assertEqual(first,again)
            self.assertEqual(destination.read_bytes(),raw)
            self.assertEqual(first['Agent_input']['sha256'],hashlib.sha256(raw).hexdigest())
            self.assertFalse(first['excerpted'])

    def test_changed_destination_is_rejected_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/'original';destination=Path(d)/'input.log'
            source.write_bytes(b'good\n');destination.write_bytes(b'bad!\n')
            with self.assertRaisesRegex(ValueError,'prepared_log_changed'):
                prepare_log(source,destination,threshold=100)
            self.assertEqual(destination.read_bytes(),b'bad!\n')
