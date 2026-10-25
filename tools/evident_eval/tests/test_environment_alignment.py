import json
import pathlib
import tempfile
import unittest

from tools.evident_eval.environment_alignment import inventory_inputs, write_once


class Inventory(unittest.TestCase):
    def test_existing_evidence_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory)/'result.json'
            write_once(path, {'result': 1})
            with self.assertRaises(FileExistsError): write_once(path, {'result': 2})
            self.assertEqual(json.loads(path.read_text()), {'result': 1})

    def test_duplicate_selection_stops_before_case_processing(self):
        with self.assertRaisesRegex(ValueError, 'selection'):
            inventory_inputs({'case_count': 2, 'cases': [{'case_id': 'a'}, {'case_id': 'a'}]}, {})
