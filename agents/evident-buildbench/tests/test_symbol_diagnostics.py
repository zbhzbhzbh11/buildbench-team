import pathlib,tempfile,unittest
from src.debian_tools import log_excerpt


class SymbolDiagnostics(unittest.TestCase):
    def test_multiple_business_and_standard_library_differences_keep_exact_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            log=pathlib.Path(folder)/'build.log'
            log.write_text('dpkg-gensymbols: error: disappeared symbols; debian/libbpp-core4.symbols.amd64\n'
                           '+#MISSING: MatrixTools::mult@Base\n+#MISSING: RGBColor::operator<@Base\n'
                           '+#MISSING: std::vector<int>@Base\n')
            result=log_excerpt(log)['symbol_differences']
            self.assertEqual([x['line'] for x in result['entries']],[2,3,4])
            self.assertEqual(result['reference_files'],['debian/libbpp-core4.symbols.amd64'])
            self.assertEqual(result['total_matches'],3);self.assertTrue(result['complete'])

    def test_long_difference_has_next_read_and_does_not_claim_complete(self):
        with tempfile.TemporaryDirectory() as folder:
            log=pathlib.Path(folder)/'build.log'
            log.write_text('dpkg-gensymbols: error: differences\n'+''.join('+#MISSING: symbol_%d@Base\n'%i for i in range(90)))
            first=log_excerpt(log)['symbol_differences']
            self.assertEqual(first['total_matches'],90);self.assertEqual(len(first['entries']),80)
            self.assertFalse(first['complete']);self.assertTrue(first['truncated'])
            self.assertEqual(first['next_read']['start'],82)
            second=log_excerpt(log,**first['next_read'])['symbol_differences']
            self.assertEqual(second['entries'][0]['line'],82)
            self.assertEqual(second['entries'][-1]['line'],91)
            self.assertIsNone(second['next_read'])

    def test_unknown_diff_syntax_retains_log_entrypoint_without_completeness_claim(self):
        with tempfile.TemporaryDirectory() as folder:
            log=pathlib.Path(folder)/'build.log';log.write_text('dpkg-gensymbols: error: unfamiliar output\n')
            result=log_excerpt(log)
            self.assertEqual(result['path'],str(log));self.assertFalse(result['symbol_differences']['complete'])
            self.assertIn('1: dpkg-gensymbols',result['excerpt'])
