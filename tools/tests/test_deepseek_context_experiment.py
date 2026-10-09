from tools import deepseek_context_experiment as module
import pathlib,tempfile,unittest

class Bindings(unittest.TestCase):
    def signatures(self,text):
        with tempfile.TemporaryDirectory() as directory:
            p=pathlib.Path(directory)/'log'
            p.write_text(text)
            return module.failure_signatures(p)

    def test_changed_failed_program_is_not_same_fault(self):
        left=self.signatures("help2man: can't get `--help' info from /build/repo/debian/wrappers/X\nmake: *** Error 2\n")
        right=self.signatures("help2man: can't get `--help' info from /build/repo/debian/wrappers/Y\nmake: *** Error 2\n")
        self.assertFalse(left & right)

    def test_source_root_changes_preserve_complete_error_identity(self):
        left=self.signatures("help2man: can't get `--help' info from /build/repo/debian/wrappers/X\nmake: *** Error 2\n")
        right=self.signatures("help2man: can't get `--help' info from /<<BUILDDIR>>/package/debian/wrappers/X\nmake: *** Error 2\n")
        self.assertEqual(left,{"help2man: can't get `--help' info from <SOURCE>/debian/wrappers/X"})
        self.assertEqual(left,right)

    def test_recovered_earlier_error_does_not_bind_final_failure(self):
        self.assertFalse(self.signatures("help2man: can't get `--help' info from /build/debian/X\n"+'success\n'*80+'make: *** Error 2\n'))

if __name__ == '__main__':
    unittest.main()
