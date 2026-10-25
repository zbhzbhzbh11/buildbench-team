"""Cold delivered capture imports must not initialize unused legacy log code."""
import subprocess,sys,unittest

class ColdLoading(unittest.TestCase):
    def run_python(self,code):
        result=subprocess.run([sys.executable,'-B','-c',code],capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_detail_capture_does_not_load_legacy_compression(self):
        self.run_python("import sys;from tools.evident_eval.trace_channels import DetailedTraceSink;assert 'gzip' not in sys.modules")

    def test_legacy_public_types_keep_module_and_pickle_identity(self):
        self.run_python('''import pickle
from tools.evident_eval import trace_channels as channels
for name in ('DetailedTraceSink','StatusWindow','StatusEvidence','BuildLogSink','BuildLogPump'):
 cls=getattr(channels,name)
 assert cls.__module__=='tools.evident_eval.trace_channels', (name,cls.__module__)
 assert pickle.loads(pickle.dumps(cls)) is cls
window=channels.StatusWindow(1,3,b'ab','ab',(1,3))
assert pickle.loads(pickle.dumps(window))==window
''')

if __name__=='__main__':unittest.main()
