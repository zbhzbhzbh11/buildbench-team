import hashlib
import json
import pathlib
import random
import tempfile
import unittest
from unittest.mock import patch
from src import debian_tools as tools


def fixtures():
    yield b''
    yield b'\n\r\n\r\x0b\x0c\x1c\x1d\x1e\xc2\x85\xe2\x80\xa8\xe2\x80\xa9'
    yield b'error: x\r\nnormal\rfinal\xff\xc3'
    yield ('error: '+('x'*20000)+'END\r\nnext').encode()
    rng=random.Random(1649)
    endings=['\n','\r\n','\r','\v','\f','\x1c','\x1d','\x1e','\x85','\u2028','\u2029']
    for sample in range(24):
        rows=[]
        for i in range(100+sample*17):
            text=rng.choice(['ordinary '+str(i),'error: compiler','CMake Error at X:12',
                             'ValueError: target','warning: example','中文输出','FAILED: test',''])
            rows.append(text+rng.choice(endings))
        yield ''.join(rows).encode()+b'tail'


class StreamingLog(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=pathlib.Path(self.tmp.name)/'build.log'

    def test_summary_matches_frozen_015_outputs(self):
        expected=json.loads((pathlib.Path(__file__).parent/'fixtures/log-summary-015.json').read_text())
        for raw,want in zip(fixtures(),expected,strict=True):
            self.path.write_bytes(raw)
            result=tools.log_excerpt(self.path);result['path']='<log>'
            actual=hashlib.sha256(json.dumps(result,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            self.assertEqual(actual,want)

    def test_no_whole_file_read_for_summary_or_exact_range(self):
        self.path.write_bytes(b'ordinary\n'*10000+b'error: actual\n')
        with patch.object(pathlib.Path,'read_bytes',side_effect=AssertionError('whole log allocation')):
            summary=tools.log_excerpt(self.path)
            exact=tools.log_excerpt(self.path,start=10001,end=10001)
        self.assertIn('10001: error: actual',summary['excerpt'])
        self.assertEqual(exact['excerpt'],'10001: error: actual')

    def test_all_splitlines_boundaries_and_invalid_utf8_match_original(self):
        for raw in fixtures():
            self.path.write_bytes(raw);lines=raw.decode('utf8',errors='replace').splitlines()
            if not lines:continue
            with patch.object(tools,'LOG_READ_CHUNK',7,create=True):
                value=tools.log_excerpt(self.path,start=1,end=len(lines))
            self.assertEqual(value['excerpt'],'\n'.join(f'{i+1}: {line}' for i,line in enumerate(lines)))
            self.assertEqual(value['sha256'],hashlib.sha256(raw).hexdigest())
            self.assertEqual(value['total_lines'],len(lines))

    def test_original_range_checks(self):
        self.path.write_bytes(b'a\nb\n')
        for a,b in [(0,1),(1,3),(2,1),(True,1),(1,None)]:
            with self.assertRaisesRegex(ValueError,'invalid_log_range'):
                tools.log_excerpt(self.path,start=a,end=b)

    def test_large_repeated_failures_keep_early_and_late_anchors(self):
        raw=b'error: start\n'+b'error: middle\n'*20000+b'CMake Error: last\n'
        self.path.write_bytes(raw);value=tools.log_excerpt(self.path)
        self.assertEqual(value['failure_candidates'],20002)
        self.assertIn('1: error: start',value['excerpt'])
        self.assertIn('20002: CMake Error: last',value['excerpt'])
        self.assertLessEqual(len(json.dumps(value,ensure_ascii=False)),16000)

    def test_oversized_single_line_rejected_explicitly(self):
        self.path.write_bytes(b'a'*100+b'\n')
        with patch.object(tools,'LOG_MAX_LINE_CHARS',64,create=True):
            with self.assertRaisesRegex(ValueError,'log_line_too_long'):
                tools.log_excerpt(self.path)

    def test_exact_range_response_cap_is_not_silent_truncation(self):
        self.path.write_bytes(b'x'*50+b'\n'+b'y'*50+b'\n')
        with patch.object(tools,'LOG_EXACT_CHARS',64,create=True):
            with self.assertRaisesRegex(ValueError,'log_range_too_large'):
                tools.log_excerpt(self.path,start=1,end=2)


if __name__=='__main__':unittest.main()
