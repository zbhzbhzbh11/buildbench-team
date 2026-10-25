"""Capacity admission is a free host/guest metadata check, never a build."""
import importlib
import importlib.util
import unittest
from tools.evident_eval import vm_worker as worker


class PilotResources(unittest.TestCase):
    def test_host_insufficient_disk_or_memory_stops_before_execution(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.vm_resources'))
        m=importlib.import_module('tools.evident_eval.vm_resources')
        enough=dict(d_free_bytes=21*2**30,physical_available_bytes=5*2**30)
        self.assertEqual(m.host_check(enough),enough)
        for key in enough:
            bad=dict(enough);bad[key]=1
            with self.assertRaisesRegex(ValueError,'resource_insufficient'):m.host_check(bad)

    def test_guest_insufficient_disk_or_memory_stops_before_execution(self):
        self.assertTrue(hasattr(worker,'check_guest_resources'))
        enough=dict(free_bytes=16*2**30,mem_available_bytes=3*2**30)
        self.assertEqual(worker.check_guest_resources(enough),enough)
        for key in enough:
            bad=dict(enough);bad[key]=1
            with self.assertRaisesRegex(worker.Refused,'resource_insufficient'):worker.check_guest_resources(bad)


if __name__=='__main__':unittest.main()
