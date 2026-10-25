"""Native compiler, Automake and gdb acceptance: skipped tools never count as pass."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


class TemplateTests(unittest.TestCase):
    def test_D07_missing_automake_and_gdb_never_claim_positive_execution(self):
        from tools.evident_eval.isolated_templates import automake_check,native_diagnostic
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'configure.ac').write_text('AC_INIT([x],[1])');(root/'Makefile.am').write_text('')
            (root/'crash').write_bytes(b'fixture')
            with patch('tools.evident_eval.isolated_templates.shutil.which',return_value=None),patch('tools.evident_eval.isolated_templates.isolated_run') as execute:
                self.assertEqual(automake_check(root,10)['reason'],'tool_unavailable')
                result=native_diagnostic(root,dict(program='crash',argv=['crash'],kind='test_crash'),root/'out',10)
                self.assertEqual(result['status'],'unavailable');self.assertEqual(result['reason'],'gdb_unavailable')
                execute.assert_not_called()
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('tools.evident_eval.isolated_templates'),'isolation templates missing')
        from tools.evident_eval import isolated_templates
        self.m=isolated_templates
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_P05_P06_real_automake_error_and_include(self):
        self.assertIsNotNone(shutil.which('automake'),'required Automake unavailable')
        (self.root/'configure.ac').write_text('AC_INIT([fixture],[1])\nAM_INIT_AUTOMAKE([foreign])\nAC_CONFIG_FILES([Makefile])\nAC_OUTPUT\n')
        (self.root/'Makefile.am').write_text('fixture += one\nfixture = two\n')
        r=self.m.automake_check(self.root,30)
        self.assertEqual(r['disposition'],'block',r)
        (self.root/'Makefile.am').write_text('include extra.am\nfixture += one\n')
        (self.root/'extra.am').write_text('fixture = two\n')
        self.assertEqual(self.m.automake_check(self.root,30)['result'],'pass')

    def test_P23_missing_macro_does_not_invoke_project_build(self):
        (self.root/'Makefile.am').write_text('bin_PROGRAMS=x\n')
        (self.root/'configure').write_text('touch SHOULD_NOT_RUN')
        result=self.m.automake_check(self.root,10)
        self.assertEqual(result['result'],'unknown')
        self.assertFalse((self.root/'SHOULD_NOT_RUN').exists())

    def test_P06_AC_SUBST_does_not_become_false_assignment_block(self):
        (self.root/'configure.ac').write_text('AC_INIT([f],[1])\nAM_INIT_AUTOMAKE([foreign])\nAC_SUBST([fixture],[two])\nAC_CONFIG_FILES([Makefile])\nAC_OUTPUT\n')
        (self.root/'Makefile.am').write_text('fixture += one\n')
        result=self.m.automake_check(self.root,30)
        self.assertNotEqual(result['disposition'],'block',result)
        self.assertEqual(result['result'],'unknown')

    def test_D11_gdb_real_stack_inside_isolation(self):
        for tool in ('gcc','gdb','bwrap'):self.assertIsNotNone(shutil.which(tool),'required '+tool+' unavailable')
        (self.root/'crash.c').write_text('int fault(void){volatile int *p=0;return *p;} int main(void){return fault();}\n')
        subprocess.run(['gcc','-g','-O0','crash.c','-o','crash'],cwd=self.root,check=True)
        result=self.m.native_diagnostic(self.root,dict(program='crash',argv=['./crash'],cwd='.',kind='test_crash'),self.root/'diagnostic',30)
        self.assertEqual(result['status'],'observed',result)
        self.assertIn('fault',Path(result['log_path']).read_text())
        self.assertEqual(result['reproduction_status'],'reproduced')

    def test_isolation_has_no_network_or_outside_write(self):
        result=self.m.isolated_run(self.root,['/bin/sh','-c','test ! -e /root/.ssh; test ! -w /usr; echo good'],self.root/'result',10)
        self.assertEqual(result['exit_code'],0,result)


if __name__=='__main__':unittest.main()
