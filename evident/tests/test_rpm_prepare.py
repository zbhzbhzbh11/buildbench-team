import unittest
from tools.validation.docker_build import _container_script
from tools.repair.rpm_prepare import prepare_view_manifest


class PrepareTests(unittest.TestCase):
    def test_prepare_script_uses_real_rpm_not_static_guess(self):
        s=_container_script('x.spec',None,'linux/riscv64',False,False,False,False,[],operation='prepare')
        self.assertIn('rpmbuild -bp',s)
        self.assertNotIn('rpmbuild -ba',s)
        self.assertIn('prepared.tar',s)

    def test_view_invalidated_by_candidate(self):
        r=prepare_view_manifest('a','viewhash','b')
        self.assertFalse(r['current'])
        self.assertFalse(r['editable'])
